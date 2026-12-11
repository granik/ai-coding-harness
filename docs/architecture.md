# Architecture

## Components

```mermaid
flowchart LR
    U[CLI user] --> C[CodingHarness controller]
    CLI[CLI] --> G[ProjectRegistry]
    G --> CFG[Trusted TOML configs]
    C --> N[RepositoryNavigator]
    C --> M[Local Ollama or ScriptedModel]
    M -->|JSON tool call| C
    C --> D[Dispatcher]
    D --> W[DisposableWorkspace]
    W --> N
    D --> R[CheckRunner]
    R --> X[Docker sandbox]
    X --> P[Disposable repo]
    X --> A[Read-only acceptance checks]
    W --> P
    C -->|untrusted observation| M
    C --> F[Final verifier]
    F --> R
    C --> O[trace.jsonl and report.json]
    CLI --> S[SessionStore]
    S --> W
    S --> O
```

`CodingHarness` owns the bounded loop. `Dispatcher` validates exact action and
argument shapes before calling a tool. After the edit-mode inspection budget is
used, the controller first asks the model to select one tool and a short intent,
then asks for that tool's complete arguments under its strict schema. These two
model calls produce one harness action. Selector variants list the paths each
tool can use; an explicit path that maps to only one authorized tool can correct
an incompatible tool name, with the alignment recorded in the trace. A single
explicit path also narrows the second-stage argument schema to that file.
`DisposableWorkspace` owns path and
writable-scope checks. `RepositoryNavigator` reads Git metadata from the
read-only source and builds a compact view of the disposable copy using static
AST parsing. `ProjectRegistry` only loads the explicit paths in `projects.toml`.
`SessionStore` writes atomic JSON manifests outside the copied repository and
uses an advisory lock while resuming. `CheckRunner` accepts only trusted commands from TOML;
the model selects a check name rather than submitting shell text.

In `read-only` mode, the controller supplies a schema containing only
repository navigation (`git_status`, `find_symbols`, `module_dependencies`),
`list_files`, `read_file`, `search_files`, and the final response. The
dispatcher independently enforces that allowlist, and final verification checks
that the disposable repository has no changed files without running coding
checks.

## One run

```mermaid
sequenceDiagram
    actor User
    participant CLI
    participant Controller
    participant Model
    participant Dispatcher
    participant Sandbox
    participant Sessions as SessionStore

    User->>CLI: task + trusted config
    CLI->>CLI: verify commit and copy repository
    CLI->>Sessions: create session + baseline fingerprint
    Sessions-->>CLI: session id
    CLI->>Controller: start bounded run
    loop Up to max_actions
        Controller->>Model: task, schema, retained evidence
        Model-->>Controller: one JSON action or tool selection
        opt Edit phase tool selection
            Controller->>Model: selected tool + strict argument schema
            Model-->>Controller: complete tool arguments
        end
        Controller->>Dispatcher: validated action candidate
        Dispatcher->>Sessions: checkpoint action_started
        Dispatcher-->>Controller: ok, error, or denied
        Controller->>Sessions: checkpoint result + counters + workspace fingerprint
        Controller->>Model: untrusted observation
        opt Exact edit cannot be applied
            Controller->>Model: fixed-path replace_file recovery schema
        end
        opt All model-visible checks passed
            Controller->>Sandbox: run every independent check
            Sandbox-->>Controller: exit codes and bounded output
        end
    end
    Controller->>Sandbox: run every configured final check
    Sandbox-->>Controller: exit codes and bounded output
    Controller-->>CLI: changed files, diff, counters, checks
    CLI-->>User: terminal result + JSON report
```

## Context and sessions

Each model request has a hard `max_context_chars` ceiling (32,000 by default).
The count includes serialized message bodies and the JSON schema, and is a
character bound rather than a token estimate. Trusted system/task messages are
kept intact. Old ordinary history is removed first; untrusted tool/check
evidence is labelled and shortened only if needed. If required instructions
alone exceed the limit, the controller stops instead of truncating them.
Tool-argument prompts are rebuilt from the trusted task/config, selected path,
current file evidence, and relevant recent failure feedback; the broad
repository map and unrelated action history are omitted. Trace events record
the size before and after compaction. Model request end events record client
wall time and any timing/token metrics Ollama includes in its response. Ollama
duration metrics are retained in its native nanosecond units; client wall time
is recorded in seconds.

If a model reply is not valid for the active JSON schema, the controller sends
up to two correction requests against that same schema. The correction carries
the parser error and a maximum 400-character untrusted excerpt, while omitting
the malformed full reply from subsequent context. Ollama uses the separately
configured `model.repair_predict_tokens` output ceiling for these requests. A
third malformed response ends the run as `invalid_json_limit`; transport
timeouts continue to be reported as `model_error`.

The project registry maps user-facing IDs to trusted TOML config files. A
session stores its config fingerprint, task and acceptance criteria, starting
commit, writable patterns, configured checks and limits, current disposable
copy, baseline and workspace fingerprints, bounded event history, tool
evidence, counters, last failure, check results, and report path. Model replies,
repository content, and command output remain untrusted. Credentials are not
stored in the manifest.

Before a tool/check starts, the manifest records an `action_started` checkpoint;
after a result, it records completion, current counters and workspace
fingerprint. Session writes use a temporary file, `fsync`, and atomic replace.
Resume reloads configuration from the registry, verifies its fingerprint and
starting commit, checks the disposable copy and saved baseline, and confirms
that the paths remain inside the configured runs directory. Consumed limits are
restored. An `action_started` without a matching result, config mismatch, or
fingerprint mismatch pauses resume. Actions are never replayed automatically.
An OS file lock prevents two processes from resuming the same session.

The CLI stores its PID for `cancel`; that command sends SIGINT. The controller
stops issuing new actions, and the command runner kills and reaps its process
group in `finally`. An interrupted model request or command is marked uncertain
when its outcome is unknown. A person must inspect that checkpoint before the
session can continue.

## Trust boundaries

Trusted inputs are the harness source, TOML configuration, external acceptance
directory, and the human-selected source commit. Model replies, repository
content, and command output are untrusted. The controller never converts text
from an untrusted source into new permissions or an executable command.

The dispatcher enforces recovery phases independently of JSON Schema. After an
exact edit failure, only a complete replacement of the same writable file is
authorized. The recovery context retains the failed edit, and the dispatcher
rejects a large copied block from another retained file before it can mix two
files. The controller removes each generated full-file recovery response from
conversation history after dispatch, so rejected retries cannot grow the next
prompt; the trace still retains the complete action for audit. When all
model-visible checks pass after the latest mutation, the
controller immediately runs the full verification set and can finish without
spending another model turn on a summary.

Existing files must be read before they can be edited; the dispatcher checks
this even if a model reply bypasses the advertised tool schema. For Python
edits, when an exact text anchor has disappeared, a narrowly scoped AST
signature recovery can accept the unique function name and argument list while
preserving the actual annotated signature. The model-visible check list omits
checks that already passed since the last source mutation, and the controller
also denies a direct repeat request. Checks remain available again after a
mutation and are still rerun as required by the automatic and final
verification paths.

The model receives bounded observations. Repository file content is retained
once as current evidence, and failed check output is shortened while preserving
its beginning and end. One unresolved check failure remains visible through
edit recovery. A successful mutation automatically refreshes that same
configured check, updating or clearing the failure without another model turn;
when no check is unresolved, the first configured model-visible lint check runs
as a post-mutation guard. Assertion failures direct repairs toward implementation
code, while test edits remain available for test-code errors and requested new
coverage. The full tool arguments and check output remain in the trace and final
report, so prompt compaction does not remove audit evidence.

Docker is the intended execution boundary. The process backend retains timeout,
resource, process-group, and output controls but is only a compatibility mode
for reviewed local repositories. This environment's Docker daemon was not
running, so the checked-in Stage 2 demo config uses the process fallback only
for the pinned public Cosmic Python checkout. Switch that config to Docker for
a contained demonstration when the daemon is available.

