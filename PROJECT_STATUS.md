# Brain — Project Status / Capabilities (code-verified)

This document describes the **current capabilities present in this repository** based on the code and files inspected on 2026-12-23. It is meant to replace the outdated `README.md` as a practical status snapshot.

## Status note

- `README.md` still labels the project as **“Milestone 2: Execution Engine”** and says “No plugins or skill loading.” (README is outdated relative to code).
- The user stated the project is currently at **Milestone 3C** (not encoded as a milestone marker in code/config; treated as user-provided context).
- This file lists what is **actually implemented in code**, and separately notes what is **not wired / not connected**.

## What this project is

Brain is a local Python runtime for running filesystem-defined workflows as staged tasks with persisted state.

Current implementation focus (from code): workflow loading/validation, task persistence, stage execution engine, MCP discovery/execution scaffold, skill discovery/loading, Python+model skill retrieval/selection scaffolding, and a Qwen/llama.cpp worker + agent harness scaffold.

## Environment / dependencies (from files)

- `config.toml` declares `[worker] provider = "llama_cpp"` and a local OpenAI-compatible endpoint (`http://127.0.0.1:8080/v1`, model `q35-4b`).
- `requirments.txt` (filename as-is) lists:
  - `mcp>=2,<3`
  - `PyYAML>=6.0,<7`
  - `jsonschema>=4.22,<5`
  - `httpx>=0.27,<1`
- Python 3.12+ is indicated by `README.md` commands (`py -3.12 ...`).

## Repository layout (observed)

- `main.py` — CLI entrypoint.
- `config.toml` — runtime configuration (paths, MCP server, skills, harness limits, permissions, worker).
- `core/` — runtime modules.
- `workflows/` — filesystem workflow packages.
- `skills/` — skill packages (`SKILL.md` + optional references/scripts/assets). Many Godot-related skills are present.
- `tasks/active/` — task folders (example completed task present, including per-stage input/output artifacts).
- `database/brain.db` — SQLite DB file exists.
- `tests/` — unittest-based tests and manual/script-style checks.

## CLI capabilities (`main.py`)

### Workflow commands
- `python main.py workflows`
  - Discovers workflow packages under `workflows/` and prints name, version, description, stage count.
- `python main.py inspect <workflow_name>`
  - Loads and validates a workflow and prints stages, instruction file names, and next stage.

### Task commands
- `python main.py task create --workflow <name> --request "<text>"`
  - Validates request is non-empty.
  - Loads/validates workflow.
  - Creates a task record + task folder.
  - Prints task ID, workflow/version, status, current stage, task folder.
- `python main.py task list`
  - Lists tasks from DB (newest first) with status/workflow/current stage.
- `python main.py task show <task_id>`
  - Prints full task JSON including event history.
- `python main.py task run <task_id> --simulate`
  - Runs task through `ExecutionEngine` using `SimulatedWorker` only.
  - **Refuses to run without `--simulate`** (`No real worker is connected yet...`).
- `python main.py task resume <task_id> --simulate`
  - Same simulated-only restriction.
  - If task status is `RUNNING`, calls recovery first, then runs.
- `python main.py task recover`
  - Marks interrupted `RUNNING` tasks as recoverable (see Execution Engine).
- `python main.py task stage-runs <task_id>`
  - Prints stage attempt records from DB as JSON.

### MCP commands
- `python main.py mcp list`
  - Loads configured MCP servers, connects to enabled servers, reports CONNECTED/DISABLED/FAILED and tool counts.
- `python main.py mcp tools [server]`
  - Connects and prints discovered tools (name/title/description/input schema).

### Skill commands
- `python main.py skills list`
  - Discovers valid skills and prints name/description/path; also prints discovery warnings.
- `python main.py skills show <name>`
  - Prints skill metadata.
- `python main.py skills load <name> [--reference <relative_path> ...]`
  - Loads `SKILL.md` instructions and optional reference files.
- `python main.py skills recommend "<request>"`
  - Simple keyword-overlap ranking over name/description/tags.

## Workflow system (`core/workflow_loader.py`)

Implemented behavior:
- Discovers workflow packages as direct child directories of `workflows/` containing `workflow.json`.
- Validates:
  - required string fields: `name`, `version`, `description`
  - folder name matches `workflow.json.name`
  - non-empty `stages` array
  - each stage has `id`, `instructions`, optional `next` (`string` or `null`)
  - instruction file exists and stays inside workflow folder
  - `next` references known stage IDs
  - exactly one terminal stage
  - no cycles
  - all stages reachable from first stage (linear flow requirement)
- Loads instruction file paths relative to workflow directory.

### Current bundled workflow
- `workflows/godot_feature/workflow.json` (v1.0, “Implement and verify a feature in an existing Godot project.”)
  - Stages (linear): `analyze` -> `plan` -> `implement` -> `verify` (terminal)
  - Instruction files: `01_analyze.md`, `02_plan.md`, `03_implement.md`, `04_verify.md`

## Task persistence (`core/database.py`, `core/task_manager.py`)

### SQLite schema (`database/brain.db` path configured)
Tables:
- `tasks`
  - `id` (PK), `workflow_name`, `workflow_version`, `user_request`, `status`, `current_stage`, `task_dir`, `created_at`, `updated_at`
- `task_events`
  - `id` (autoincrement), `task_id`, `event_type`, `details`, `created_at`
- `stage_runs`
  - `id`, `task_id`, `stage_id`, `attempt`, `status`, `input_path`, `output_path`, `error`, `started_at`, `finished_at`
  - unique `(task_id, stage_id, attempt)`

Indexes exist for task status, task events by task, stage runs by task.
DB uses `PRAGMA foreign_keys = ON` and `PRAGMA journal_mode = WAL`.

### TaskManager behavior
- `create_task(workflow_name, user_request)`:
  - creates UUID task ID
  - creates `tasks/active/<task_id>/`
  - writes `task.json` and `request.md`
  - inserts DB row (`status=QUEUED`, `current_stage=<workflow first stage>`)
  - records `TASK_CREATED` event
  - cleans up task folder if persistence fails mid-create
- `list_tasks()` returns DB rows newest-first.
- `get_task()` returns task plus ordered events.
- `sync_task_file()` rewrites `task.json` from DB state.

## Execution engine (`core/execution_engine.py`)

Implemented behavior:
- Executes a task stage-by-stage using a `Worker` protocol (`execute_stage(context) -> StageResult`).
- Only bundled worker: `SimulatedWorker` (returns simulated COMPLETED result; no model call, no project changes).
- Enforces task state rules:
  - cannot run terminal tasks (`COMPLETED`/`FAILED`)
  - only active states (`QUEUED`/`RUNNING`) runnable
  - validates workflow version matches task’s recorded workflow version
- Per stage run:
  - sets task `RUNNING`, records `STAGE_STARTED`
  - computes next attempt number
  - creates `tasks/active/<task_id>/stages/<stage_id>/`
  - writes attempt input packet (`attempt_N_input.md`) containing task/workflow/stage metadata, user objective, stage instructions, previous stage outputs JSON
  - inserts `stage_runs` row as `RUNNING`
  - executes worker
  - writes output JSON (`attempt_N_output.json`) with status/summary/data/error/finish time
  - updates `stage_runs` row
  - on failure: marks task `FAILED` + `STAGE_FAILED`
  - on success: marks task `QUEUED` (next stage) or `COMPLETED` (terminal), records `STAGE_COMPLETED`
- Supports `max_stages` limit (used for pause/step-style execution).
- `recover_interrupted()`:
  - finds tasks with status `RUNNING`
  - marks task `QUEUED` (same `current_stage`)
  - marks in-flight stage runs `INTERRUPTED`
  - records `TASK_RECOVERED` event
  - syncs `task.json`
- `stage_runs(task_id)` returns stage run history.

### Important execution limitation (from code/README)
- `main.py` currently blocks real execution unless `--simulate` is passed.
- No real LLM worker is wired into `ExecutionEngine.run(...)` from CLI.
- README notes at-least-once semantics after interruption; real workers must make side effects retry-safe.

## Qwen / llama.cpp worker scaffold (`core/qwen_worker.py`)

Implemented behavior (not wired into CLI task execution):
- Async `QwenWorker` reads `[worker]` settings from `config.toml`.
- Uses `httpx.AsyncClient` to call OpenAI-compatible `POST /chat/completions`.
- Sends `response_format={"type":"json_object"}` and expects a JSON object response.
- Builds a system prompt that constrains model output to one JSON object:
  - tool call: `{"type":"tool_call","tool":"server.tool_name","arguments":{...}}`
  - final: `{"type":"final","content":"..."}`
- Converts internal message roles for API call:
  - `system` content appended into system prompt
  - `user`/`assistant` passed through
  - `tool` messages converted into user messages containing tool result text
- `respond(messages, tools)` returns parsed JSON dict or raises `QwenWorkerError` on HTTP/timeout/parse issues.
- **New/expanded capability:** `select_skills(request, catalog, project_context="")` asks the same worker for skill selection (no MCP tool exposure in that call), with a dedicated prompt and strict validation.
  - Expected JSON shape: `selected_skills: [{name, reason}, ...]`, `additional_search_terms: [...]`
  - Validates object shape, trims/dedupes names and search terms, rejects invalid entries.

## Agent harness scaffold (`core/agent_harness.py`)

Implemented behavior (not wired into CLI task execution):
- Async `AgentHarness.run(request, context="")` loop.
- Uses `WorkerProtocol.respond(messages, tools)` and `ToolRegistry.describe_tools()`.
- Accepts only worker responses of type `tool_call` or `final` (validates structure).
- Enforces limits:
  - `max_turns` (default 12)
  - `max_tool_calls` (default 8)
- For tool calls:
  - appends assistant tool-call message
  - executes via `ToolRegistry.execute(...)` (permission + schema validation + timeout)
  - serializes tool result to JSON-safe text
  - appends tool result message with success/error status for next model turn
- Returns `HarnessResult(status, content, tool_calls, turns)` with statuses such as `COMPLETED`, `INVALID_WORKER_RESPONSE`, `TOOL_CALL_LIMIT`, `TURN_LIMIT`.

## MCP integration (`core/mcp_manager.py`, `core/mcp_executor.py`, `core/mcp_cli.py`)

Implemented behavior:
- Loads MCP server configs from `config.toml` (`[mcp.servers.<name>]`).
- Validates config (enabled bool, stdio transport only, command/args/env types).
- Resolves command via `PATH` (Windows-aware note in code; uses `shutil.which`).
- Passes a limited process environment allowlist plus server-specific `env` overrides.
- Connects using MCP Python SDK (`mcp.Client`, `StdioServerParameters`) via async context stack.
- Discovers tools with pagination (`list_tools` cursor loop).
- Stores connections and per-server failures.
- `MCPToolExecutor` forwards approved calls to `connection.client.call_tool(...)` (no permission/arg validation there).

### Current configured MCP server (`config.toml`)
- `godot` (enabled, stdio)
  - command: `npx`
  - args: `-y @shin2344234/godot-mcp --project C:/Users/the8b/OneDrive/Desktop/Gdot-Games/fantasy-time`
  - env: `GODOT_PATH = C:/Users/the8b/Downloads/Godot_v4.7.2-stable_win64`
- Note: this is configuration present in repo; actual connection success depends on local machine/tools/project path.

## Tool registry / permission gate (`core/tool_registry.py`)

Implemented behavior:
- Registers MCP tools into namespaced IDs: `<server>.<tool_name>`.
- Captures description + input schema; checks schema validity (`jsonschema Draft202012Validator.check_schema`).
- Rejects duplicate tool IDs and missing names/schemas.
- Permission policy from `config.toml [permissions]`:
  - `allow_all_tools` (default false)
  - `allowed_tools` allowlist
  - `denied_tools` denylist (deny wins)
- Validates tool arguments against schema before execution.
- Executes tool via injected async executor with timeout (`asyncio.wait_for`).
- Exposes tool descriptions for model consumption (`id`, `description`, `input_schema`).

### Current permission posture (`config.toml`)
- `allow_all_tools = false`
- `allowed_tools = []`
- `denied_tools = []`
- Effective result: **no MCP tools are allowlisted** by default.

## Skill system (`core/skill_loader.py`, `core/skill_cli.py`)

Implemented behavior:
- Reads `[skills]` config from `config.toml` (directories list, `max_skill_size_kb`).
- Discovers `SKILL.md` files recursively under configured skill roots.
- Parses YAML frontmatter + markdown body.
- Validates skill metadata:
  - non-empty `name` and `description`
  - name pattern `[a-z0-9][a-z0-9_-]*`
  - enforces max file size for `SKILL.md`
- Detects duplicate skill names.
- Loads skill instructions and optional reference files (must stay inside skill directory; size-limited).
- Recommends skills by simple token overlap score across name/description/tags.

### Skills present (observed)
- `skills/godot-skills/` contains many Godot skill packages (examples seen: `godot-gdscript`, `godot-nodes-scenes`, `godot-animation`, `godot-shaders`, `godot-resources`, `godot-procedural-generation`, `godot-game-architecture`, and multiple `scenario-godot-*` skills). The full set is larger than sampled file reads.

## Skill retrieval / selection (new modules)

### `core/skill_retriever.py`
Implemented behavior:
- Builds a lightweight in-memory skill index from discovered skill metadata (no full instruction bodies loaded for cataloging).
- `catalog()` returns metadata-only entries (`name`, `description`, tags/keywords/triggers/category/related/dependencies).
- `retrieve(...)` combines:
  - query + model-provided search terms
  - exact/word-overlap scoring on name/description/metadata fields
  - phrase bonuses for metadata values
  - synonym expansion (animation/movement/ui/physics/audio/shader/scene/script/network/testing)
  - explicit model-selected skill names (preserved even if low score / over limit)
  - recursive relationship/dependency expansion with cycle protection and depth limit
- Unknown explicit skill names raise `SkillRetrieverError`.
- Stale related/dependency names are ignored (do not fail whole retrieval).
- `load_selected(names)` loads full skill instructions via `SkillLoader` for a deduped name list.

### `core/skill_selector.py`
Implemented behavior:
- Coordinates a Qwen skill-selection round plus Python retrieval/loading.
- `prepare(request, project_context="")` performs the first round; `retrieve_additional(...)` performs follow-up rounds.
- Uses worker `select_skills(...)` with lightweight catalog (not full skill bodies).
- Validates worker selection payload shape and rejects unknown selected skill names.
- Merges Qwen-selected skills, search-term retrieval results, and relationship-expanded skills.
- Tracks selected skills, reasons, sources (`qwen`, `python_retrieval`, `relationship`), scores, search terms, warnings.
- Loads full instructions only for skills not already loaded in the selector instance (cross-round dedupe).
- `build_context()` renders loaded skill instructions/references into a single context string for a reasoning worker.
- Failed rounds roll back round counter (no silent success).

### Status (important)
- These modules are implemented and unit-tested.
- They are **not wired into `main.py`**, task execution, or the agent harness CLI flow yet.

## Tests / checks present

### Automated tests (unittest style)
- `tests/test_task_manager.py` — task creation/persistence basics.
- `tests/test_workflow_loader.py` — workflow validation (valid load, unknown next stage, instruction path escape).
- `tests/test_execution_engine.py` — simulated run order, max_stages pause, terminal rerun rejection.
- `tests/test_agent_harness.py` — harness tool-call flow, allowlist/permission enforcement, arg validation, unknown tool handling.
- `tests/test_skill_retriever.py` — catalog metadata behavior, synonym retrieval, relationship expansion, explicit selection preservation, unknown-skill rejection, deduped loading.
- `tests/test_skill_selector.py` — Qwen+Python selection merge, unknown selection rejection, second-round incremental loading, prepare-before-additional guard, context rendering.
- `tests/test_qwen_skill_selection.py` — Qwen skill-selection response validation (dedupe/shape/error cases).

### Script-style/manual checks
- `tests/test_mcp_registry.py` — connects to configured `godot` MCP server, registers tools, prints counts/sample.
- `tests/test_qwen_connection.py` — sends a simple prompt to configured local Qwen/llama.cpp endpoint and prints JSON response.

### Test execution status
- Not executed in this session (no tests were run here). README documents: `py -3.12 -m unittest discover -s tests -t . -v`.

## What is implemented but not fully wired into the CLI runtime

- `QwenWorker` exists (including skill-selection method) but `main.py` does not use it for task execution.
- `AgentHarness` exists but `main.py` does not use it.
- `MCPToolExecutor` exists but there is no CLI path that runs a model-driven tool loop against MCP.
- `ExecutionEngine` supports real `Worker` protocol, but CLI exposes only `SimulatedWorker` (`--simulate`).
- Skill loading exists in CLI; skill retrieval/selection exists in code but is not integrated into task execution or CLI commands.
- No automatic skill selection/injection into stage execution packets/harness context.

## Operational/safety characteristics visible in code

- Workflow validation prevents invalid stage graphs and path escape for stage instruction files.
- Task creation is DB+filesystem based and attempts cleanup on persistence failure.
- Execution state transitions are constrained (`QUEUED -> RUNNING -> QUEUED/COMPLETED/FAILED`).
- Recovery exists for interrupted runs (at-least-once retry behavior).
- Tool execution is gated by explicit allowlist, denylist, schema validation, and timeout.
- MCP process environment passed to servers is allowlisted (limited variables) plus configured env overrides.
- Skill/reference loading enforces size limits and path containment.
- Skill selection validates model output shape and rejects unknown skill names.

## Known gaps / not present (based on inspected code)

- No real end-to-end "model plans and executes against Godot" CLI command yet.
- No automatic workflow selection.
- No automatic skill selection/injection in execution path.
- No plugin system implementation surfaced in CLI (config has `plugins` path, but no plugin loader code inspected).
- No verification logic beyond workflow stage sequencing and worker result status; "brain independently evaluates verification results" is stated in workflow instructions but not implemented as a separate evaluator in code.
- No packaging/deployment scripts beyond basic repo files.

## Quick factual summary

- **Works as a local orchestrator skeleton:** yes (workflow/task DB/stage engine/simulated runs/recovery/CLI inspection).
- **Can discover MCP tools (if local MCP server is available):** yes (CLI path exists).
- **Can load/list/recommend skills from filesystem:** yes.
- **Can select/retrieve/load relevant skills via Qwen+Python logic:** code exists and is tested, but not wired into CLI/task runtime.
- **Can call local Qwen through harness:** code exists, but not wired into main task flow.
- **Can autonomously modify a Godot project via model+MCP right now from CLI task run:** no (CLI blocks non-simulated runs; tool allowlist empty). 
