# Brain — Milestone 2: Execution Engine

Python 3.12+, standard library only. This milestone adds a persistent stage state machine and a worker interface. The only bundled worker is an explicitly simulated test worker.

## Existing Milestone 1 commands

```powershell
py -3.12 main.py workflows
py -3.12 main.py inspect godot_feature
py -3.12 main.py task create --workflow godot_feature --request "Find the player and create a four-directional walking animation."
py -3.12 main.py task list
py -3.12 main.py task show TASK_ID
```

## Test the execution engine safely

Use a newly created task, or the existing queued task ID:

```powershell
py -3.12 main.py task run TASK_ID --simulate
```

This passes each stage through a fake worker, records stage inputs/outputs and events, and advances the task state. It does NOT call Qwen, access Godot, or modify a game project. The output is deliberately labelled SIMULATED.

Inspect the stage history:

```powershell
py -3.12 main.py task stage-runs TASK_ID
py -3.12 main.py task show TASK_ID
```

Run the test suite:

```powershell
py -3.12 -m unittest discover -s tests -t . -v
```

## Recovery

If the process exits while a task is RUNNING, the next startup/operator action can recover it:

```powershell
py -3.12 main.py task recover
```

This marks any in-flight stage attempt INTERRUPTED, puts the task back in QUEUED at the same stage, and records a recovery event. Re-running the task starts a new attempt. This is at-least-once execution: a real worker must make file operations safe to retry or verify before repeating them.

## Independent stage verification

Workflows may declare a `verification` block at workflow level and/or per stage (`enabled` plus a `verifiers` array of `{name, required, config}`). A stage-level block replaces the workflow default entirely; `enabled: false` disables verification for that stage.

For each successful stage attempt with enabled verification, `ExecutionEngine` runs the configured Python verifiers **after** the original worker output is persisted and **before** advancing the workflow:

- The worker result (`attempt_<N>_output.json`) is never replaced or rewritten by verification.
- A separate report (`attempt_<N>_verification.json` plus a `verification_reports` database row) records every check, status (`PASSED`/`FAILED`/`ERROR`/`SKIPPED`), and aggregation outcome.
- Required `FAILED`, `ERROR`, or `SKIPPED` checks, an enabled empty verifier list, and integration/persistence failures block advancement: the stage run becomes `FAILED`, the task becomes `FAILED` with a `STAGE_VERIFICATION_FAILED` event, and no retry is triggered automatically.
- Optional failures/errors/skips are persisted but do not block advancement.
- Workflows without verification configuration, or with verification disabled, retain the original execution behavior and produce no verification report.

The built-in verifiers are `artifact_exists` and `json_schema`; both resolve paths relative to the stage directory. Verifier execution is coordinated by `core/verification/runner.py` and independent of Qwen, AgentHarness, and MCP. Command/shell verifiers are not implemented.

Current limitations: there is no single atomic filesystem+database transaction for reports (the database row is authoritative; a crash between writing the JSON artifact and committing the row can leave an orphan file), no CLI/MCP view of verification reports, and no automatic retries after verification blocks a stage.

## What is intentionally not connected yet

- No Qwen/llama.cpp API calls.
- No MCP client or Godot connection.
- No plugins or skill loading.
- No automatic workflow selection or task-specific planning.
- No real implementation is performed by `--simulate`.

The `Worker` protocol is the seam where the single Qwen worker will be connected in the next milestone. Python remains authoritative for state transitions and stage order. A worker can report a result; it cannot directly change task state.
