# CCAR-F roadmap

Exam: 60 questions, 120 min, 4 scenarios drawn from 6, pass = 720/1000.
Source: *Claude Certified Architect – Foundations Exam Guide v1.2* (task statements quoted as `1.1`, `2.3`, ...).

| Domain | Weight |
|---|---|
| D1 Agentic Architecture & Orchestration | 27% |
| D2 Tool Design & MCP Integration | 18% |
| D3 Claude Code Configuration & Workflows | 20% |
| D4 Prompt Engineering & Structured Output | 20% |
| D5 Context Management & Reliability | 15% |

## How each step works

1. **Concept**: read the task statements listed for the step in the guide.
2. **Build**: Claude writes the scaffold with `TODO`s; you fill them.
3. **Check**: run it and make it fail on purpose (each step says how).
4. **Exam lens**: 5 scenario questions on the step, answered before reading the explanations.
5. Tick the box, commit, move on.

## Steps

Three toolkits: the **`anthropic` SDK** (Messages API, you write the loop), the **Claude Agent SDK**
(the Claude Code harness as a library: loop, built-in tools, hooks, subagents) and **Claude Code** itself.
The exam scenarios 1, 3 and 4 are written for the Agent SDK, so it starts right after the hand-made loop and gates.
Scenarios 1 (steps 7 → 8) and 3 (steps 13a → 13b) are built on both sides, to see what the Agent SDK does for you.

### Phase A: Claude API foundations (`anthropic` SDK)
- [x] 1–4 `src/step1..4*` messages, multi-turn, streaming, structured outputs
- [x] Eval `evals/contact_extraction/` (code grader + model judge)
- [x] **5 Agentic loop** `src/step5_tools.py` · S1 (support agent: `get_customer`, `lookup_order`, `process_refund`, `escalate_to_human`) · `1.1`
  - loop on `stop_reason == "tool_use"`, stop on `"end_turn"`
  - all `tool_result` blocks of one turn go back in ONE user message, `is_error` on failure
  - exam traps: stopping on "has text", parsing "I'm done", an iteration cap as the *main* stop

### Phase B: Scenario 1, Customer Support Resolution Agent
- [x] **6 Tool design + structured errors** (`anthropic` SDK) `src/step6_tool_design.py`, notes in `notes/step6_errors.md` · `2.1` `2.2` · differentiated descriptions (input formats, examples, when to use vs similar tools); `errorCategory` / `isRetryable`; empty result ≠ failure
- [x] **7 Enforcement in code** (`anthropic` SDK) `src/step7_enforcement.py` · `1.4` `1.5` · gates in `run_tool`
  - [x] no order access / refund before a verified customer, refund only on the customer's own orders (`check_policy`)
  - [x] refund > $500 blocked → redirected to `escalate_to_human` (limit on the total per order: no split refunds)
  - [x] normalize heterogeneous tool data (Unix timestamps, ISO 8601, numeric status codes, cents) after the tool runs
  - [x] `create_support_ticket` vs `escalate_to_human`: descriptions that tell two similar tools apart (`2.1`)
- [x] **8 Port the support agent to the Agent SDK** `src/step8_agent_sdk.py` · `1.5` `2.4` · tools as an in-process MCP server (`@tool`, `create_sdk_mcp_server`, names `mcp__support__*`), `check_policy` becomes a `PreToolUse` hook (`deny` + reason), normalization and verification tracking in `PostToolUse`; compare with step 7
- [ ] **9 Escalation + context** (Agent SDK) · `5.1` `5.2` `1.4` · explicit escalation criteria + few-shot, honor "I want a human" at once, multiple matches → ask for an identifier, structured handoff (customer id, root cause, amount, recommended action), "case facts" block, trim verbose tool outputs

### Phase C: Scenario 6, Structured Data Extraction (`anthropic` SDK)
- [ ] **10 Extraction with tool_use** · `4.3` · nullable fields, enum + `"other"` + detail, `tool_choice` auto / any / forced (on Haiku 5.5)
- [ ] **11 Validation-retry loop** · `4.4` `4.2` · Pydantic semantic checks (`calculated_total` vs `stated_total`), retry with the error, when retry cannot help, few-shot for varied formats
- [ ] **12 Batches + human review** · `4.5` `5.5` · Message Batches, `custom_id`, resubmit failures only, SLA math, field confidence, accuracy by document type, stratified sampling

### Phase D: Scenario 3, Multi-Agent Research System (both sides: `anthropic` SDK, then Agent SDK)
- [ ] **13a Coordinator + subagents by hand** (`anthropic` SDK) · `1.2` `1.3` `1.6` `2.3` · the coordinator gets a `delegate` tool; each call runs a subagent = a fresh `messages.create()` loop with its own system prompt, its own tools and ONLY the context written in its prompt; several `delegate` calls in one response run in parallel (threads), results come back as `tool_result`s
- [ ] **13b Same system with the Agent SDK** · `1.2` `1.3` `2.3` · `AgentDefinition` per subagent (description, prompt, tools), `Task` in the coordinator's `allowed_tools`, parallel `Task` calls in one response; compare with 13a: what the SDK does for you, what stays your job (decomposition, context passing, tool scoping)
- [ ] **14 Errors + provenance** (Agent SDK version) · `5.3` `5.6` · structured subagent errors (failure type, query, partial results), access failure ≠ empty result, claim→source mapping, conflicts kept and annotated, coverage gaps

### Phase E: Scenario 4, Developer Productivity (Agent SDK + MCP)
- [ ] **15 Codebase explorer** · `2.4` `2.5` `2.2` `1.7` `5.4` · your own standalone MCP server (tools + resources, `isError`), `.mcp.json` with `${ENV}` vs `~/.claude.json`, Read/Grep/Glob/Edit choice, `resume` / `fork_session`, scratchpad files, Explore-style subagents

### Phase F: Scenario 2, Code Generation with Claude Code (on this repo)
- [ ] **16 Configure Claude Code** · `3.1` `3.2` `3.3` `3.4` `3.5` · CLAUDE.md hierarchy + `@import`, `.claude/rules/` with `paths:`, `/memory`, `.claude/commands/`, skill with `context: fork` / `allowed-tools` / `argument-hint`, permissions and hooks in settings, plan mode vs direct

### Phase G: Scenario 5, Claude Code for CI
- [ ] **17 PR review in CI** · `3.6` `4.1` `4.2` `4.6` · `claude -p`, `--output-format json --json-schema`, `--max-turns`, `--max-budget-usd`, `--append-system-prompt`, `REVIEW.md`, explicit criteria, per-file + integration passes, independent reviewer

### Phase H: Exam practice
- [ ] **18 Mock exams** · the questions collected at each step, score per domain

## API notes for this repo (Dec 2026)

- `claude-opus-5-5` and `claude-sonnet-5-5` reject `tool_choice` `"any"` and `{"type": "tool"}` with a 400. The exam still tests those options: try them on `claude-haiku-5-5`, and on Opus use `"auto"` + `strict: true` + a prompt that names the tool.
- No prefill and no `temperature` on Opus 5.5; thinking is always on (control it with `output_config.effort`).
