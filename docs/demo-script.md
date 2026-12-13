# Four-minute product demo

Target length: 3:40. Use the local scripted run for a deterministic capture; say
clearly that it uses recorded replies rather than a live model.

## 0:00–0:25 — Choose an allowed project

Show `projects.toml` and run:

```bash
./.venv/bin/python -m coding_harness projects --registry projects.toml
```

Explain that IDs come from the trusted registry and each entry selects a
reviewed TOML config.

## 0:25–1:05 — Show the protected feature baseline

Show `docker/compose-project.toml`: pinned Cosmic Python commit, only `model.py` and
`services.py` writable, explicit acceptance criteria, and regression,
acceptance, quality, and build checks. The protected feature test is outside
the copied repository. Show its expected initial failure:

```bash
HARNESS_REPO="$PWD/vendor/cosmic-python" \
  ./.venv/bin/python demo/cosmic_acceptance/feature_check.py
```

Explain the failure: zero quantity was accepted by `Batch.can_allocate`.

## 1:05–2:10 — Run navigation, edit, and checks

Run the reproducible feature task:

```bash
./.venv/bin/python -m coding_harness start \
  --registry projects.toml \
  --project cosmic-python-demo \
  --scripted demo/feature_scripted.jsonl
```

Point out `find_symbols`, `module_dependencies`, and the two `read_file` calls.
Show the edits across domain and service logic. The acceptance check covers
positive callers, zero/negative errors, and the existing `add_batch` and
`deallocate` APIs. The result should show 23 regression tests and the feature,
quality, and build checks passing.

## 2:10–2:45 — Inspect saved work

Copy the printed session ID and runs directory into:

```bash
./.venv/bin/python -m coding_harness status <session-id> \
  --runs-dir .harness/project-runs
```

Show the task, counters, state, report, changed files, diff, and check statuses.

## 2:45–3:25 — Demonstrate cancellation cleanup and resume

The recorded feature run completes in one pass, so reproduce interruption and
resume with the deterministic lifecycle tests:

```bash
./.venv/bin/python -m unittest \
  tests.test_sessions.SessionTests.test_cancellation_interrupt_cleans_up_process_group \
  tests.test_sessions.SessionTests.test_cli_resume_reopens_workspace_and_preserves_consumed_turns -v
```

Explain that cancellation kills/reaps the whole command process group. Resume
reopens the same copied tree and preserves consumed turns; an uncertain
interrupted action or fingerprint mismatch pauses instead of replaying it.

## 3:25–3:40 — Close

Point to `docs/architecture.md` for context/checkpoint decisions and note that
this recording used scripted replies. Identify any manual setup, Docker/Ollama
availability, and remaining limitations honestly.
