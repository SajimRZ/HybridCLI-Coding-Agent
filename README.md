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

## What is intentionally not connected yet

- No Qwen/llama.cpp API calls.
- No MCP client or Godot connection.
- No plugins or skill loading.
- No automatic workflow selection or task-specific planning.
- No real implementation is performed by `--simulate`.

The `Worker` protocol is the seam where the single Qwen worker will be connected in the next milestone. Python remains authoritative for state transitions and stage order. A worker can report a result; it cannot directly change task state.
