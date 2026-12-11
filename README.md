# Stage 2 coding harness

This project is a small end-to-end coding harness for a local Ollama model. It
copies a target repository, gives the model bounded file and check tools, runs
independent final verification, and prints the changed files, unified diff, and
all check results.

Stage 2 adds trusted project selection, static repository navigation, bounded
model context, and persistent resumable sessions while retaining the Stage 1
CLI and verification workflow.

The demo target is the public
[Cosmic Python example application](https://github.com/cosmicpython/code) at
commit `17215904806967ee80a71ce0c6f771932382ed0f`. The feature adds service-layer
batch creation and deallocation across the service, repository, and domain
model interfaces. Only `services.py` is writable; the acceptance check stays in
`demo/cosmic_acceptance`, outside every disposable repository copy.

## Quick start

Requirements: Python 3.11+, Git, local Ollama, and Docker for contained check
execution.

```bash
cd ~/Downloads/POC
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[demo]'
./scripts/prepare_demo.sh
ollama pull qwen2.5-coder:7b
docker build -t poc-harness-python:3.11 -f docker/Dockerfile .
python -m coding_harness check-config --config harness.example.toml
python -m coding_harness run --config harness.example.toml
```

Start Ollama in another terminal before `ollama pull`, and keep it running:

```bash
ollama serve
```

The model server must be available at `http://127.0.0.1:11434/api/chat`. No API
key or secret is used. If Docker is unavailable, a reviewed local repository
can use the less isolated process backend:

```bash
python -m coding_harness run --config harness.local.toml
```

For a repeatable demonstration without Ollama, use the recorded JSON replies:

```bash
python -m coding_harness run \
  --config harness.local.toml \
  --scripted demo/scripted_repair.jsonl
```

`harness.local.toml` explicitly enables the resource-limited local process
backend for this trusted demo. It does not provide Docker's filesystem and
network isolation and should not be used for an unknown repository.

Override the task or model without editing the config:

```bash
python -m coding_harness run \
  --config harness.example.toml \
  --model qwen2.5-coder:14b \
  --task "Your small repository task"
```

For an inspection or explanation that must not edit files or run configured
checks, enforce read-only mode at the CLI boundary:

```bash
python -m coding_harness run \
  --config harness.target_service.toml \
  --mode read-only \
  --task "Inspect the service and explain the defect without changing files."
```

`--task` changes the request text. `--mode read-only` also removes mutation and
`run_check` from the model schema, denies them in the dispatcher, and verifies
that the disposable repository has no changes. Edit mode remains the default.

## Stage 2 projects and sessions

`projects.toml` is the project allowlist. Each entry points to a trusted TOML
configuration beside the registry; the model cannot add projects or choose a
source path.

```bash
python -m coding_harness projects --registry projects.toml
python -m coding_harness start --registry projects.toml \
  --project cosmic-python-stage2
```

Runs save a session manifest under the selected project's `runs_dir`, alongside
disposable run folders. The CLI prints the session ID and store path. Inspect,
cancel, or resume an incomplete session with:

```bash
python -m coding_harness status <session-id> --runs-dir .harness/stage2-runs
python -m coding_harness cancel <session-id> --runs-dir .harness/stage2-runs
python -m coding_harness resume <session-id> --registry projects.toml
```

`cancel` sends SIGINT to the active CLI process. Commands run in a process
group; interruption kills that group. A checkpoint records an action before it
starts and after its result. If cancellation or a crash leaves an action
uncertain, `resume` pauses and requires a person to inspect it; the action is
not replayed. Resume checks the registry config, starting commit, permissions,
saved baseline, working-copy fingerprint, and remaining action budget. Consumed
model turns and dispatcher counters carry forward. A file lock prevents
concurrent resumes.

Navigation tools report source Git state and disposable-copy changes, search
literal text, find Python modules/classes/functions/methods, and inspect static
imports and local importers. Symbol parsing uses Python `ast`; repository code
is never imported or executed for navigation. The disposable copy omits `.git`,
so working-copy state is calculated from its saved baseline.

`limits.max_context_chars` defaults to 32,000 characters and applies to
serialized model messages plus the tool schema. This conservative character
budget is not a token estimate. When needed, the controller drops older
ordinary history and shortens untrusted evidence while retaining trusted task
and scope. If mandatory instructions do not fit, the run stops with an error.
For the second, tool-argument request, the controller preserves the trusted
task, permissions, checks, current selected-file evidence, and relevant failure
feedback, then drops the broad repository map and unrelated tool history. The
trace records context size before and after this compaction.

Each completed or failed model request also writes its elapsed wall time and,
when Ollama returns them, load, prompt-evaluation, and generation metrics to
`trace.jsonl`. The CLI prints the request duration. This helps distinguish a
large-context evaluation delay from model loading or token generation.

When a model response cannot be parsed, the controller makes at most two
correction requests with the same active schema. Each correction includes the
parser error and at most 400 characters of untrusted response excerpt; the full
malformed response is omitted from retry history. Repair requests use
`model.repair_predict_tokens` (4096 by default). If the response remains invalid,
the run stops with `invalid_json_limit` and records the error and unfinished
work. A request timeout remains a model error; JSON retries do not hide or
reinterpret it.

## Fix a bug in a Git repository

The harness never edits the original checkout. It verifies the exact starting
commit, creates a disposable copy, lets the model work there, and saves a diff.

1. Start from a clean commit and create a branch:

   ```bash
   git -C /absolute/path/to/repository status --short
   git -C /absolute/path/to/repository switch -c harness-fix
   git -C /absolute/path/to/repository rev-parse HEAD
   ```

   The first command must print nothing. Put the commit printed by the last
   command in `project.start_commit`.

2. Copy `harness.example.toml` and configure:

   - `project.source`: absolute or config-relative repository path;
   - `project.task`: the small bug-fix request;
   - `project.writable`: only files the model may change;
   - `project.acceptance_dir`: a directory outside the repository;
   - `[[checks]]`: trusted test commands written as argument arrays.

   Create an acceptance check that fails on the starting commit. Keep it
   outside `project.source`, so the model cannot edit it.

3. Validate the config and run the repair:

   ```bash
   python -m coding_harness check-config --config my-project.toml
   python -m coding_harness run --config my-project.toml
   ```

4. Accept only a report with `"status": "complete"`,
   `"verification_passed": true`, and `"diff_truncated": false`. Review
   the printed diff and every check result. The terminal prints the exact path
   to `report.json`.

5. Apply the verified diff to the original branch:

   ```bash
   TARGET=/absolute/path/to/repository
   REPORT=/absolute/path/to/.harness/runs/<run-id>/report.json
   python -c 'import json,sys; print(json.load(open(sys.argv[1]))["diff"], end="")' "$REPORT" > /tmp/harness.patch
   git -C "$TARGET" apply --check /tmp/harness.patch
   git -C "$TARGET" apply /tmp/harness.patch
   git -C "$TARGET" diff
   ```

6. Run the repository's normal tests once more in the original checkout.
   Review the result, then commit it manually. The harness never pushes,
   merges, deploys, or commits on your behalf.

## What the run produces

Each run creates `.harness/runs/<timestamp-id>/` containing:

- `repo/`: the disposable repository copy;
- `trace.jsonl`: progress, tool decisions, errors, counters, and checks;
- `report.json`: termination reason, changed files, diff, check output, exit
  codes, denied actions, retries, and verification status.

The same information is printed in the terminal. A model summary never
overrides the independent `verification_passed` result.

## Configuration

Copy `harness.example.toml` for another project and change:

- `project.source`, `start_commit`, task, and writable path patterns;
- `project.mode`: `edit` (default) or `read-only`;
- `project.acceptance_criteria`: trusted criteria saved with each task;
- `limits.max_inspection_actions`: maximum successful list/read/search/navigation actions
  before edit mode exposes only mutation and configured-check tools;
- `limits.max_context_chars`: maximum serialized request size in characters;
- `model.repair_predict_tokens`: output-token limit for JSON correction
  requests (4096 by default), larger than the ordinary generation limit;
- `project.acceptance_dir`, which must be outside the source repository;
- configured command arrays under `[[checks]]`;
- Docker image, limits, and local Ollama model settings.

Commands are arrays and run without a shell. The model can only select checks
with `model_allowed=true`; it cannot invent an arbitrary command. Every final
run executes all configured checks, including checks hidden from the model.

## Safety boundaries

- The source is copied without `.git`, virtual environments, caches, common
  credential files, symlinks, or environment files.
- Absolute paths, `..`, hidden paths, symlink paths, and writes outside the
  configured patterns are denied in application code.
- Python edits are parsed before an atomic replacement.
- `replace_file` can atomically replace an existing writable file after exact
  substring edits become fragile; it has the same path, size, and Python syntax
  checks as other write tools.
- Tool requests use exact JSON schemas and exact argument sets. After bounded
  inspection, a normal edit-mode action uses two constrained model calls: the
  first selects one tool and states a short intent, and the second must supply
  that tool's complete arguments. Each selector choice describes its available
  paths. If an intent names an unambiguous configured path but selects an
  incompatible tool, the controller aligns the tool and records that decision
  in the trace. When the selected tool already supports that path, its argument
  schema is restricted to the named file. Both model calls count as one harness
  action.
- Read-only mode exposes only navigation, list, read, and search tools, enforces the same
  restriction in the dispatcher, and completes only when no files changed.
- Read results are retained as bounded untrusted evidence, unchanged files are
  offered for reading once, and edit-mode inspection has a configured action
  budget so small models cannot spend the whole run rereading or exploring.
- Successful edits and edit mismatches return bounded current file content; a
  failed final verification also returns current changed text files so a model
  can repair stale edits without spending another action on a read.
- Failed check feedback sent back to the model keeps the useful beginning and
  end within a fixed size and drops older action transcripts. The latest
  unresolved failure is retained once across edit recovery until a later check
  passes. After a successful repair, that same configured check is refreshed
  automatically without spending another model turn, so stale failures do not
  drive later edits. Model-visible lint checks also run automatically after a
  mutation, catching structural mistakes before slower regression checks. Test
  assertions remain requirement evidence and are not weakened to hide source
  defects. Full commands, arguments, and check output remain available in
  `trace.jsonl` and `report.json` for audit and debugging.
- Invalid model JSON is returned as an error observation. Its length and a
  bounded ending are recorded in the trace so token truncation can be
  distinguished from other syntax errors without logging an unbounded reply.
- After an exact edit mismatch, the next model schema requires a full-file
  replacement of that same path. The dispatcher enforces this phase even when
  a model ignores its schema; recovery includes the failed edit and rejects a
  replacement that copies a large retained block from another file. Rejected
  full-file responses are discarded from model history, while the compact
  error and authoritative current file remain available. A successful
  replacement restores normal tools.
- Once every model-visible check has passed after the latest mutation, the
  controller immediately runs all independent checks. A fully verified result
  completes without spending another model turn on a summary.
- Repository and tool text is labelled as untrusted data in the system prompt
  and observations.
- Docker runs configured checks with no network, a read-only container root,
  dropped capabilities, PID/memory/CPU limits, and only the disposable repo
  plus read-only acceptance directory mounted.
- Commands have process-group cancellation, timeouts, and bounded output.
- Push, merge, deployment, arbitrary bash, and host credentials are not
  exposed.

Docker does not make generated code trustworthy. Review the diff and check
output before accepting it. The local process backend can access the host with
the current user permissions, so its use is an explicit trusted-repository
fallback.

## Tests

Core tests need no model or API key:

```bash
python -m unittest discover -s tests -v
```

They cover file tools, path escape, writable scope, syntax rejection, unknown
tools, invalid arguments, invalid model JSON, failed commands, action and retry
limits, bounded output, child-process cancellation, full-file recovery,
schema-ignoring models, early verified completion, external acceptance-file
integrity, and a complete scripted bug fix.

The selected public baseline has 23 local regression tests. Stage 2 adds tests
for registry selection, navigation, context compaction, atomic sessions,
safe resume, cancellation cleanup, and counters. The protected feature check
fails before the feature and passes after the scripted repair; an external AST
quality check also rejects obvious unreachable generated code.

See [architecture](docs/architecture.md) and the
[demo outline](docs/demo-script.md) for the delivery diagrams and video plan.

## Stage 2 feature demonstration

The allowlisted `cosmic-python-stage2` configuration uses the pinned Stage 1
baseline and a protected feature check in `demo/stage2_cosmic_acceptance/`.
It rejects non-positive allocation quantities across service and domain logic,
preserves the Stage 1 `add_batch` and `deallocate` APIs, and verifies regression,
quality, and build checks. The protected feature check failed on the recorded
starting commit and passed in the scripted run.

```bash
./.venv/bin/python -m coding_harness start \
  --registry projects.toml \
  --project cosmic-python-stage2 \
  --scripted demo/stage2_scripted.jsonl
```

For a real-model demonstration, start Ollama with `qwen3.8:27b` available and omit `--scripted`. The
four-minute walkthrough is in `docs/demo-script.md`.

## Known limits and credits

The context ceiling counts serialized characters; it does not predict the
model provider's tokenizer. The disposable copy omits Git metadata, so its
change list is compared with a saved baseline. The process backend does not
provide filesystem isolation and is suitable only for reviewed projects; use
Docker for unknown repositories. The Stage 2 feature config uses this reviewed
local process fallback because Docker Desktop is not running in the current
environment. A cancelled Ollama request is recorded as
uncertain when its outcome is not known, even though the harness stops issuing
subsequent actions.

The demo target is the public [Cosmic Python example application](https://github.com/cosmicpython/code).
The harness and Stage 2 feature checks are project code. AI assistance was
used to implement and document this delivery; the team remains responsible for
reviewing the resulting code and recorded checks.

