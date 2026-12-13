"""Command-line interface for the coding harness."""

from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import signal
import sys
import time
import tomllib

from .config import ConfigError, load_config
from .controller import CodingHarness, READ_ONLY_TOOLS, _task_steps
from .executor import CheckRunner
from .model import ModelError, OllamaModel, ScriptedModel
from .registry import ProjectRegistry
from .sessions import SessionError, SessionStore, tree_fingerprint
from .tools import Dispatcher, TOOL_SPECS
from .workspace import DisposableWorkspace, WorkspaceError


class ConsoleReporter:
    def __init__(self, trace_path: Path) -> None:
        self.trace_path = trace_path

    def __call__(self, event: dict) -> None:
        with self.trace_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")
        kind = event.get("event")
        if kind == "run_start":
            print(f"Project: {event['project']} ({event['mode']})")
            print(f"Task: {event['task']}")
        elif kind == "model_start":
            print(f"Turn {event['turn']} start: model")
        elif kind == "tool_start":
            location = f" [{event['location']}]" if event.get("location") else ""
            print(f"Turn {event['turn']}: {event['tool']}{location}")
        elif kind == "tool_end":
            print(f"  -> {event['result'].get('status', 'result')}")
        elif kind == "model_end" and event.get("status") not in {"final"}:
            print(f"Turn {event['turn']} model -> {event.get('status')}")
        elif kind == "model_request_end":
            elapsed = event.get("duration_seconds", 0)
            metrics = event.get("ollama_metrics", {})
            prompt = metrics.get("prompt_eval_count")
            generated = metrics.get("eval_count")
            details = (
                f" (prompt={prompt}, generated={generated})"
                if prompt is not None or generated is not None
                else ""
            )
            print(
                f"Model {event.get('stage')} {event.get('status')} "
                f"in {elapsed}s{details}"
            )
        elif kind == "check_start":
            print(f"Check {event['name']} ({event['kind']}) start")
        elif kind == "check_end":
            result = event["result"]
            print(
                f"Check {event['name']} -> {result['status']} "
                f"(exit={result['exit_code']})"
            )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="coding-harness", description="Local coding harness"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run = subparsers.add_parser("run", help="run a coding task in a disposable copy")
    run.add_argument("--config", required=True, help="trusted TOML configuration")
    run.add_argument("--task", help="override the configured task")
    run.add_argument(
        "--tools",
        help="comma-separated tool allowlist; omitted keeps all mode-permitted tools",
    )
    run.add_argument("--model", help="override the Ollama model name")
    run.add_argument("--backend", choices=("docker", "process"))
    run.add_argument(
        "--mode",
        choices=("edit", "read-only"),
        help="override the configured tool mode for this run",
    )
    run.add_argument(
        "--scripted",
        help="JSONL model replies for a repeatable demo; does not call Ollama",
    )

    check = subparsers.add_parser("check-config", help="validate configuration")
    check.add_argument("--config", required=True)

    projects = subparsers.add_parser("projects", help="list explicitly allowed projects")
    projects.add_argument("--registry", default="projects.toml")

    session_list = subparsers.add_parser(
        "session-list", help="list saved sessions for registered projects"
    )
    session_list.add_argument("--registry", default="projects.toml")

    start = subparsers.add_parser("start", help="start a task for an allowed project")
    start.add_argument("--registry", default="projects.toml")
    start.add_argument("--project", required=True)
    start.add_argument("--task")
    start.add_argument("--tools")
    start.add_argument("--model")
    start.add_argument("--backend", choices=("docker", "process"))
    start.add_argument("--mode", choices=("edit", "read-only"))
    start.add_argument("--scripted")

    status = subparsers.add_parser("status", help="show a saved session")
    status.add_argument("session_id")
    status.add_argument("--runs-dir", default=".harness/project-runs")

    cancel = subparsers.add_parser("cancel", help="interrupt an active session")
    cancel.add_argument("session_id")
    cancel.add_argument("--runs-dir", default=".harness/project-runs")

    resume = subparsers.add_parser("resume", help="resume a safe saved session")
    resume.add_argument("session_id")
    resume.add_argument("--registry", default="projects.toml")
    resume.add_argument("--scripted")

    help_command = subparsers.add_parser(
        "help", help="show commands and their available options"
    )
    help_command.add_argument("command_name", nargs="?", help="show help for one command")
    return parser


def print_cli_help(parser: argparse.ArgumentParser, command_name: str | None = None) -> None:
    if command_name:
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                command_parser = action.choices.get(command_name)
                if command_parser is None:
                    parser.error(f"unknown command for help: {command_name}")
                command_parser.print_help()
                return

    subparsers_action = next(
        action for action in parser._actions
        if isinstance(action, argparse._SubParsersAction)
    )
    option_rows: dict[tuple[str, ...], dict] = {
        ("-h", "--help"): {
            "metavar": "",
            "commands": set(subparsers_action.choices),
            "required": set(),
            "help": "show this help message and exit",
        }
    }
    command_summaries = {
        choice.dest: choice.help for choice in subparsers_action._choices_actions
    }
    command_positionals: dict[str, list[str]] = {}
    for name, command_parser in subparsers_action.choices.items():
        command_positionals[name] = []
        for action in command_parser._actions:
            if not action.option_strings:
                if isinstance(action, argparse._SubParsersAction):
                    continue
                metavar = action.metavar or action.dest
                if action.nargs == "?":
                    metavar = f"[{metavar}]"
                else:
                    metavar = f"<{metavar}>"
                command_positionals[name].append(metavar)
                continue
            if "-h" in action.option_strings or "--help" in action.option_strings:
                continue
            key = tuple(action.option_strings)
            if action.choices:
                value = "{" + ",".join(str(item) for item in action.choices) + "}"
            elif action.nargs == 0:
                value = ""
            else:
                value = str(action.metavar or action.dest.upper())
            row = option_rows.setdefault(
                key, {"metavar": value, "commands": set(), "required": set(), "help": ""}
            )
            row["commands"].add(name)
            if action.required:
                row["required"].add(name)
            if action.help and not row["help"]:
                row["help"] = action.help

    print("Usage: coding-harness <command> [options]")
    print("\nCommands:")
    for name in subparsers_action.choices:
        positionals = (
            " " + " ".join(command_positionals[name])
            if command_positionals[name]
            else ""
        )
        signature = f"{name}{positionals}"
        summary = command_summaries.get(name, "")
        print(f"  {signature:<38} {summary}")

    print("\nOptions:")
    for option_strings, row in option_rows.items():
        invocation = ", ".join(option_strings)
        if row["metavar"]:
            invocation += f" {row['metavar']}"
        commands = ", ".join(sorted(row["commands"]))
        required = (
            f"; required for: {', '.join(sorted(row['required']))}"
            if row["required"] else ""
        )
        description = f"  {invocation:<34} {row['help']} ({commands}{required})"
        print(description.rstrip())
    print("\nUse 'coding-harness help COMMAND' for one command's full usage.")


def _print_report(report: dict, report_path: Path) -> None:
    print("\nChanged files:")
    if report["changed_files"]:
        for path in report["changed_files"]:
            print(f"  {path}")
    else:
        print("  (none)")
    print("\nDiff:")
    print(report["diff"] or "(no diff)")
    print("Checks:")
    for result in report["checks"]:
        print(
            f"  {result['name']}: {result['status']} "
            f"(exit={result['exit_code']})"
        )
        if result["output"]:
            print(result["output"].rstrip())
    print(f"\nVerification passed: {report['verification_passed']}")
    print(f"Termination: {report['termination']}")
    print(f"Report: {report_path}")
    print(f"Repository copy: {report['repository_copy']}")


def _action_outcome_is_uncertain(event: dict) -> bool:
    kind = event.get("event")
    if kind == "model_end":
        return event.get("status") in {"cancelled", "model_error"}
    if kind == "tool_end":
        result = event.get("result", {})
        return isinstance(result, dict) and result.get("status") == "cancelled"
    return False


def _parse_tool_allowlist(value: str | None, *, mode: str) -> set[str] | None:
    if value is None:
        return None
    names = [name.strip() for name in value.split(",")]
    if not names or any(not name for name in names):
        raise ConfigError("--tools must be a comma-separated list of tool names")
    if len(set(names)) != len(names):
        raise ConfigError("--tools must not contain duplicate names")
    unknown = set(names) - set(TOOL_SPECS)
    if unknown:
        raise ConfigError("Unknown tools in --tools: " + ", ".join(sorted(unknown)))
    if mode == "read-only":
        forbidden = set(names) - READ_ONLY_TOOLS
        if forbidden:
            raise ConfigError(
                "Read-only mode does not permit these tools: "
                + ", ".join(sorted(forbidden))
            )
    return set(names)


def _run_session(config, *, scripted: str | None = None, session: dict | None = None,
                 store: SessionStore | None = None, workspace=None,
                 tool_allowlist: set[str] | None = None) -> tuple[int, dict]:
    config = config
    if session is None:
        session_id = store.create_id()
        workspace = DisposableWorkspace.create(
            config.project.source, config.project.runs_dir,
            writable=config.project.writable,
            max_file_bytes=config.limits.max_file_bytes,
            max_repo_bytes=config.limits.max_repo_bytes,
            max_files=config.limits.max_files,
        )
        workspace.persist_baseline()
        session = {
            "session_id": session_id, "state": "running", "pid": os.getpid(), "created_at": time.time(),
            "project_id": config.project.name, "config_path": str(config.path),
            "config_fingerprint": SessionStore.config_fingerprint(config),
            "config_revision": hashlib.sha256(config.path.read_bytes()).hexdigest(),
            "task": config.project.task,
            "acceptance_criteria": list(config.project.acceptance_criteria) or [c.name for c in config.checks if c.kind == "acceptance"],
            "task_steps": [{"text": step, "status": "pending"} for step in _task_steps(config)],
            "starting_commit": config.project.start_commit,
            "writable": list(config.project.writable),
            "checks": [c.name for c in config.checks],
            "limits": vars(config.limits), "model": config.model.name,
            "backend": config.execution.backend, "mode": config.project.mode,
            "tool_allowlist": sorted(tool_allowlist) if tool_allowlist is not None else None,
            "workspace": str(workspace.repo), "run_root": str(workspace.run_root),
            "workspace_fingerprint": tree_fingerprint(workspace.repo),
            "baseline_fingerprint": tree_fingerprint(workspace.run_root / "control" / "baseline"),
            "counts": {"model_turns": 0, "invalid_model_replies": 0,
                       "actions": 0, "denied": 0, "errors": 0, "retries": 0},
            "dispatcher_state": {}, "event_log": [], "uncertain_action": None,
            "trace_events": 0,
        }
        store.save(session)
    else:
        session_id = session["session_id"]
        if tool_allowlist is None and session.get("tool_allowlist") is not None:
            tool_allowlist = set(session["tool_allowlist"])
    DisposableWorkspace.verify_start_commit(
        config.project.source, config.project.start_commit
    )
    reporter = ConsoleReporter(workspace.run_root / "trace.jsonl")
    runner = CheckRunner(
        execution=config.execution,
        limits=config.limits,
        repo=workspace.repo,
        acceptance_dir=config.project.acceptance_dir,
        control_dir=workspace.run_root / "control",
    )
    dispatcher = Dispatcher(
        workspace=workspace,
        runner=runner,
        checks=config.checks,
        limits=config.limits,
        initial_state=session.get("dispatcher_state"),
    )
    model = (
        ScriptedModel.from_jsonl(scripted)
        if scripted
        else OllamaModel(config.model)
    )
    reporter(
        {
            "event": "run_start",
            "project": config.project.name,
            "model": "scripted" if scripted else config.model.name,
            "backend": config.execution.backend,
            "mode": config.project.mode,
            "task": config.project.task,
            "repository_copy": str(workspace.repo),
        }
    )
    def checkpoint(event: dict) -> None:
        reporter(event)
        kind = event.get("event")
        session["trace_events"] = int(session.get("trace_events", 0)) + 1
        if kind in {"model_start", "model_arguments_start", "tool_start", "check_start"}:
            session["uncertain_action"] = {
                "phase": "action_started", "event": kind,
                "turn": event.get("turn"), "tool": event.get("tool"),
                "location": event.get("location"),
            }
            if kind == "model_start":
                session["counts"]["model_turns"] = max(
                    int(session["counts"].get("model_turns", 0)), int(event.get("turn", 0)))
        elif kind in {"tool_end", "model_end", "check_end"}:
            if not _action_outcome_is_uncertain(event):
                session["uncertain_action"] = None
            if kind == "tool_end":
                result = event.get("result", {})
                counts = session["counts"]
                counts["actions"] = int(counts.get("actions", 0)) + 1
                if result.get("status") == "denied":
                    counts["denied"] = int(counts.get("denied", 0)) + 1
                if result.get("status") == "error":
                    counts["errors"] = int(counts.get("errors", 0)) + 1
                session["dispatcher_state"] = dispatcher.session_state()
            event_summary = {key: event[key] for key in ("event", "turn", "tool", "name", "status", "error", "location") if key in event}
            if kind in {"tool_end", "check_end", "model_end"}:
                raw_result = event.get("result", {})
                nested_result = raw_result.get("output") if isinstance(raw_result, dict) else None
                event_summary["result"] = (
                    nested_result.get("status") if isinstance(nested_result, dict)
                    and nested_result.get("status") in {"passed", "failed", "timeout", "unavailable"}
                    else raw_result.get("status") if isinstance(raw_result, dict)
                    else event.get("status")
                )
                if event.get("event") == "check_end":
                    event_summary["result"] = event.get("result", {}).get("status")
            session.setdefault("event_log", []).append(event_summary)
            session["event_log"] = session["event_log"][-80:]
            if kind == "tool_end" and isinstance(event.get("result"), dict):
                result = event["result"]
                output = result.get("output") if isinstance(result.get("output"), dict) else {}
                result_status = output.get("status", result.get("status"))
                result_text = output.get("output", result.get("output", ""))
                if result_status in {"failed", "timeout", "unavailable", "error", "cancelled"}:
                    session["last_failure"] = {
                        "tool": event.get("tool"), "check": event.get("location"),
                        "status": result_status, "output": str(result_text)[:2000],
                    }
                elif result_status == "passed" and session.get("last_failure", {}).get("check") == event.get("location"):
                    session.pop("last_failure", None)
            if kind == "check_end" and isinstance(event.get("result"), dict):
                result = event["result"]
                if result.get("status") not in {"passed"}:
                    session["last_failure"] = {"check": event.get("name"),
                        "status": result.get("status"), "output": str(result.get("output", ""))[:2000]}
                elif session.get("last_failure", {}).get("check") == event.get("name"):
                    session.pop("last_failure", None)
        session["workspace_fingerprint"] = tree_fingerprint(workspace.repo)
        session["updated_at"] = time.time()
        store.save(session)

    report = CodingHarness(
        config=config,
        workspace=workspace,
        model=model,
        dispatcher=dispatcher,
        runner=runner,
        emit=checkpoint,
        initial_counts=session.get("counts"),
        start_turn=int(session.get("counts", {}).get("model_turns", 0)) + 1,
        resume_context=(session.get("event_log", []) + ([{"last_failure": session["last_failure"]}] if session.get("last_failure") else [])) if session.get("resumed") else None,
        tool_allowlist=tool_allowlist,
    ).run()
    report_path = workspace.run_root / "report.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    _print_report(report, report_path)
    session["report_path"] = str(report_path)
    session["report"] = {key: report[key] for key in ("status", "termination", "error", "changed_files", "checks", "verification_passed", "unfinished_work")}
    session["task_steps"] = report["task_steps"]
    session["counts"] = report["counts"]
    session["dispatcher_state"] = dispatcher.session_state()
    session["workspace_fingerprint"] = tree_fingerprint(workspace.repo)
    session["baseline_fingerprint"] = tree_fingerprint(workspace.run_root / "control" / "baseline")
    session["uncertain_action"] = session.get("uncertain_action")
    session["state"] = "complete" if report["status"] == "complete" else ("paused" if not session["uncertain_action"] else "uncertain")
    session["resumed"] = False
    session.pop("pid", None)
    store.save(session)
    print(f"Session: {session_id} ({session['state']})")
    print(f"Session store: {store.root}")
    return (0 if report["status"] == "complete" else 1), report


def run_command(args: argparse.Namespace) -> int:
    config = load_config(args.config).with_overrides(
        task=args.task, model=args.model, backend=args.backend, mode=args.mode
    )
    tool_allowlist = _parse_tool_allowlist(args.tools, mode=config.project.mode)
    store = SessionStore(config.project.runs_dir)
    code, _ = _run_session(
        config, scripted=args.scripted, store=store, tool_allowlist=tool_allowlist
    )
    return code


def start_command(args: argparse.Namespace) -> int:
    registry = ProjectRegistry(args.registry)
    config = registry.select(args.project).with_overrides(
        task=args.task, model=args.model, backend=args.backend, mode=args.mode)
    tool_allowlist = _parse_tool_allowlist(args.tools, mode=config.project.mode)
    store = SessionStore(config.project.runs_dir)
    code, _ = _run_session(
        config, scripted=args.scripted, store=store, tool_allowlist=tool_allowlist
    )
    return code


def session_command(args: argparse.Namespace) -> int:
    store = SessionStore(args.runs_dir)
    session = store.load(args.session_id)
    print(json.dumps(session, ensure_ascii=False, indent=2))
    report_path = session.get("report_path")
    if report_path and Path(report_path).is_file():
        run_root = Path(session.get("run_root", "")).resolve()
        resolved_report = Path(report_path).resolve()
        if not run_root.is_relative_to(store.root) or not resolved_report.is_relative_to(run_root):
            raise SessionError("Saved report path escaped the session run directory")
        print("\nFinal report:")
        print(resolved_report.read_text(encoding="utf-8"))
    return 0


def session_list_command(args: argparse.Namespace) -> int:
    stores: dict[Path, SessionStore] = {}
    registry = ProjectRegistry(args.registry)
    for config_path in registry.projects.values():
        try:
            data = tomllib.loads(config_path.read_text(encoding="utf-8"))
            project = data.get("project", {})
            raw_runs_dir = project.get("runs_dir", ".harness/runs")
            if not isinstance(raw_runs_dir, str) or not raw_runs_dir:
                raise ValueError("project.runs_dir must be a non-empty path")
            runs_path = Path(raw_runs_dir).expanduser()
            if not runs_path.is_absolute():
                runs_path = config_path.parent / runs_path
            runs_path = runs_path.resolve()
        except (OSError, tomllib.TOMLDecodeError, AttributeError, ValueError) as error:
            print(f"Warning: skipped config {config_path.name}: {error}", file=sys.stderr)
            continue
        if runs_path.is_dir():
            store = SessionStore(runs_path)
            stores[store.root] = store

    rows: dict[str, tuple[str, str, float, str]] = {}
    for store in stores.values():
        for manifest_path in store.root.glob("*.json"):
            session_id = manifest_path.stem
            try:
                session = store.load(session_id)
            except SessionError as error:
                print(
                    f"Warning: skipped {manifest_path.name}: {error}",
                    file=sys.stderr,
                )
                continue

            config_path = session.get("config_path")
            config_name = (
                Path(config_path).name
                if isinstance(config_path, str) and config_path
                else str(session.get("project_id", "unknown"))
            )
            saved_at = session.get("updated_at", session.get("created_at"))
            try:
                timestamp = float(saved_at)
                saved_text = datetime.fromtimestamp(timestamp).astimezone().strftime(
                    "%Y-%m-%d %H:%M:%S %Z"
                )
            except (TypeError, ValueError, OSError, OverflowError):
                timestamp = manifest_path.stat().st_mtime
                saved_text = datetime.fromtimestamp(timestamp).astimezone().strftime(
                    "%Y-%m-%d %H:%M:%S %Z"
                )
            rows[session_id] = (session_id, config_name, timestamp, saved_text)

    if not rows:
        print("No saved sessions found.")
        return 0

    session_width = max(len("SESSION ID"), *(len(row[0]) for row in rows.values()))
    config_width = max(len("CONFIG"), *(len(row[1]) for row in rows.values()))
    print(f"{'SESSION ID':<{session_width}}  {'CONFIG':<{config_width}}  SAVED AT")
    for session_id, config_name, _, saved_text in sorted(
        rows.values(), key=lambda row: row[2], reverse=True
    ):
        print(f"{session_id:<{session_width}}  {config_name:<{config_width}}  {saved_text}")
    return 0


def cancel_command(args: argparse.Namespace) -> int:
    store = SessionStore(args.runs_dir)
    session = store.load(args.session_id)
    pid = session.get("pid")
    if not pid or session.get("state") != "running":
        raise SessionError("Session has no active process to cancel")
    try:
        os.kill(int(pid), signal.SIGINT)
    except ProcessLookupError as error:
        raise SessionError("Recorded process is no longer active; session may be uncertain") from error
    print(f"Cancellation signal sent to process {pid}")
    return 0


def resume_command(args: argparse.Namespace) -> int:
    registry = ProjectRegistry(args.registry)
    # Resolve the selected project id saved by the session, never a caller path.
    store_root = None
    selected = None
    for project_id, config in registry.list():
        candidate_store = SessionStore(config.project.runs_dir)
        try:
            saved = candidate_store.load(args.session_id)
        except SessionError:
            continue
        store_root, selected = candidate_store, (project_id, config, saved)
        break
    if selected is None:
        raise SessionError("Session id is not present in any project allowed by this registry")
    project_id, config, session = selected
    config = config.with_overrides(
        task=session.get("task"), model=session.get("model"),
        backend=session.get("backend"), mode=session.get("mode"))
    saved_tool_allowlist = session.get("tool_allowlist")
    tool_allowlist = _parse_tool_allowlist(
        ",".join(saved_tool_allowlist) if saved_tool_allowlist is not None else None,
        mode=config.project.mode,
    )
    config_revision = hashlib.sha256(config.path.read_bytes()).hexdigest()
    if session.get("config_revision") != config_revision:
        raise SessionError("Project config revision mismatch; session paused")
    if session.get("project_id") != config.project.name or session.get("config_fingerprint") != SessionStore.config_fingerprint(config):
        raise SessionError("Project/config mismatch; session paused")
    if session.get("state") == "complete":
        raise SessionError("Session is already complete")
    if session.get("uncertain_action"):
        raise SessionError(f"Uncertain interrupted action; resume paused: {session['uncertain_action']}")
    DisposableWorkspace.verify_start_commit(config.project.source, config.project.start_commit)
    with store_root.lock(args.session_id):
        run_root = Path(session["run_root"]).resolve()
        if not run_root.is_relative_to(config.project.runs_dir.resolve()):
            raise SessionError("Saved run directory escaped configured runs_dir")
        workspace = DisposableWorkspace.reopen(
            run_root, config.project.source, writable=config.project.writable,
            max_file_bytes=config.limits.max_file_bytes,
            max_repo_bytes=config.limits.max_repo_bytes,
            max_files=config.limits.max_files)
        if tree_fingerprint(workspace.repo) != session.get("workspace_fingerprint"):
            raise SessionError("Workspace fingerprint mismatch; session paused")
        baseline_path = run_root / "control" / "baseline"
        if tree_fingerprint(baseline_path) != session.get("baseline_fingerprint"):
            raise SessionError("Saved baseline fingerprint mismatch; session paused")
        if int(session.get("counts", {}).get("model_turns", 0)) >= config.limits.max_actions:
            raise SessionError("Model action budget is exhausted")
        session["state"] = "running"
        session["resumed"] = True
        session["pid"] = os.getpid()
        store_root.save(session)
        try:
            code, _ = _run_session(config, scripted=args.scripted, session=session,
                                   store=store_root, workspace=workspace,
                                   tool_allowlist=tool_allowlist)
            return code
        finally:
            latest = store_root.load(args.session_id)
            latest.pop("pid", None)
            store_root.save(latest)


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "check-config":
            config = load_config(args.config)
            print(
                f"Configuration is valid: {config.project.name}; "
                f"{len(config.checks)} checks"
            )
            raise SystemExit(0)
        if args.command == "help":
            print_cli_help(parser, args.command_name)
            raise SystemExit(0)
        if args.command == "projects":
            for project_id, config in ProjectRegistry(args.registry).list():
                print(f"{project_id}\t{config.project.name}\t{config.path}")
            raise SystemExit(0)
        if args.command == "session-list":
            raise SystemExit(session_list_command(args))
        if args.command == "start":
            raise SystemExit(start_command(args))
        if args.command == "status":
            raise SystemExit(session_command(args))
        if args.command == "cancel":
            raise SystemExit(cancel_command(args))
        if args.command == "resume":
            raise SystemExit(resume_command(args))
        raise SystemExit(run_command(args))
    except (ConfigError, WorkspaceError, ModelError, SessionError) as error:
        print(f"Error: {error}", file=sys.stderr)
        raise SystemExit(2) from error


if __name__ == "__main__":
    main()

