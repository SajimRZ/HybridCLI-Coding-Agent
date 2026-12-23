# BRAIN
## Master Development Roadmap & Implementation Checklist

**Project:** Brain — Deterministic Hybrid AI Runtime  
**Architecture:** Python orchestration + local LLM reasoning worker + filesystem-defined workflows and skills + extensible tools and plugins  
**Primary model:** Qwen3.5-4B through llama.cpp  
**Primary integration:** MCP  
**Development approach:** Incremental, test-driven, modular implementation

---

# PART 1 — PROJECT VISION AND ARCHITECTURE

## 1.1 What Brain is supposed to become

Brain is a locally operated, extensible AI execution system.

It is not intended to be another general-purpose agent framework or a wrapper around an LLM API.

The central idea is that an AI system becomes more capable when it is given the correct:

- Instructions.
- Tools.
- Data.
- Context.
- Workflow.
- Permissions.
- Verification mechanisms.

Brain should manage these components deterministically through Python.

The language model is a reasoning worker inside the system. It should not be responsible for controlling the system itself.

### Core architectural principle

**The model reasons. Python controls.**

The model is responsible for:
- Understanding requests.
- Interpreting instructions.
- Producing plans.
- Choosing among available tools.
- Calling tools through the harness.
- Analyzing tool results.
- Producing structured outputs.

Python is responsible for:
- Workflow execution.
- Task state and persistence.
- Tool registration.
- Tool permissions.
- Skill discovery and retrieval.
- Context construction.
- Verification.
- Retry and recovery policies.
- Artifact management.
- Resource management.
- Logging and audit history.

The model must never be the final authority on whether an operation was successful.

## 1.2 Existing architecture

The current architecture should be preserved and extended.

```text
Brain/
│
├── main.py
├── config.toml
│
├── core/
│   ├── workflow_loader.py
│   ├── task_manager.py
│   ├── execution_engine.py
│   ├── agent_controller.py
│   ├── agent_harness.py
│   ├── qwen_worker.py
│   ├── mcp_manager.py
│   ├── tool_registry.py
│   ├── skill_loader.py
│   ├── skill_retriever.py
│   └── skill_selector.py
│
├── workflows/
│   └── godot_feature/
│       ├── workflow.json
│       ├── 01_analyze.md
│       ├── 02_plan.md
│       ├── 03_implement.md
│       └── 04_verify.md
│
├── skills/
│
├── plugins/
│
├── tasks/
│   ├── active/
│   └── completed/
│
├── recovery/
│
├── database/
│
├── logs/
│
└── tests/
```

This is a conceptual representation. Always inspect the actual repository before changing paths or introducing new files.

## 1.3 Architectural rules

These rules apply to every milestone.

1. Python remains the authoritative orchestrator.
2. The LLM must not modify task states directly.
3. The LLM must not bypass the tool registry.
4. All tool calls must pass through permission checks and argument validation.
5. Workflows define domain-specific behavior.
6. The execution engine must remain domain-independent.
7. Skills provide instructions and knowledge, not unrestricted system authority.
8. Plugins must not require modifications to the core execution engine for every new integration.
9. Important operations must be persisted.
10. Failures must be observable and recoverable.
11. Existing workflows must remain compatible unless a migration is explicitly planned.
12. Never silently convert a failure into success.
13. Never assume that a model's completion message proves that a requested change happened.
14. Avoid loading entire project directories or all skill contents into the model context.
15. Prefer structured artifacts over passing large conversational histories between stages.

---

# PART 2 — CURRENT BASELINE

## 2.1 Existing completed functionality

The following functionality has already been implemented and tested during earlier development.

- [x] Workflow discovery and loading.
- [x] Workflow validation.
- [x] Task creation and management.
- [x] SQLite persistence.
- [x] Task state transitions.
- [x] Stage execution.
- [x] Stage output and artifact persistence.
- [x] Async execution engine.
- [x] Interrupted-task recovery foundation.
- [x] MCP client manager.
- [x] MCP server connection.
- [x] MCP tool discovery.
- [x] Tool registry.
- [x] Tool schema validation.
- [x] Tool permissions.
- [x] Agent harness.
- [x] Qwen worker.
- [x] Skill discovery.
- [x] Skill metadata parsing.
- [x] Skill retrieval.
- [x] Skill selection.
- [x] Selective skill loading.
- [x] Agent controller.
- [x] Workflow runtime configuration.
- [x] End-to-end Godot MCP execution.

The existing system has demonstrated that a task can be created, processed by Qwen, connected to Godot through MCP, and executed through the Brain workflow engine.

This is the foundation. The following milestones extend its reliability and capabilities.

---

# PART 3 — MILESTONE 4: VERIFICATION ENGINE

**Priority: Highest**

## 3.1 Objective

Build an independent verification system.

Currently, the model can execute a stage and report that it succeeded.

That is insufficient.

Brain needs to independently establish whether the expected result actually exists.

For example:

A model might say:

"I created the walking animation."

But Brain should independently check:

- Does the animation exist?
- Does the animation contain the expected tracks?
- Are the expected directions represented?
- Does the project still load?
- Are there relevant errors?

The model's response is evidence, not proof.

## 3.2 Design requirements

The verification system must:

- Be controlled by Python.
- Be independent of the LLM's success claims.
- Support multiple verifier types.
- Be configurable through workflow files.
- Return structured verification results.
- Persist verification history.
- Integrate with the execution engine.
- Support multiple checks per stage.
- Support mandatory and optional checks.
- Support future custom verifiers without hardcoding domains into the core.

Do not build a Godot-specific verification engine.

Build a generic verification framework that Godot workflows can configure.

## 4.3 Step 4A — Inspect the existing architecture

Before writing code:

- [x] Inspect `core/execution_engine.py`.
- [x] Inspect `core/workflow_loader.py`.
- [x] Inspect `core/task_manager.py`.
- [x] Inspect the current workflow JSON format.
- [x] Inspect the existing artifact format.
- [x] Inspect task and stage database schemas.
- [x] Inspect all relevant tests.
- [x] Identify exactly where a stage becomes COMPLETED.
- [x] Identify where stage outputs are persisted.
- [x] Identify how workflow compatibility is currently maintained.

Deliverable: a short architecture report identifying the correct integration points.

Do not modify code during this inspection step.

## 4.4 Step 4B — Create the verification data model

Introduce a structured verification result.

A proposed conceptual model:

```python
@dataclass
class VerificationCheck:
    verifier_id: str
    status: str
    required: bool
    message: str
    details: dict
```

And:

```python
@dataclass
class VerificationResult:
    status: str
    checks: list[VerificationCheck]
    summary: str
    verified_at: str
```

The implementation may use a different structure if it better fits existing conventions.

### Required statuses

At minimum:

- PASSED
- FAILED
- SKIPPED
- ERROR

The overall verification result should distinguish:

- All required checks passed.
- At least one required check failed.
- A verifier could not execute.
- No verification was configured.

Do not confuse SKIPPED with PASSED.

### Important distinction

A verifier returning ERROR means the verification mechanism itself failed.

A verifier returning FAILED means the verification mechanism ran and established that the requirement was not satisfied.

These are different situations and must remain distinguishable.

Tasks should not be marked successful merely because a verifier crashed.

## 4.5 Step 4C — Create the verifier interface

Create a generic verifier protocol or abstract interface.

Suggested location:

```text
core/
    verification/
        __init__.py
        models.py
        base.py
```

The interface should allow different verifier implementations.

Conceptually:

```python
class Verifier:
    async def verify(self, context):
        ...
```

The context should contain only the information a verifier needs, such as:

- Task ID.
- Workflow name and version.
- Stage ID.
- User request.
- Stage output.
- Task directory.
- Previous artifacts.
- Verification configuration.

Avoid coupling verifiers directly to Qwen.

A verifier must be callable by Python without asking the model whether verification should pass.

## 4.6 Step 4D — Build the verifier registry

Suggested location:

```text
core/verification/
    registry.py
```

The registry should:

- Register available verifier types.
- Resolve configured verifier names.
- Validate verifier configuration.
- Reject unknown verifier types.
- Execute the appropriate verifier.
- Normalize returned results.
- Handle verifier exceptions.

Do not implement a large plugin architecture inside this registry.

It should be a small, focused system.

## 4.7 Step 4E — Implement the initial generic verifiers

Start with simple verifiers.

### Verifier 1: Artifact existence

Check whether an expected artifact exists.

Example:

```json
{
  "type": "artifact_exists",
  "path": "implementation_report.json"
}
```

Requirements:

- Resolve paths relative to the task directory.
- Reject path traversal.
- Distinguish missing artifacts from invalid paths.
- Do not silently accept directories when files are expected.

### Verifier 2: JSON validity

Check whether a JSON artifact:

- Exists.
- Can be parsed.
- Contains the expected top-level structure.

### Verifier 3: JSON schema

Validate a JSON artifact against a configured schema.

Use a maintained JSON Schema validator already compatible with the project where possible.

### Verifier 4: File existence

Check whether a requested project file exists.

This should use an explicitly configured project root and safe path resolution.

### Verifier 5: Command execution

Support an explicitly configured command verifier.

Requirements:

- No arbitrary shell command generated by the LLM.
- Commands must originate from trusted workflow configuration.
- Use argument arrays rather than shell string execution where possible.
- Apply execution timeouts.
- Capture standard output and standard error.
- Record exit codes.
- Restrict working directories.
- Avoid allowing arbitrary environment-variable injection.
- Handle process termination and timeouts.
- Do not expose secrets in logs.

This verifier should be optional and disabled unless configured.

### Verifier 6: MCP-based verification

Allow future verifiers to query external tools through the existing controlled tool infrastructure.

Do not bypass the tool registry.

Do not create a second unrestricted MCP client inside the verification subsystem.

For now, define the integration boundary and tests. A Godot-specific verifier can be implemented in a later step.

## 4.8 Step 4F — Add workflow-defined verification

Extend the workflow format without breaking existing workflows.

A conceptual example:

```json
{
  "name": "godot_feature",
  "version": "1.0",
  "description": "Implement a Godot feature",

  "stages": [
    {
      "id": "analyze",
      "instructions": "01_analyze.md",
      "next": "plan"
    },
    {
      "id": "plan",
      "instructions": "02_plan.md",
      "next": "implement"
    },
    {
      "id": "implement",
      "instructions": "03_implement.md",
      "next": "verify"
    },
    {
      "id": "verify",
      "instructions": "04_verify.md",
      "next": null
    }
  ],

  "verification": {
    "implement": {
      "checks": [
        {
          "id": "report_exists",
          "type": "artifact_exists",
          "required": true,
          "path": "implementation_report.json"
        }
      ]
    }
  }
}
```

This is an example of the desired configuration style, not a requirement to copy this exact schema.

The workflow loader must validate:

- Verification configuration structure.
- Unique verifier IDs.
- Supported verifier types.
- Required fields.
- Correct value types.
- Safe paths.
- Valid stage references.
- Valid verifier-specific settings.

Existing workflows without a verification section must continue to load.

Decide and document how an unconfigured stage behaves. It must not be falsely reported as independently verified.

## 4.9 Step 4G — Integrate verification into ExecutionEngine

The execution engine should:

1. Execute the stage worker.
2. Receive the stage result.
3. Persist the stage output.
4. Load the stage's verification configuration.
5. Execute configured verifiers.
6. Persist every verification check.
7. Calculate the overall verification result.
8. Decide whether the stage can advance.
9. Record the outcome.

A conceptual flow:

```text
Stage starts
    |
    v
Qwen executes stage
    |
    v
Stage result received
    |
    v
Persist output
    |
    v
Run Python verifiers
    |
    +---- Required checks pass ----> Stage may complete
    |
    +---- Required check fails ----> Stage verification failure
    |
    +---- Verifier errors ---------> Verification error
```

Important:

- Do not allow the LLM to override a failed required check.
- Do not mark a stage COMPLETED before required verification has finished.
- Do not discard the original stage output when verification fails.
- Preserve the verification result independently from the model response.
- Preserve existing execution behavior for legacy workflows where verification is not configured.

The execution engine should coordinate verification, not contain domain-specific verification logic.

## 4.10 Step 4H — Add verification persistence

Inspect the existing database schema before deciding how to persist results.

Possible approaches:

- A new `verification_runs` table.
- A related `verification_checks` table.
- A structured verification artifact associated with each stage run.

Choose the simplest design that supports:

- Multiple verification runs per stage.
- Multiple checks per verification run.
- Historical results.
- Failed checks.
- Retry history.
- Timestamps.
- Task and stage relationships.

Use database migrations or a safe schema initialization strategy consistent with the existing database architecture.

Do not destroy existing task data.

## 4.11 Step 4I — Write tests

Required test categories:

**Data model**
- [x] Successful verification result.
- [x] Failed verification result.
- [x] Error result.
- [x] Skipped result.
- [x] Overall result aggregation.

**Verifier registry**
- [x] Register verifier.
- [x] Resolve verifier.
- [x] Reject unknown verifier.
- [ ] Reject malformed configuration.
- [x] Handle verifier exception.

**Artifact verifiers**
- [x] Existing file passes.
- [x] Missing file fails.
- [x] Valid JSON passes.
- [x] Invalid JSON fails.
- [x] Valid schema passes.
- [x] Invalid schema fails.
- [x] Path traversal is rejected.

**Command verifier**
- [ ] Successful exit code.
- [ ] Failed exit code.
- [ ] Timeout.
- [ ] Captured output.
- [ ] Unsafe command configuration rejected.

**Workflow integration**
- [x] Valid verification configuration loads.
- [x] Invalid verification configuration is rejected.
- [ ] Unknown stage references are rejected.
- [x] Old workflows without verification still load.

**Execution integration**
- [x] Stage advances after successful required checks.
- [x] Stage does not advance after failed required checks.
- [x] Verifier ERROR is persisted.
- [x] Original stage output remains available.
- [x] Verification history survives database reload.

## 4.12 Milestone 4 acceptance criteria

Milestone 4 is complete only when:

- [ ] The verifier system is independent of Qwen.
- [ ] Multiple verifier types can be registered.
- [ ] Workflows can configure verifiers.
- [ ] Verification results are structured.
- [ ] Results are persisted.
- [ ] The execution engine respects required verification.
- [ ] Legacy workflows still work.
- [ ] All tests pass.
- [ ] A real workflow demonstrates successful verification.
- [ ] A real workflow demonstrates failed verification.
- [ ] The model cannot simply declare a failed verification successful.

---

# PART 4 — MILESTONE 5: FAILURE RECOVERY ENGINE

## 5.1 Objective

Build a recovery system that can respond intelligently and deterministically when a stage fails or verification fails.

The current system already has a foundation for interrupted-task recovery.

This milestone extends that foundation into controlled execution recovery.

The system should distinguish:

1. Model execution failure.
2. Tool execution failure.
3. Verification failure.
4. Verification system error.
5. Network or MCP failure.
6. Timeout.
7. Interrupted execution.
8. Invalid output.
9. Unrecoverable configuration errors.

Different failures require different responses.

## 5.2 Step 5A — Design a structured failure model

Suggested conceptual fields:

```python
@dataclass
class FailureRecord:
    task_id: str
    stage_id: str
    category: str
    message: str
    details: dict
    retryable: bool
    attempt: int
```

The actual implementation should follow existing project conventions.

Define failure categories and their meanings.

For example:

| Category | Example | Typical handling |
|---|---|---|
| MODEL_ERROR | Worker unavailable | Retry with limits |
| TOOL_ERROR | MCP call failed | Retry if transient |
| VERIFICATION_FAILED | Expected file missing | Repair stage |
| VERIFICATION_ERROR | Verifier crashed | Investigate verifier |
| TIMEOUT | Execution exceeded limit | Controlled retry |
| CONFIGURATION_ERROR | Invalid workflow | Stop |
| PERMISSION_ERROR | Tool denied | Stop or request configuration change |
| INTERRUPTED | Process stopped | Recover task |

Do not automatically retry every failure.

## 5.3 Step 5B — Build retry policies

Retry behavior must be defined by Python.

A conceptual workflow configuration:

```json
{
  "recovery": {
    "max_attempts": 3,
    "retry_on": [
      "TOOL_ERROR",
      "TIMEOUT",
      "VERIFICATION_FAILED"
    ],
    "retry_delay_seconds": 2
  }
}
```

The exact schema should be designed after inspecting existing workflow and task models.

Requirements:

- Configurable retry limits.
- Per-stage retry settings.
- Optional failure-category filters.
- Clear attempt numbering.
- No infinite retries.
- No silent retry of permission failures.
- No retry of invalid workflow configuration.
- No duplicate persistence of completed operations.

Retries must be observable in task history.

## 5.4 Step 5C — Preserve failure artifacts

Create a predictable failure-artifact structure.

Conceptually:

```text
tasks/
    active/
        TASK_ID/
            artifacts/
            stages/
            failures/
                stage_analyze/
                    attempt_1.json
                    attempt_2.json
```

Every failure record should preserve relevant information:

- Original stage request.
- Stage instructions or instruction reference.
- Model response.
- Tool calls.
- Tool errors.
- Verification results.
- Relevant artifact references.
- Attempt number.
- Timestamp.

Avoid copying entire project directories or huge logs into recovery folders.

Store references where possible.

## 5.5 Step 5D — Build the recovery decision engine

The recovery engine should decide:

- Is the failure retryable?
- Should the current stage be repeated?
- Should a previous stage be revisited?
- Is human intervention required?
- Should the task stop?

Do not let Qwen decide the retry limit or bypass recovery policy.

The model may recommend a repair strategy, but Python validates and enforces the decision.

Suggested structure:

```text
core/
    recovery/
        __init__.py
        models.py
        policies.py
        engine.py
        artifact_store.py
```

Keep the recovery system separate from the main execution engine.

The execution engine should call it through a clear interface.

## 5.6 Step 5E — Give Qwen useful failure context

When a stage is retried, Qwen should receive:

- The original task request.
- The stage instructions.
- Relevant previous stage outputs.
- The failure reason.
- The failed verification checks.
- Relevant tool errors.
- A summary of what was attempted.
- The remaining retry budget.

Do not dump the entire task history into the prompt.

Construct a compact failure context.

The model should understand that it is repairing a failed attempt rather than starting from scratch.

## 5.7 Step 5F — Handle interrupted tasks

Extend the existing interrupted-task recovery.

Test scenarios:

- Process stops during a stage.
- Process stops during a tool call.
- Process stops after stage output but before verification.
- Process stops during verification.
- Process stops after verification but before stage transition.
- Process stops during task finalization.

Recovery must not assume that an interrupted operation completed.

Use persisted state and idempotency where possible.

For operations that cannot safely be repeated, mark them for inspection rather than blindly retrying.

## 5.8 Step 5G — Add tests

- [ ] Retryable failure is retried.
- [ ] Non-retryable failure is not retried.
- [ ] Retry limit is respected.
- [ ] Attempt history is preserved.
- [ ] Failure artifacts are written.
- [ ] Failed verification can trigger repair.
- [ ] Tool errors are classified correctly.
- [ ] Interrupted tasks recover correctly.
- [ ] Recovery does not execute completed stages unnecessarily.
- [ ] Recovery state survives process restart.
- [ ] Human intervention can be represented.

## 5.9 Milestone 5 acceptance criteria

- [ ] Failures have structured classifications.
- [ ] Retry policies are configurable.
- [ ] Recovery is controlled by Python.
- [ ] Failure history is persisted.
- [ ] Failed verification can initiate a repair attempt.
- [ ] Interrupted operations are handled safely.
- [ ] Infinite retries are impossible.
- [ ] Recovery tests pass.

---

# PART 5 — MILESTONE 6: PERSISTENT PROJECT MEMORY

## 6.1 Objective

Build a project-context system that preserves useful knowledge across tasks.

Currently, tasks have their own stage outputs and artifacts.

However, a new task should not have to rediscover everything about a project.

Brain should be able to reuse validated project information.

This is not simply a conversation-history database.

It is structured, project-scoped knowledge.

## 6.2 Memory design principles

Separate different kinds of information.

### Project facts

Examples:

- Project uses Godot 4.7.
- Main player scene is `player.tscn`.
- Player movement is implemented in `player.gd`.
- The project uses a particular input configuration.

### Project decisions

Examples:

- Movement uses velocity-based physics.
- Animation is controlled through an AnimationTree.
- Certain scenes should not be modified.

### Project structure

Examples:

- Scene hierarchy.
- Important directories.
- Script relationships.
- Asset locations.

### Historical task records

Examples:

- Feature implemented.
- Files modified.
- Verification results.
- Errors encountered.
- Decisions made.

### Known issues

Examples:

- A script has a known warning.
- A particular tool operation frequently fails.
- A project dependency is missing.

These categories should not be mixed indiscriminately.

## 6.3 Step 6A — Inspect existing persistence

- [ ] Inspect task and event database models.
- [ ] Inspect artifact storage.
- [ ] Inspect workflow output conventions.
- [ ] Identify which information is already persisted.
- [ ] Identify duplicated information.
- [ ] Identify project identity and project-root handling.

Do not create a second database until the existing architecture has been evaluated.

## 6.4 Step 6B — Design project identity

A project needs a stable identity.

Possible identifying information:

- Project root.
- Project configuration.
- Project-specific metadata.
- Optional user-assigned project name.

Do not rely only on a folder name.

The system should distinguish two unrelated projects with the same directory name.

Consider how project paths may change.

## 6.5 Step 6C — Design the project knowledge model

A conceptual record:

```python
@dataclass
class ProjectKnowledge:
    project_id: str
    category: str
    key: str
    value: dict
    source_task_id: str | None
    confidence: float | None
    updated_at: str
```

This is an initial concept, not a mandatory final implementation.

Knowledge should have provenance.

Brain must know where information came from.

For example:

- Discovered by a project scan.
- Reported by a model.
- Confirmed by a verifier.
- Supplied by the user.
- Imported from a configuration file.

Do not treat all sources as equally trustworthy.

## 6.6 Step 6D — Build project scanning

Create a generic project discovery interface.

Different project types may eventually have different scanners.

A scanner should be able to:

- Identify project metadata.
- Discover relevant directories.
- Identify important files.
- Build a lightweight project inventory.
- Detect changes.
- Update project context.

Avoid scanning everything.

Use configurable exclusions for:

- Build outputs.
- Dependency folders.
- Caches.
- Version-control internals.
- Large generated assets.
- Temporary files.

A generic scanner should not contain Godot-specific assumptions.

Godot-specific discovery belongs in a Godot integration or workflow.

## 6.7 Step 6E — Build memory retrieval

The memory system should expose queries such as:

- Get project overview.
- Find knowledge about a file.
- Find previous decisions related to a task.
- Find previous failures.
- Find relevant completed tasks.
- Find recently modified files.

Initially, use structured SQLite queries and metadata-based retrieval.

Do not immediately introduce embeddings or a vector database.

Measure whether semantic retrieval is actually needed.

## 6.8 Step 6F — Build memory updates

A completed task may produce candidate knowledge updates.

However, Qwen must not silently write arbitrary facts into persistent memory.

Use a controlled update process:

1. Model proposes a knowledge update.
2. Python validates the structure.
3. Source and provenance are recorded.
4. Verification evidence is attached where available.
5. The update is stored.
6. Conflicting knowledge is flagged.

User-provided information should retain its origin and should not be silently overwritten by model-generated guesses.

## 6.9 Step 6G — Build memory context injection

When a task begins:

1. Identify its project.
2. Retrieve a compact project overview.
3. Retrieve knowledge relevant to the request.
4. Retrieve related historical decisions.
5. Retrieve known issues.
6. Pass the selected context to the skill selector and worker.

Do not inject the entire project database into Qwen.

Use context budgets.

## 6.10 Step 6H — Add tests

- [ ] Project identity is stable.
- [ ] Different projects remain isolated.
- [ ] Knowledge provenance is stored.
- [ ] Project scanning respects exclusions.
- [ ] Project changes can be detected.
- [ ] Memory queries return relevant records.
- [ ] Conflicting knowledge is handled.
- [ ] User-provided facts are preserved.
- [ ] Context retrieval is bounded.
- [ ] Task history remains accessible.
- [ ] Memory survives process restart.

## 6.11 Milestone 6 acceptance criteria

- [ ] Brain recognizes previously encountered projects.
- [ ] Project information persists across tasks.
- [ ] Knowledge has provenance.
- [ ] Context is retrieved selectively.
- [ ] Memory updates are validated.
- [ ] Different projects are isolated.
- [ ] No mandatory vector database dependency.
- [ ] Tests pass.

---

# PART 6 — MILESTONE 7: EXTENSIBLE PLUGIN SYSTEM

## 7.1 Objective

Build a plugin architecture that lets Brain gain new capabilities without modifying the core every time.

MCP is one integration mechanism.

It should not be the entire plugin system.

A plugin could provide:

- Tools.
- Instructions.
- Skills.
- Context providers.
- Project scanners.
- Verifiers.
- Workflow extensions.
- Data sources.
- Optional dependencies.

The architecture should support these capabilities without requiring every plugin to implement all of them.

## 7.2 Step 7A — Define plugin boundaries

A plugin should have:

- Unique ID.
- Name.
- Version.
- Description.
- Manifest.
- Capabilities.
- Configuration schema.
- Optional dependencies.
- Permission requirements.
- Entry points.

Conceptual structure:

```text
plugins/
    example_plugin/
        plugin.json
        README.md
        config.toml
        skills/
        instructions/
        references/
        tools/
```

The actual layout should be finalized after reviewing the existing skill and MCP structures.

## 7.3 Step 7B — Create plugin manifest format

A conceptual manifest:

```json
{
  "id": "example_plugin",
  "name": "Example Plugin",
  "version": "1.0.0",
  "description": "Example Brain extension",
  "capabilities": [
    "tools",
    "skills"
  ],
  "entrypoints": {
    "tools": "tools.py"
  }
}
```

Requirements:

- Validate plugin manifests.
- Reject duplicate plugin IDs.
- Validate declared paths.
- Reject path traversal.
- Validate supported capabilities.
- Detect missing dependencies.
- Distinguish installed from enabled plugins.

## 7.4 Step 7C — Build plugin discovery

Brain should discover plugins from configured directories.

Discovery should not automatically execute arbitrary code.

Separate these operations:

1. Discover plugin.
2. Validate plugin.
3. Load metadata.
4. Check dependencies.
5. Check permissions.
6. Enable plugin.
7. Initialize plugin.

A discovered plugin is not automatically trusted.

## 7.5 Step 7D — Define plugin capability interfaces

Potential interfaces:

- Tool provider.
- Skill provider.
- Context provider.
- Verifier provider.
- Project scanner.
- Workflow extension.
- Event listener.

Implement these incrementally.

Do not build empty abstractions for every possible future capability.

Start with the capabilities Brain actually needs.

## 7.6 Step 7E — Integrate MCP as a provider

MCP should become one provider type.

Conceptually:

```text
Plugin System
    |
    +-- Native Python Plugin
    |
    +-- MCP Provider
    |
    +-- Skill Provider
    |
    +-- Context Provider
    |
    +-- Verifier Provider
```

The existing MCP manager and tool registry should be reused where possible.

Avoid duplicating connection and permission logic.

## 7.7 Step 7F — Add plugin permissions

Plugin permissions must be explicit.

Support:

- Enable/disable.
- Tool permissions.
- Capability permissions.
- Filesystem boundaries.
- Network requirements where applicable.
- Configuration validation.

Do not give plugins unrestricted access to the entire Brain directory by default.

Do not confuse a plugin being installed with it being authorized.

## 7.8 Step 7G — Build plugin lifecycle management

Support:

- Discover.
- Validate.
- Enable.
- Disable.
- Initialize.
- Shutdown.
- Report errors.
- Reload where safe.

Failures in one optional plugin should not crash unrelated workflows.

Required plugin failures should stop workflows that depend on them.

## 7.9 Step 7H — Add CLI support

Potential commands:

```powershell
py main.py plugin list
py main.py plugin show example_plugin
py main.py plugin enable example_plugin
py main.py plugin disable example_plugin
py main.py plugin validate example_plugin
```

The exact CLI conventions should match existing commands.

## 7.10 Step 7I — Tests

- [ ] Plugin discovery.
- [ ] Manifest validation.
- [ ] Duplicate detection.
- [ ] Missing dependency handling.
- [ ] Disabled plugins do not execute.
- [ ] Permission enforcement.
- [ ] Path traversal rejection.
- [ ] Plugin initialization failure.
- [ ] Plugin shutdown.
- [ ] MCP provider compatibility.
- [ ] Optional plugin failure isolation.
- [ ] CLI functionality.

## 7.11 Milestone 7 acceptance criteria

- [ ] Plugins can be discovered independently.
- [ ] Plugin metadata is validated.
- [ ] Capabilities are modular.
- [ ] MCP is integrated as a provider.
- [ ] Permissions are enforced.
- [ ] Optional failures are isolated.
- [ ] Plugin lifecycle is manageable.
- [ ] Tests pass.

---

# PART 7 — MILESTONE 8: CONTEXT AND RESOURCE MANAGEMENT

## 8.1 Objective

Make Brain efficient enough to operate with limited hardware and small local models.

Target hardware:

- NVIDIA RTX 4050 Laptop GPU.
- 6 GB dedicated VRAM.
- 16 GB system RAM.
- Local llama.cpp server.
- Qwen3.5-4B Q5_K_M.

The system should avoid unnecessary prompt growth, excessive tool descriptions, repeated instructions, and large context dumps.

## 8.2 Step 8A — Measure current token usage

Before optimizing, collect measurements.

Track:

- Prompt token count.
- Completion token count.
- Tokens per stage.
- Skill context size.
- Tool description size.
- Tool result size.
- Previous-stage output size.
- Project memory size.
- Total request size.
- Model latency.
- Time spent on tool execution.

Do not optimize based only on assumptions.

## 8.3 Step 8B — Introduce context budgeting

Create a context budget manager.

Conceptual responsibilities:

- Know the model's configured context limit.
- Reserve space for output.
- Reserve space for system instructions.
- Allocate space for task instructions.
- Allocate space for skills.
- Allocate space for project context.
- Allocate space for tool results.
- Reject or compress oversized context.

The budget must be configurable.

Avoid assuming that the configured context window is entirely available for prompt content.

## 8.4 Step 8C — Build context prioritization

Not all context is equally valuable.

Suggested priority:

1. System and safety instructions.
2. Current stage instructions.
3. Current task request.
4. Required tool descriptions.
5. Relevant project context.
6. Selected skill instructions.
7. Relevant previous-stage outputs.
8. Historical details.

Lower-priority context may be summarized, omitted, or retrieved on demand.

Never remove required permissions or safety constraints to make room.

## 8.5 Step 8D — Improve tool-result handling

Tool results can consume enormous amounts of context.

Implement:

- Result-size limits.
- Structured result extraction.
- Relevance filtering.
- Large-output artifact storage.
- Small summaries.
- Selective retrieval of stored output.

For example, if a tool returns an entire project file listing, Brain should be able to store it as an artifact and give Qwen a concise summary.

The full result should remain available when needed.

Never silently discard information without recording what was omitted.

## 8.6 Step 8E — Implement conversation pruning

The harness should avoid sending every previous interaction indefinitely.

Possible strategies:

- Remove redundant tool exchanges.
- Retain important decisions.
- Summarize completed tool operations.
- Keep relevant errors.
- Retain the current stage's instructions.
- Preserve structured artifacts outside the prompt.

Pruning must not remove information required for correctness.

It must also be deterministic and testable.

## 8.7 Step 8F — Improve skill loading

Continue the existing selective retrieval architecture.

Enhancements:

- Avoid loading duplicate skills.
- Track why each skill was selected.
- Track which instructions were actually used.
- Support additional retrieval rounds.
- Bound the total skill context.
- Support explicit skill priorities.
- Allow workflow-required skills.
- Keep reference loading selective.

The catalog should remain lightweight.

Do not load every skill body at task startup.

## 8.8 Step 8G — Add context diagnostics

Potential CLI commands:

```powershell
py main.py context inspect TASK_ID
py main.py context budget TASK_ID
py main.py context report TASK_ID
```

Reports should identify:

- Total context estimate.
- Context by source.
- Largest tool results.
- Largest skills.
- Largest stage outputs.
- Trimming operations.
- Budget violations.

Distinguish estimated token counts from actual tokenizer counts.

## 8.9 Step 8H — Tests

- [ ] Context budget is respected.
- [ ] Required instructions are retained.
- [ ] Oversized tool results are handled.
- [ ] Artifact references remain accessible.
- [ ] Duplicate skills are avoided.
- [ ] Pruning preserves important decisions.
- [ ] Context summaries are deterministic.
- [ ] Diagnostics accurately report estimates.
- [ ] No unnecessary context is sent to Qwen.

## 8.10 Milestone 8 acceptance criteria

- [ ] Context is measured.
- [ ] Context budgets are enforced.
- [ ] Tool outputs are managed.
- [ ] Conversation pruning works.
- [ ] Skills remain selectively loaded.
- [ ] Diagnostics are available.
- [ ] Quality is not sacrificed silently.
- [ ] Tests pass.

---

# PART 8 — MILESTONE 9: GENERALIZATION AND VALIDATION

## 9.1 Objective

Prove that Brain is a general-purpose execution architecture rather than a Godot-specific agent.

Godot is the first real integration and test domain.

It must not become the foundation of the core architecture.

## 9.2 Step 9A — Identify domain-specific assumptions

Review the entire codebase.

Search for hardcoded assumptions about:

- Godot.
- Project structure.
- Scene files.
- GDScript.
- Godot MCP tools.
- Godot error reporting.
- Godot-specific instructions.

Classify each occurrence:

- Core infrastructure.
- Workflow-specific behavior.
- Plugin-specific behavior.
- Test fixture.

Move domain-specific behavior out of core where appropriate.

Do not remove legitimate Godot integration code.

## 9.3 Step 9B — Create a second demonstration workflow

Choose a genuinely different domain.

Good candidates:

- Python project maintenance.
- Web application feature implementation.
- Data analysis.
- Document processing.

The second workflow should demonstrate:

- Independent workflow configuration.
- Different instructions.
- Different skills.
- Different tools.
- Different verifiers.
- Different recovery behavior.

Do not simply create a renamed Godot workflow.

## 9.4 Step 9C — Demonstrate domain independence

A second workflow should be able to run without importing Godot-specific modules or depending on Godot MCP.

The core engine should not need modification to support it.

## 9.5 Step 9D — Run integration scenarios

Demonstrate:

1. Simple successful task.
2. Multi-stage task.
3. Tool failure.
4. Verification failure.
5. Successful repair.
6. Interrupted task.
7. Task resumed after restart.
8. Missing optional plugin.
9. Missing required capability.
10. Context budget exceeded.

## 9.6 Step 9E — Documentation

Create or update:

```text
docs/
    architecture.md
    workflows.md
    skills.md
    tools-and-mcp.md
    verification.md
    recovery.md
    project-memory.md
    plugins.md
    context-management.md
    development-guide.md
```

Documentation must reflect the actual implementation.

Do not document proposed features as if they already exist.

## 9.7 Milestone 9 acceptance criteria

- [ ] Core is domain-independent.
- [ ] A second domain workflow works.
- [ ] Different integrations can be selected through configuration.
- [ ] Verification is reusable.
- [ ] Recovery is reusable.
- [ ] Skills are reusable.
- [ ] Plugins are reusable.
- [ ] Documentation reflects reality.
- [ ] End-to-end tests pass.

---

# PART 9 — DEVELOPMENT PROTOCOL FOR AI CODING MODELS

This section is mandatory for any AI model working on Brain, including smaller local OpenCode models.

## 10.1 Before making changes

The model must:

1. Read this development guide.
2. Inspect the current repository.
3. Identify the relevant existing files.
4. Read their complete contents before modifying them.
5. Inspect related interfaces and tests.
6. Identify dependencies.
7. Explain the intended change.
8. Identify compatibility risks.

Never assume that an earlier conversation's code is identical to the current repository.

Never invent class names, method signatures, configuration fields, or database tables.

## 10.2 Implementation rules

- Work on one numbered implementation step at a time.
- Do not implement an entire milestone in one operation.
- Do not rewrite unrelated files.
- Do not replace a working architecture with a new framework.
- Reuse existing components where appropriate.
- Preserve existing interfaces unless a change is necessary.
- Keep core components domain-independent.
- Keep dependencies minimal.
- Avoid speculative abstractions.
- Use type hints.
- Handle errors explicitly.
- Validate untrusted input.
- Preserve useful diagnostic information.
- Do not silently swallow exceptions.
- Do not use broad exception handling to disguise failures.
- Do not hardcode local machine paths.
- Do not enable unrestricted permissions to solve tool-access problems.
- Do not change the user's working configuration without explaining why.

## 10.3 Before editing a file

The model must establish:

- What the file currently does.
- Which components depend on it.
- Which public interfaces it exposes.
- Which tests cover it.
- Whether the proposed change affects existing behavior.

If a file is too large, inspect the relevant sections and dependencies rather than blindly replacing it.

## 10.4 Testing rules

After each implementation step:

1. Run the smallest relevant test module.
2. Run tests for related components.
3. Run the complete test suite when appropriate.
4. Inspect failures.
5. Fix regressions before continuing.
6. Report commands and actual results.

Never claim that tests passed if they were not executed.

Never remove or weaken a test simply to make the suite pass.

If a test fails for an unrelated pre-existing reason, document that clearly.

Use temporary directories and mocks for tests involving files, subprocesses, databases, and external tools.

Avoid requiring a live Godot editor or llama.cpp server for ordinary unit tests.

## 10.5 Database rules

- Inspect the current schema before changing it.
- Preserve existing user data.
- Use migrations or safe schema upgrades.
- Test existing databases, not just fresh databases.
- Avoid destructive migrations.
- Make migration behavior repeatable where possible.

## 10.6 MCP and tool rules

- All MCP tool calls must pass through the existing tool registry.
- Respect global permissions and workflow-specific restrictions.
- Validate tool arguments.
- Preserve tool errors.
- Apply timeouts.
- Do not bypass the harness.
- Do not create a second MCP execution path without a documented architectural reason.
- Do not assume a tool's result proves that its intended side effect occurred.

## 10.7 Completion report

Every implementation step must end with a report using this structure:

### Implementation report

**Step:**  
Name and number of the completed step.

**Files inspected:**  
List the important files inspected.

**Files created:**  
List new files.

**Files modified:**  
List modified files.

**Implementation summary:**  
Explain what changed.

**Tests executed:**  
List actual commands.

**Test results:**  
State which passed and failed.

**Compatibility:**  
Explain whether existing interfaces and workflows remain compatible.

**Known limitations:**  
List anything unfinished.

**Next recommended step:**  
Identify the next single step from this checklist.

Do not start the next step automatically.

Wait for review and approval.

---

# PART 10 — WORKING WITH SMALL LOCAL MODELS

Smaller local models may struggle with large code changes, long instructions, and multiple interacting files.

Use the following protocol.

## 11.1 Give the model a narrow assignment

Bad assignment:

"Implement the entire verification engine."

Good assignment:

"Inspect the current execution engine, workflow loader, and tests. Produce an integration report for the verification engine. Do not modify files."

Then:

"Implement only the verification result data models and their unit tests."

Then:

"Implement the verifier interface and registry."

Then:

"Integrate the registry into workflow loading."

This keeps each task small enough to reason about and test.

## 11.2 Do not let the model invent missing interfaces

If the model needs an interface it cannot find:

- Ask it to inspect the source.
- Have it report the missing interface.
- Decide on the interface before implementation.

It must not guess what a class or method does.

## 11.3 Prefer small patches

When working with a small model:

- Limit the number of files changed at once.
- Avoid large full-file rewrites.
- Prefer focused patches.
- Ask for a summary before applying broad refactors.
- Run tests after each logical change.

If the model cannot safely implement a step, it should stop and report the blocker.

## 11.4 Maintain a development log

Maintain a file such as:

```text
docs/development_progress.md
```

Record:

- Completed milestones.
- Completed steps.
- Current step.
- Files introduced.
- Database migrations.
- Test results.
- Known issues.
- Architectural decisions.

Update it only after a step has been verified.

This allows a fresh model or conversation to continue without relying on conversational memory.

---

# PART 11 — GLOBAL ACCEPTANCE STANDARDS

Brain should not be considered production-ready simply because it can complete a successful demonstration.

The following properties must eventually hold.

## Reliability

- [ ] Failures are explicit.
- [ ] Tasks survive process restarts.
- [ ] Recovery is controlled.
- [ ] Retries are bounded.
- [ ] Verification is independent.

## Extensibility

- [ ] Workflows are configurable.
- [ ] Skills are independently discoverable.
- [ ] Tools are registered through a common interface.
- [ ] Plugins can add capabilities.
- [ ] New domains do not require core rewrites.

## Security

- [ ] Tool permissions are enforced.
- [ ] Paths are validated.
- [ ] External commands are restricted.
- [ ] Plugins are not trusted merely because they are installed.
- [ ] Model output is treated as untrusted input.
- [ ] Sensitive configuration is not exposed in logs.

## Efficiency

- [ ] Context usage is measurable.
- [ ] Skill loading is selective.
- [ ] Tool results are bounded.
- [ ] Large outputs are stored as artifacts.
- [ ] Repeated context is minimized.

## Maintainability

- [ ] Components have clear responsibilities.
- [ ] Interfaces are documented.
- [ ] Tests cover important behavior.
- [ ] Database changes are safe.
- [ ] Development progress is recorded.
- [ ] Architecture documentation reflects implementation.

---

# PART 12 — THE ACTUAL IMPLEMENTATION ORDER

Follow this order. Do not skip ahead simply because a later feature seems interesting.

| Order | Milestone | Main deliverable |
|---|---|---|
| 1 | Milestone 4 | Independent verification engine |
| 2 | Milestone 5 | Controlled failure recovery |
| 3 | Milestone 6 | Persistent project memory |
| 4 | Milestone 7 | Extensible plugin system |
| 5 | Milestone 8 | Context and resource management |
| 6 | Milestone 9 | Domain-independent validation |

## Immediate next assignment

Start with:

**Milestone 4 — Step 4A: Inspect the existing architecture.**

Do not implement the verification engine yet.

Inspect the current repository and report:

1. How stage execution currently works.
2. Where a stage becomes COMPLETED.
3. How stage outputs are persisted.
4. How workflow JSON is parsed and validated.
5. How tasks and stage runs are stored in SQLite.
6. How existing workflows remain compatible.
7. Where verification should integrate.
8. Which files would need to change.
9. Which new files are justified.
10. Which existing tests must remain passing.

The output should be an implementation plan with proposed interfaces and compatibility considerations.

Wait for review before changing code.

---

# FINAL ARCHITECTURAL PRINCIPLE

Brain should not become a larger collection of prompts and tools.

It should become a deterministic runtime that knows how to:

- Select the right knowledge.
- Give the model the right instructions.
- Expose the right capabilities.
- Control what the model is allowed to do.
- Observe what actually happened.
- Verify the result.
- Recover from failure.
- Preserve useful knowledge.
- Extend itself without rewriting its core.

The model is replaceable.

The workflows, state machine, permissions, verification, recovery, persistence, and plugin architecture are the system.

**Build the system so that improving or replacing the model improves Brain without requiring Brain to be rebuilt.**