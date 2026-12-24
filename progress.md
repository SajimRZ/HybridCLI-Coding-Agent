# Progress Log: Milestone 4 Step 4E

## What Was Done
1. Restored `master_development_roadmap.md` from HEAD after PowerShell 5.1 `Set-Content -Encoding utf8` introduced BOM and mojibake; re-applied only the Step 4A inspection checkboxes (10) and demonstrably completed Step 4I test-category checkboxes (19) via targeted UTF-8 edits. Persistence, execution-integration, command-verifier, and Milestone 4 acceptance checkboxes remain unchecked; `core/database.py` schema edit is additive only, with original formatting preserved.
2. Added `verification_reports` table and 2 indexes to `core/database.py` SCHEMA (`CREATE TABLE IF NOT EXISTS`, `CREATE INDEX IF NOT EXISTS`); existing tables/columns untouched.
3. Added `core/verification/persistence.py`:
   - `serialize_report` / `deserialize_report` / `load_report` (full nested `StageVerificationReport`, `VerificationResult`, `VerificationCheck` fidelity, including `configured` vs `PASSED`, status, checks, details, metadata, timestamps).
   - `report_artifact_path` (`<task_dir>/stages/<stage_id>/attempt_<N>_verification.json`).
   - `save_report`: duplicate-attempt and existing-artifact rejection, atomic temp-file write + replace, transactional DB insert, best-effort compensation on DB failure, `VerificationPersistenceError` on all failures.
   - Repository API: `get_report_row_for_attempt`, `get_report_for_attempt`, `list_report_rows_for_task`, `list_report_rows_for_stage`, `list_reports_for_task`, `list_reports_for_stage`.
4. Added `tests/test_verification_persistence.py` (13 tests) covering round-trip, save/get, unconfigured vs enabled-empty, history lookup, duplicate rejection, malformed JSON/shape, FS/DB failure handling, fresh DB init, legacy DB additive migration, repeated init, and DB reload durability.

## Test Results
| Command | Result |
|---------|--------|
| `py -3.12 -m unittest tests.test_verification_persistence -v` | Ran 13 tests ... OK |
| `py -3.12 -m unittest tests.test_verification_models tests.test_verifier_registry tests.test_verifier_runner tests.test_artifact_exists_verifier tests.test_json_schema_verifier tests.test_verification_persistence tests.test_workflow_loader tests.test_task_manager tests.test_execution_engine -v` | Ran 74 tests ... OK (skipped=2) |

## Error Log
| Error | Attempt | Resolution |
|-------|---------|------------|
| `FileExistsError` from `path.parent.mkdir` not wrapped in OSError handler | 1 | Moved `mkdir` inside artifact-write `try` block |
| Raw `sqlite3.ProgrammingError` from duplicate-check on closed DB | 1 | Wrapped duplicate-check DB exceptions in `VerificationPersistenceError` |
| PowerShell 5.1 `Set-Content -Encoding utf8` corrupted roadmap UTF-8/BOM | 1 | Restored file from HEAD; used `edit` tool for targeted checkbox changes |

## Known Limitations
- No single atomic FS+DB transaction: a crash between JSON replace and DB commit can leave an orphan JSON file without a DB row (DB row is authoritative index; existing artifact is not silently overwritten).
- `core/execution_engine.py` unchanged; verification persistence is not wired into stage execution.
- Two symlink-escape tests skip on this Windows machine due to `WinError 1314` (privilege not held).
- Pre-existing unrelated `tests.test_agent_harness.AgentHarnessTests.test_denied_tool_is_not_executed` failure and missing `httpx`/`yaml` deps in other suites remain untouched; full suite was not claimed passing.

# Progress Log: Milestone 4 Step 4F — ExecutionEngine Integration

## What Was Done
1. Inspected `ExecutionEngine.run()`/`run_async()`, `StageContext`/`StageResult` persistence, `_set_task`, `recover_interrupted`, `Workflow.effective_verification`, verification models/runner/persistence, `main.py`, and existing tests before editing.
2. Added keyword-only DI to `ExecutionEngine.__init__`: `verifier_registry` (fresh `create_builtin_registry()` per instance), `verification_runner` (default `run_verifiers`), `verification_saver` (default `save_report`), `workspace_root` (default `None`). `main.py` injects the built-in registry and real root path.
3. After worker output is persisted and before stage advancement: resolve effective verification, build `VerificationContext` from real runtime data, call `run_verifiers`, persist via `save_report`, and advance only if `report.configured and report.passed and not report.blocking`.
4. `_block_on_verification` marks `stage_runs.status='FAILED'` (verification-specific `error`, original `output_path` untouched), then `_set_task(..., "FAILED", stage_id, "STAGE_VERIFICATION_FAILED", reason)`. Worker failure path unchanged; unconfigured/disabled verification unchanged; no new task statuses or automatic retries.
5. Added `tests/test_execution_engine_verification.py` (22 tests) with fake workers/verifiers covering all required scenarios plus config-resolution, context-construction, and default built-in registry cases.
6. Documented verification participation and limitations in `README.md`; marked only proven Step 4I execution-integration checkboxes in `master_development_roadmap.md` (Milestone 4 acceptance criteria and remaining items unchecked).

## Test Results
| Command | Result |
|---------|--------|
| `py -3.12 -m unittest tests.test_execution_engine_verification -v` | Ran 22 tests ... OK |
| `py -3.12 -m unittest tests.test_execution_engine_verification tests.test_verification_models tests.test_verifier_registry tests.test_verifier_runner tests.test_artifact_exists_verifier tests.test_json_schema_verifier tests.test_verification_persistence tests.test_workflow_loader tests.test_task_manager tests.test_execution_engine -v` | Ran 97 tests ... OK (skipped=2) |
| `py -3.12 -m unittest discover -s tests -t . -v` | Ran 105 tests ... FAILED (failures=1, errors=4, skipped=2) — same pre-existing failures/errors as before Step 4F |
| `py -3.12 -m py_compile main.py core/execution_engine.py tests/test_execution_engine_verification.py` | OK |

# System-prompt bloat — dynamic reduction (investigation + implementation)

## Problem (confirmed from source)
1. `AgentHarness` calls `QwenWorker.respond(messages, registry.describe_tools())` every turn; `respond()` rebuilds the whole system prompt including every allowed tool's full JSON schema each time.
2. `SkillSelector.build_context()` appends ALL loaded skill instructions (+ references) into every stage's system prompt with no aggregate cap.
3. `AgentHarness.run()` appends every MCP tool result to `messages` forever — no truncation/summarization.
4. Skill selection runs an extra `select_skills()` LLM call at prep + after every stage (`retrieve_additional`), and its results grow the loaded-skill set.

## Solution (backward-compatible; new keyword args default to current behavior)
- `core/tool_registry.py`: `describe_tools(*, compact=False, tool_ids=None)`. Compact mode emits a minimal schema (`{type, properties:{name:{type,required}}, required}`) stripping `additionalProperties`/`default`/`examples`/titles. `execute()` still validates against the full internal `ToolSpec`, so compact descriptions are safe to send even for tools never shown in full.
- `core/agent_harness.py`: new `compact_tools=True`, `full_schema_tools=8`, `max_context_chars=None`. Each turn all allowed tools go out compact; recently-used tools are promoted to full schema. Conversation history is pruned to a char budget (system + latest user always kept). Tool-call ids are tracked for promotion.
- `core/skill_selector.py`: `build_context(*, max_skills=None, max_chars=None)` — bounds loaded-skill text (defaults = all, current behavior).
- `core/agent_controller.py`: `AgentStageWorker` accepts the budgets and passes them to `AgentHarness`/`build_context`; controller reads them from `[harness]` / `[skills]` config (opt-in; defaults preserve current behavior).

## Verification
- `py_compile` on all touched files: OK.
- `tests.test_agent_harness` (3 executable tests): OK; the `test_denied_tool_is_not_executed` failure is pre-existing (asserts old wording `"not allowlisted"`, actual message `"Tool is not allowed by global permissions..."`) and untouched.
- `test_execution_engine` + `test_workflow_loader` + `test_task_manager` + verification suites: 75 tests OK (skipped=2) — no regression.
- Direct functional check: compact schema emitted, full-schema validation still rejects bad args (`ToolValidationError`), harness runs a tool call to completion with compact tools and tracks recent tools.
- `test_skill_selector` cannot import in this env (missing `yaml`) — pre-existing, untouched.

## What still defaults to current behavior
`compact_tools` defaults True in `AgentHarness`/`AgentStageWorker` so the controller path sends compact tools by default. `max_context_chars`, `skill_max_chars`, `skill_max_skills` default None (no pruning/bounding) to avoid surprising behavior; enable via config (`[harness] max_context_chars`, `[skills] context_max_chars` / `max_skills`) when needed.

- `core/skill_selector.py`: new `SkillSelector(*, prune_catalog_after_selection=False)`. When True, round 1 (`prepare`) sends the full skill catalog for discovery, and rounds 2+ (`retrieve_additional`) send only previously-selected skill names (plus any skills surfaced by automatic retrieval in round 1 that made it into `self._selected`). The full catalog is not re-transmitted on every selection call. Defaults to `False` to preserve current behavior; enable via config `[skills] prune_catalog_after_selection = true` (wired through `agent_controller.py`).
- Tools left unchanged: full/compact tool catalog behavior is as previously implemented (`compact_tools=True` default in `AgentHarness`).

## Verification (skill pruning)
- `py_compile` on `core/skill_selector.py` and `core/agent_controller.py`: OK.
- Functional check: round 1 catalog = all 4 skills; round 2 catalog (prune=True) = 2 previously-selected skills; round 2 catalog (prune=False) = all 4 skills.
- Regression suite: 86 tests, 1 pre-existing failure (`test_denied_tool_is_not_executed`), 2 skipped — no regressions.

- `core/skill_selector.py`: added three-option skill-selection recovery fallback chain (new tests in `tests/test_skill_selector.py`):
  - Option 1 (fuzzy match): `difflib.get_close_matches` auto-corrects close-but-wrong skill names (e.g. `godot-anim` → `godot-animation`, `godot-expert` → `scenario-godot-expert`) with cutoff 0.6. Resolved skills are used automatically with a reason note.
  - Option 2 (suggestions + retry): if fuzzy matching is incomplete, `project_context` is enhanced with per-skill suggestions (closest valid names, cutoff 0.3) and `select_skills()` is retried.
  - Option 3 (full valid names + retry): if option 2 also fails, `project_context` is enhanced with the ERROR and the complete list of valid skill names, and `select_skills()` is retried once more.
  - If all 3 options fail, `SkillSelectionError` is raised with the unknown skill names.
  - Default behavior unchanged: all new logic only triggers when Qwen selects an unavailable skill name.

## System-prompt bloat — comprehensive fix (hybrid Python + file system)

### Problem
- 26+ loaded skills' full instructions injected into every stage's system prompt
- Full JSON Schema tool catalog sent on every LLM turn
- Tool results accumulate indefinitely in conversation history
- No context handoff between stages — each stage starts blind

### Solution (implemented)

**1. `config.toml`:**
- `[worker] timeout_seconds`: 180 → 240
- `[skills] skill_full_max = 3` — max skills to include full SKILL_VAR instructions per stage

**2. `core/skill_selector.py`:**
- `build_index()` — lightweight `{name, one_line_description, query}` for ALL loaded skills (sent every turn)
- `get_full_instructions(names)` — full SKILL_VAR instructions for specific skill names only
- `select_relevant_skills(instructions, max_skills)` — keyword-match skills to stage instructions

**3. `core/execution_engine.py`:**
- `StageContext`: added `attempt: int = 0` and `previous_handoff: dict | None = None`
- Loop tracks `previous_handoff` across stages and passes it via StageContext
- Extracts handoff from `result.data["handoff"]` for next-stage chaining

**4. `core/agent_controller.py`:**
- `AgentStageWorker`:
  - Two-tier skill context: skill index (all skills, lightweight) + SKILL_VAR (top-3 relevant skills, full instructions)
  - Stage handoff: loaded from disk (previous attempt), saved to disk (current attempt)
  - Handoff includes: status, summary, tool_calls, turns, loaded_skills, recommended_skills, retrieval_error
  - On retry, previous handoff + failure reason injected into stage context

**5. `core/agent_harness.py`:** (already implemented)
- `compact_tools=True` — minimal tool schemas every turn
- `full_schema_tools=8` — promote recently-used tools to full schema
- `max_context_chars` — prune old conversation history

### Retry / verification rerun support
Handoff is persisted to disk (`attempt_N_handoff.json`) alongside stage output. On retry:
- Previous attempt's handoff is loaded from disk
- Verification failure reason is included in stage context
- SKILL_VAR subset is rebuilt based on stage instructions + handoff recommendations

### Verification
- `py_compile` on all touched files: OK
- Regression suite: 86 tests, 1 pre-existing failure (`test_denied_tool_is_not_executed`), 2 skipped — no regressions
- Live task test (task `0ff048a7-08a2-449f-a639-30f661cadae6`): **COMPLETED**
  - analyze: 4 tool calls, 5 turns — MCP tools actually executed
  - plan: 0 tool calls, 1 turn (Qwen returned final, tool call in markdown fence)
  - implement: 0 tool calls, 1 turn (same markdown fence issue)
  - verify: 4 tool calls, 5 turns — MCP tools executed
  - Final answer: **2 scene files** (`world.tscn`, `player.tscn`)
  - Handoff files persisted for all 4 stages (`attempt_1_handoff.json`)
  - No timeout — completed within 240s timeout (previous run timed out at stage "plan" with 180s)
