# AI Coding Harness (complete project)

A local Python harness for bounded coding tasks. Choose a trusted project, describe the task, and let a local Ollama model inspect and edit a disposable repository copy through validated tools. The harness runs configured checks, records a session, and reports the changed files, diff, check results, and unfinished work for review.

The controller uses a bounded agent loop: it requests one structured action, validates and executes it, then returns the result as untrusted evidence. It does not use a graph framework. Model output never changes the task, permissions, configured checks, or limits.

Requirements: Python 3.11+, [uv](https://docs.astral.sh/uv/), Git,
[Ollama](https://ollama.com), and Docker Desktop or Docker Engine.

## Quick start

From the project root, install the Python dependencies and build the check
image used by `harness.target_service.toml`:

```bash
uv sync
docker compose up -d --build
```

Pull the model from the target-service config. If Ollama is not already
running, start it in a separate terminal and leave it open:

```bash
ollama pull qwen2.5-coder:7b
ollama serve
```

Then run the task from the project root:

```bash
./coding-harness check-config \
  --config harness.target_service.toml

./coding-harness run \
  --config harness.target_service.toml
```

This config targets `demo/target-service` and runs checks in Docker.

For other projects, `harness.example.toml` and `harness.target_service.toml` show the available trusted configurations. Edit a trusted config to set the source repository, recorded start commit, task, writable paths, acceptance directory, checks, model, and limits.

## Configuration

For the available settings and file layout, see `harness.*.toml`. `projects.toml` maps trusted project IDs to configs for `projects`, `start`, and `resume`; `run --config ...` can load a config directly.

Project configs define the source and Git baseline, writable paths, task and acceptance criteria, model, limits, execution backend, and checks. Checks use argument arrays; keep acceptance checks outside writable source paths. Do not store secrets in configs. For Docker, see `harness.target_service.toml` and `docker/compose-project.toml`.

## Commands & options (CLI)

Usage: `./coding-harness <COMMAND> [options]`

To run the CLI on the host and execute checks locally, use
`uv run coding-harness ... --backend process`. The trusted config must enable
this backend with `allow_local_process = true`.

### Commands

| Name | Description |
|---|---|
| `run` | Run a task using a trusted TOML config in a disposable copy. |
| `check-config` | Validate a trusted TOML configuration. |
| `projects` | List projects allowed by the registry. |
| `session-list` | List saved sessions for registered projects. |
| `start` | Start a task for a project selected from the registry. |
| `status <SESSION_ID>` | Show a saved session, report, and current state. |
| `cancel <SESSION_ID>` | Request cancellation of an active session. |
| `resume <SESSION_ID>` | Safely resume an incomplete session. |
| `help [COMMAND]` | Show CLI usage, or full usage for one command. |

### CLI options

| Name | Description |
|---|---|
| `-h, --help` | Show help for the CLI or selected command. |
| `--config <CONFIG>` | Trusted TOML config; required by `run` and `check-config`. |
| `--task <TASK>` | Override the task in the config; supported by `run` and `start`. |
| `--tools <TOOLS>` | Comma-separated tool allowlist; supported by `run` and `start`. |
| `--model <MODEL>` | Override the Ollama model; supported by `run` and `start`. |
| `--backend {docker,process}` | Select the execution backend for `run` or `start`. |
| `--mode {edit,read-only}` | Select the tool mode for `run` or `start`. |
| `--scripted <SCRIPTED>` | Use JSONL scripted replies without calling Ollama; supported by `run`, `start`, and `resume`. |
| `--registry <REGISTRY>` | Registry file for project/session commands; defaults to `projects.toml`. |
| `--project <PROJECT>` | Registered project ID to start; required by `start`. |
| `--runs-dir <RUNS_DIR>` | Session store for `status` and `cancel`; defaults to `.harness/project-runs`. |

`run` and `start` display model and tool progress, then show changed files, the final diff, check results, and unfinished steps. They return success only when the configured independent verification passes. `--backend docker|process` can override the selected backend when the trusted config permits it. Use `--scripted <replies.jsonl>` for deterministic runs without a live model.

A run saves its report, trace, disposable repository, and session manifest under the configured `runs_dir` (typically `.harness/runs/`). Sessions can be inspected with `status`, cancelled with `cancel`, and safely resumed with `resume` when their checkpoint and current workspace still match.

## Repository navigation and context

Use `--tools` to restrict the tools available to a run. With no `--tools`
option, the harness keeps its normal tool set, subject to mode and controller
phase limits. If `--task` is omitted, the task from the TOML config is used.
For example:

```bash
./coding-harness run \
  --config harness.target_service.toml \
  --mode read-only \
  --tools git_status,search_files,find_symbols,module_dependencies,read_file
```

The default
`limits.max_context_chars = 32000` counts serialized characters, not tokens.
Repository and tool output is untrusted evidence; required instructions are
never truncated.

Available tools:

| Tool | Arguments | Purpose |
|---|---|---|
| `list_files` | — | List paths in the disposable repository. |
| `read_file` | `path` | Read an existing repository file. |
| `search_files` | `query` | Search file contents for literal text. |
| `git_status` | — | Show source Git state and disposable-copy changes. |
| `find_symbols` | `path` | Find Python modules, classes, functions, and methods; an empty path scans the repository. |
| `module_dependencies` | `path` | Show a Python module's imports and local importers. |
| `write_file` | `path`, `content` | Create a new file within the writable allowlist. |
| `replace_file` | `path`, `content` | Replace an existing writable file. |
| `edit_file` | `path`, `old`, `new` | Replace one exact text occurrence in an existing writable file. |
| `run_check` | `name` | Run a model-allowed check named in the trusted config. |

## Sessions, cancellation, and resume

```bash
./coding-harness start --project cosmic-python-demo
```

List all sessions in a table with session ID, config filename, and save time
with timezone:

```bash
./coding-harness session-list
```

Copy an ID from the table to inspect or cancel a session:

```bash
SESSION_ID=<replace-with-session-id>
# Inspect concrete session
./coding-harness status "$SESSION_ID"
# Cancel session
./coding-harness cancel "$SESSION_ID"
```

Both commands use `.harness/project-runs` by default; pass `--runs-dir` to
select a different session store.

Resume an incomplete session with:

```bash
./coding-harness resume "$SESSION_ID"
```

Checkpoints retain budgets. Resume verifies config, commit, permissions, and
workspace fingerprints; mismatches and uncertain actions pause without replay.
A lock prevents concurrent resumes.

## Demo run (without ollama)

The checked-in Cosmic Python demo uses the pinned repository commit `17215904806967ee80a71ce0c6f771932382ed0f`. Its acceptance check covers non-positive allocation quantities and preservation of existing service behavior. The model's write allowlist is limited to `services.py` and `model.py`; acceptance and quality/build checks live outside the disposable source copy.

Run the scripted version without Ollama:

```bash
uv sync --extra demo

docker compose up -d --build
```

```bash
./coding-harness run \
  --config docker/compose-project.toml \
  --scripted demo/feature_scripted.jsonl
```

For a live target-service task, use `./coding-harness run --config harness.target_service.toml`; its checks run in Docker. The short walkthrough is in [docs/demo-script.md](docs/demo-script.md); architecture and checkpoint details are in [docs/architecture.md](docs/architecture.md).

## Components

```mermaid
flowchart LR
    CLI[cli.py<br/>commands and terminal output] --> REG[registry.py<br/>trusted project allowlist]
    REG --> CFG[config.py<br/>TOML settings and limits]
    CLI --> CTRL[controller.py<br/>bounded model/tool/check loop]
    CTRL <--> MODEL[model.py<br/>Ollama and scripted models]
    CTRL --> TOOLS[tools.py<br/>validated dispatcher]
    TOOLS --> NAV[navigation.py<br/>AST and Git inspection]
    TOOLS --> WS[workspace.py<br/>disposable copy and diff]
    CTRL --> EXEC[executor.py<br/>configured checks]
    EXEC --> DOCKER[Docker or local process backend]
    CTRL --> SESS[sessions.py<br/>checkpoints and resume]
    CTRL --> REPORT[trace.jsonl and report.json]
```

| Module | Responsibility |
|---|---|
| `cli.py` | Parses commands and presents progress/results; session behavior stays in core modules. |
| `registry.py`, `config.py` | Load trusted project IDs and TOML settings, including task, permissions, checks, model, and limits. |
| `controller.py` | Runs the bounded model/action/check loop, edit recovery, and final verification. |
| `model.py` | Ollama HTTP client and scripted replies for repeatable runs. |
| `tools.py`, `navigation.py` | Validate tool names/arguments and provide bounded file, search, symbol, import, and Git inspection. |
| `workspace.py` | Verifies the configured starting commit, creates the disposable copy, enforces paths, and builds the diff. |
| `executor.py` | Runs only configured checks with time, output, resource, and process-group limits. |
| `sessions.py` | Saves atomic checkpoints, fingerprints, counters, events, and session locks for safe resume. |

## Agent loop

```mermaid
flowchart TD
    A[Load trusted config and verify commit] --> B[Create disposable copy and session checkpoint]
    B --> C[Build bounded context and request one model action]
    C --> D{Valid tool and allowed path?}
    D -->|No| E[Record denial or validation error] --> C
    D -->|Yes| F[Checkpoint, execute tool, record result]
    F --> G{Mutation or check result?}
    G -->|Relevant check fails| H[Return bounded failure evidence for repair] --> C
    G -->|Continue| C
    C -->|Model says done or budget ends| I[Run independent final checks]
    I --> J[Save status, diff, trace, report]
    C -. cancel or interrupt .-> K[Stop new actions and checkpoint state]
```

Only tool calls described by the application schema are accepted. A failed configured check is evidence for repair, not a pass. Timeouts, failed checks, and unavailable checks remain distinct in the final report. Model-request and action budgets are preserved across a safe resume.


## Safety boundaries

- The model edits a disposable copy, never the source checkout.
- Paths and write patterns are validated by the application, including symlink/path traversal checks and file/byte limits.
- Model-visible checks are selected by name from trusted config; arbitrary shell commands are not exposed.
- Final verification runs independently of the model's completion claim. Failed or unavailable checks cannot become passed.
- Docker checks use the configured image and resource/time/output limits, without network access. They mount only the disposable repository copy as writable; the protected acceptance directory is mounted read-only.
- The process backend runs check commands on the host and does not provide Docker filesystem/network isolation. Use it only with trusted repositories.
- Commands have timeouts, bounded output, process-group cleanup, and cancellation handling.
- Repository text, model output, and check output are untrusted evidence. They cannot change task instructions or permissions.
- The harness does not commit, push, merge, deploy, or apply the generated diff to the source repository.

Review the diff and check results before applying changes to your original checkout.

## Tests

The test suite uses scripted model replies and temporary repositories; it does not require Ollama or a live API key. Run it with:

```bash
uv run python -m unittest discover -s tests -v
```

The suite covers file and navigation tools, path and permission enforcement, invalid model/tool requests, context bounds, session persistence and resume, cancellation cleanup, check failures and limits, and scripted repair behavior.

## Limits and credits

The context ceiling is measured in serialized characters, not the model tokenizer's exact token count. A host Ollama instance must be reachable at the configured address. A cancelled HTTP request may have an uncertain outcome; the session records that state and prevents automatic replay. The process backend is less isolated than Docker.

The Cosmic Python example application is from [cosmicpython/code](https://github.com/cosmicpython/code). The harness includes project code and AI-assisted development; review changes and recorded verification before using them on production repositories.
