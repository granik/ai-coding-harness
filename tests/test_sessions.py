from __future__ import annotations

import errno
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest import mock

from coding_harness.config import (
    CheckSpec, ConfigError, ExecutionConfig, HarnessConfig, LimitsConfig,
    ModelConfig, ProjectConfig, load_config,
)
from coding_harness.cli import _action_outcome_is_uncertain, resume_command
from coding_harness.controller import CodingHarness
from coding_harness.executor import CheckRunner
from coding_harness.model import OllamaModel, ScriptedModel
from coding_harness.navigation import RepositoryNavigator
from coding_harness.registry import ProjectRegistry
from coding_harness.sessions import SessionError, SessionStore, tree_fingerprint
from coding_harness.tools import Dispatcher
from coding_harness.workspace import DisposableWorkspace


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "domain.py").write_text(
            "from . import repo\n\nclass Batch:\n    def allocate(self, qty):\n        return qty\n\n",
            encoding="utf-8",
        )
        (self.source / "repo.py").write_text("class Repo: pass\n", encoding="utf-8")
        self.runs = self.root / "runs"
        self.acceptance = self.root / "acceptance"
        self.acceptance.mkdir()
        self.limits = LimitsConfig(max_actions=6, max_inspection_actions=3,
            max_retries=2, max_file_bytes=10000, max_tool_output_bytes=4000,
            max_command_output_bytes=4000, max_repo_bytes=100000,
            max_files=100, max_context_chars=5000)
        self.execution = ExecutionConfig(backend="process", allow_local_process=True,
            memory_mb=1024, cpu_seconds=10, pids=32)
        self.workspace = DisposableWorkspace.create(self.source, self.runs,
            writable=("**",), max_file_bytes=self.limits.max_file_bytes,
            max_repo_bytes=self.limits.max_repo_bytes, max_files=self.limits.max_files)

    def tearDown(self):
        self.temp.cleanup()

    def test_model_timeout_allows_up_to_30_minutes(self):
        config_path = self.root / "timeout.toml"

        def write_config(timeout_seconds):
            config_path.write_text(
                f'''[project]\nname="timeout-fixture"\nsource="{self.source}"\nruns_dir="{self.runs}"\nstart_commit="fixture"\ntask="check timeout"\nwritable=["**"]\n'''
                f'''[model]\ntimeout_seconds={timeout_seconds}\n'''
                '''[execution]\nbackend="process"\nallow_local_process=true\n'''
                '''[[checks]]\nname="acceptance"\nkind="acceptance"\ncommand=["python3","-c","pass"]\ncwd="repo"\nmodel_allowed=false\n''',
                encoding="utf-8",
            )

        write_config(1_800)
        self.assertEqual(load_config(config_path).model.timeout_seconds, 1_800)
        write_config(1_801)
        with self.assertRaises(ConfigError):
            load_config(config_path)

    def test_compose_config_uses_host_ollama_endpoint(self):
        config_path = Path(__file__).resolve().parents[1] / "docker" / "compose-project.toml"
        config = load_config(config_path)
        self.assertEqual(
            config.model.endpoint,
            "http://host.docker.internal:11434/api/chat",
        )
        self.assertEqual(config.execution.backend, "docker")
        self.assertFalse(config.execution.allow_local_process)
        OllamaModel(config.model)

    def _config(self, *, task="repair behavior"):
        return HarnessConfig(
            path=self.root / "fixture.toml",
            project=ProjectConfig(name="fixture", source=self.source,
                runs_dir=self.runs, acceptance_dir=self.acceptance,
                start_commit="fixture", task=task, writable=("**",)),
            model=ModelConfig(), limits=self.limits, execution=self.execution,
            checks=(),
        )

    def _runner_dispatcher(self):
        runner = CheckRunner(execution=self.execution, limits=self.limits,
            repo=self.workspace.repo, acceptance_dir=self.acceptance,
            control_dir=self.workspace.run_root / "control")
        dispatcher = Dispatcher(workspace=self.workspace, runner=runner,
            checks=(), limits=self.limits)
        return runner, dispatcher

    def test_navigation_symbols_dependencies_git_and_tools(self):
        subprocess.run(["git", "init", str(self.source)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.source), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.source), "-c", "user.name=Test", "-c",
                        "user.email=test@example.com", "commit", "-m", "baseline"],
                       check=True, capture_output=True)
        workspace = DisposableWorkspace.create(self.source, self.runs,
            writable=("**",), max_file_bytes=10000, max_repo_bytes=100000,
            max_files=100)
        navigator = RepositoryNavigator(workspace)
        symbols = navigator.symbols("domain.py")
        self.assertIn("Batch", {item["name"] for item in symbols["symbols"]})
        dependency = navigator.dependencies("repo.py")
        self.assertIn("domain.py", dependency["imported_by"])
        self.assertEqual(navigator.git_state()["source"]["head"],
                         subprocess.check_output(["git", "-C", str(self.source), "rev-parse", "HEAD"], text=True).strip())
        runner = CheckRunner(execution=self.execution, limits=self.limits,
            repo=workspace.repo, acceptance_dir=self.acceptance,
            control_dir=workspace.run_root / "control")
        dispatcher = Dispatcher(workspace=workspace, runner=runner, checks=(), limits=self.limits)
        result = dispatcher.dispatch({"tool": "find_symbols", "args": {"path": "domain.py"}})
        self.assertEqual(result["status"], "ok")
        denied = dispatcher.dispatch({"tool": "module_dependencies", "args": {"path": "../outside.py"}})
        self.assertEqual(denied["status"], "denied")

    def test_registry_only_selects_listed_projects(self):
        config = self.root / "project.toml"
        config.write_text(
            f'''[project]\nname="fixture"\nsource="{self.source}"\nruns_dir="{self.runs}"\nstart_commit="fixture"\ntask="x"\nwritable=["**"]\n'''
            "[[checks]]\nname='acceptance'\nkind='acceptance'\ncommand=['true']\ncwd='repo'\n",
            encoding="utf-8",
        )
        registry_path = self.root / "projects.toml"
        registry_path.write_text('[[projects]]\nid="demo"\nconfig="project.toml"\n', encoding="utf-8")
        registry = ProjectRegistry(registry_path)
        self.assertEqual(registry.select("demo").project.name, "fixture")
        with self.assertRaisesRegex(Exception, "not allowed"):
            registry.select("../project.toml")

    def test_session_atomic_storage_fingerprint_and_resume_lock(self):
        store = SessionStore(self.runs)
        session_id = store.create_id()
        repo = self.runs / "working" / "repo"
        repo.mkdir(parents=True)
        (repo / "main.py").write_text("VALUE = 1\n", encoding="utf-8")
        data = {"session_id": session_id, "state": "paused", "workspace": str(repo),
                "workspace_fingerprint": tree_fingerprint(repo), "task": "feature"}
        store.save(data)
        self.assertEqual(store.load(session_id)["task"], "feature")
        with store.lock(session_id):
            with self.assertRaises(SessionError):
                with store.lock(session_id):
                    pass
        (repo / "main.py").write_text("VALUE = 2\n", encoding="utf-8")
        with self.assertRaisesRegex(SessionError, "fingerprint mismatch"):
            store.verify_workspace(data, self.runs)

    def test_interrupted_model_requests_are_marked_uncertain(self):
        self.assertTrue(_action_outcome_is_uncertain({"event": "model_end", "status": "cancelled"}))
        self.assertTrue(_action_outcome_is_uncertain({"event": "model_end", "status": "model_error"}))
        self.assertFalse(_action_outcome_is_uncertain({"event": "model_end", "status": "invalid_json"}))
        self.assertFalse(_action_outcome_is_uncertain({"event": "model_end", "status": "final"}))

    def test_cli_resume_reopens_workspace_and_preserves_consumed_turns(self):
        source = self.root / "resume-source"
        source.mkdir()
        (source / "main.py").write_text("VALUE = 1\n", encoding="utf-8")
        subprocess.run(["git", "init", str(source)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(source), "add", "."], check=True)
        subprocess.run(["git", "-C", str(source), "-c", "user.name=Test", "-c",
                        "user.email=test@example.com", "commit", "-m", "baseline"],
                       check=True, capture_output=True)
        commit = subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True).strip()
        config_path = self.root / "resume.toml"
        config_path.write_text(
            f'''[project]\nname="resume-fixture"\nsource="{source}"\nruns_dir="{self.root / 'resume-runs'}"\nstart_commit="{commit}"\ntask="inspect and complete"\nwritable=["main.py"]\n'''
            '''[model]\nname="unused"\n\n[limits]\nmax_actions=4\nmax_inspection_actions=2\nmax_retries=2\nmax_context_chars=12000\n\n[execution]\nbackend="process"\nallow_local_process=true\n\n[[checks]]\nname="acceptance"\nkind="acceptance"\ncommand=["python3","-c","pass"]\ncwd="repo"\nmodel_allowed=false\n''',
            encoding="utf-8")
        registry_path = self.root / "resume-projects.toml"
        registry_path.write_text('[[projects]]\nid="resume-fixture"\nconfig="resume.toml"\n', encoding="utf-8")
        store = SessionStore(self.root / "resume-runs")
        from coding_harness.config import load_config
        config = load_config(config_path)
        workspace = DisposableWorkspace.create(source, config.project.runs_dir,
            writable=config.project.writable, max_file_bytes=config.limits.max_file_bytes,
            max_repo_bytes=config.limits.max_repo_bytes, max_files=config.limits.max_files)
        workspace.persist_baseline()
        (workspace.repo / "main.py").write_text("VALUE = 2\n", encoding="utf-8")
        session_id = store.create_id()
        session = {
            "session_id": session_id, "state": "paused", "project_id": config.project.name,
            "config_path": str(config.path), "config_fingerprint": SessionStore.config_fingerprint(config),
            "config_revision": hashlib.sha256(config.path.read_bytes()).hexdigest(),
            "task": config.project.task, "acceptance_criteria": [], "task_steps": [],
            "starting_commit": commit, "writable": list(config.project.writable),
            "checks": [check.name for check in config.checks], "limits": vars(config.limits),
            "model": config.model.name, "backend": config.execution.backend, "mode": config.project.mode,
            "workspace": str(workspace.repo), "run_root": str(workspace.run_root),
            "workspace_fingerprint": tree_fingerprint(workspace.repo),
            "baseline_fingerprint": tree_fingerprint(workspace.run_root / "control" / "baseline"),
            "counts": {"model_turns": 1, "invalid_model_replies": 0, "actions": 1,
                       "denied": 0, "errors": 0, "retries": 0},
            "dispatcher_state": {"stats": {"actions": 1, "denied": 0, "errors": 0, "retries": 0},
                "inspection_actions": 1, "read_paths": ["main.py"], "search_queries": [],
                "file_evidence": {"main.py": {"content": "VALUE = 2\n", "truncated": False}},
                "frozen_paths": [], "last_failed_signature": None, "consecutive_failures": 0},
            "event_log": [{"event": "tool_end", "turn": 1, "tool": "edit_file", "result": "ok"}],
            "uncertain_action": None, "trace_events": 3,
        }
        store.save(session)
        before = store.load(session_id)
        self.assertEqual(before["state"], "paused")
        consumed_turns = before["counts"]["model_turns"]
        self.assertEqual(consumed_turns, 1)
        original_config = config_path.read_text(encoding="utf-8")
        config_path.write_text(original_config.replace('writable=["main.py"]', 'writable=["**"]'), encoding="utf-8")
        with self.assertRaisesRegex(SessionError, "mismatch"):
            resume_command(type("Args", (), {"registry": str(registry_path),
                "session_id": session_id, "scripted": str(self.root / "never-used.jsonl")})())
        self.assertEqual(store.load(session_id)["counts"]["model_turns"], consumed_turns)
        config_path.write_text(original_config, encoding="utf-8")
        uncertain = store.load(session_id)
        uncertain["uncertain_action"] = {"phase": "action_started", "tool": "edit_file"}
        store.save(uncertain)
        with self.assertRaisesRegex(SessionError, "Uncertain interrupted action"):
            resume_command(type("Args", (), {"registry": str(registry_path),
                "session_id": session_id, "scripted": str(self.root / "never-used.jsonl")})())
        uncertain["uncertain_action"] = None
        store.save(uncertain)
        continue_script = self.root / "continue.jsonl"
        continue_script.write_text('{"final":"ready"}\n', encoding="utf-8")
        resume_output = StringIO()
        with redirect_stdout(resume_output):
            code = resume_command(type("Args", (), {"registry": str(registry_path),
                "session_id": session_id, "scripted": str(continue_script)})())
        after = store.load(session_id)
        self.assertEqual(code, 0, resume_output.getvalue())
        self.assertEqual(after["state"], "complete")
        self.assertGreaterEqual(after["counts"]["model_turns"], consumed_turns)
        self.assertEqual(after["counts"]["actions"], before["counts"]["actions"])
        self.assertEqual(after["report"]["changed_files"], ["main.py"])

    def test_context_limit_keeps_task_and_truncates_untrusted_context(self):
        runner, dispatcher = self._runner_dispatcher()
        config = self._config(task="preserve exact requirement X")
        harness = CodingHarness(config=config, workspace=self.workspace,
            model=ScriptedModel([]), dispatcher=dispatcher, runner=runner)
        message = "UNTRUSTED RESULT " + ("large content " * 1000)
        bounded = harness._fit_context([
            {"role": "system", "content": "trusted instructions"},
            {"role": "user", "content": "task: preserve exact requirement X"},
            {"role": "user", "content": "old transcript " + ("older evidence " * 1000)},
            {"role": "user", "content": json.dumps({"trust": "untrusted persistent repository data", "current_file_evidence": message})},
            {"role": "user", "content": json.dumps({"trust": "untrusted check output", "unresolved_check_failure": "FAIL " + ("error " * 500)})},
        ], {"type": "object"})
        self.assertLessEqual(sum(len(item["content"]) for item in bounded) + len(json.dumps({"type": "object"})), self.limits.max_context_chars)
        self.assertIn("preserve exact requirement X", bounded[1]["content"])
        self.assertNotIn("older evidence", "".join(item["content"] for item in bounded))
        self.assertIn("current_file_evidence", bounded[2]["content"])
        self.assertIn("unresolved_check_failure", bounded[3]["content"])

    def test_cancellation_interrupt_cleans_up_process_group(self):
        pid_file = self.root / "grandchild.pid"
        late_file = self.root / "late.txt"
        child_code = (
            "import subprocess,sys,time; "
            "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']); "
            f"open({str(pid_file)!r},'w').write(str(p.pid)); "
            f"time.sleep(10); open({str(late_file)!r},'w').write('late')"
        )
        check = CheckSpec(name="sleep", command=("python3", "-c", child_code),
            cwd="repo", kind="other", model_allowed=False, timeout_seconds=30)
        real_selector = __import__("selectors").DefaultSelector
        class InterruptSelector:
            def __init__(self): self.inner = real_selector()
            def register(self, *args, **kwargs): return self.inner.register(*args, **kwargs)
            def get_map(self): return self.inner.get_map()
            def close(self): return self.inner.close()
            def select(self, timeout=None):
                deadline = time.time() + 3
                while time.time() < deadline and not pid_file.exists(): time.sleep(0.02)
                raise KeyboardInterrupt
        captured = []
        real_popen = subprocess.Popen
        def capture(*args, **kwargs):
            process = real_popen(*args, **kwargs)
            captured.append(process)
            return process
        runner = CheckRunner(execution=self.execution, limits=self.limits,
            repo=self.workspace.repo, acceptance_dir=self.acceptance,
            control_dir=self.workspace.run_root / "control")
        with mock.patch("coding_harness.executor.subprocess.Popen", side_effect=capture), \
             mock.patch("coding_harness.executor.selectors.DefaultSelector", InterruptSelector):
            with self.assertRaises(KeyboardInterrupt):
                runner.run(check)
        self.assertTrue(captured)
        self.assertIsNotNone(captured[0].poll())
        if pid_file.exists():
            child_pid = int(pid_file.read_text())
            with self.assertRaises(OSError) as raised:
                os.kill(child_pid, 0)
            self.assertIn(raised.exception.errno, {errno.ESRCH, errno.EPERM})
        time.sleep(0.1)
        self.assertFalse(late_file.exists())


if __name__ == "__main__":
    unittest.main()
