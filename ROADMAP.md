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

### Phase A: Claude API foundations
- [x] 1–4 `src/step1..4*` messages, multi-turn, streaming, structured outputs
- [x] Eval `evals/contact_extraction/` (code grader + model judge)
- [ ] **5 Agentic loop** `src/step5_tools.py` · S1 (support agent: `get_customer`, `lookup_order`, `process_refund`, `escalate_to_human`) · `1.1`
  - loop on `stop_reason == "tool_use"`, stop on `"end_turn"`
  - all `tool_result` blocks of one turn go back in ONE user message
  - exam traps: stopping on "has text", parsing "I'm done", an iteration cap as the *main* stop

### Phase B: Scenario 1, Customer Support Resolution Agent
- [ ] **6 Tool design + structured errors** · `2.1` `2.2` · tools `get_customer`, `lookup_order`, `process_refund`, `escalate_to_human`; `errorCategory` / `isRetryable`; empty result ≠ failure
- [ ] **7 Enforcement in code** · `1.4` `1.5` · prerequisite gate (no refund before verified customer), refund > $500 blocked → escalation, PostToolUse-style normalization of dates/status codes
- [ ] **8 Escalation + context** · `5.1` `5.2` · structured handoff summary, "case facts" block, trimming tool outputs, multiple matches → ask for an identifier

### Phase C: Scenario 6, Structured Data Extraction
- [ ] **9 Extraction with tool_use** · `4.3` · nullable fields, enum + `"other"` + detail, `tool_choice` auto / any / forced
- [ ] **10 Validation-retry loop** · `4.4` `4.2` · Pydantic semantic checks (`calculated_total` vs `stated_total`), retry with the error, few-shot for varied formats
- [ ] **11 Batches + human review** · `4.5` `5.5` · Message Batches, `custom_id`, resubmit failures only, field confidence, accuracy by document type

### Phase D: Scenario 3, Multi-Agent Research System
- [ ] **12 Coordinator + subagents** · `1.2` `1.3` `1.6` `2.3` · explicit context passing, parallel calls, scoped tools per agent
- [ ] **13 Errors + provenance** · `5.3` `5.6` · structured subagent errors, partial results, claim→source mapping, conflicts kept and annotated

### Phase E: Scenario 4, Developer Productivity
- [ ] **14 Your own MCP server** · `2.4` `2.2` · tools + resources, `isError`, `.mcp.json` with `${ENV}` vs `~/.claude.json`
- [ ] **15 Agent SDK** · `1.3` `1.5` `1.7` `2.5` · `AgentDefinition`, `allowed_tools` with `Task`, hooks, `resume` / `fork_session`, Read/Grep/Glob/Edit choice

### Phase F: Scenario 2, Code Generation with Claude Code (on this repo)
- [ ] **16 Configure Claude Code** · `3.1` `3.2` `3.3` `3.4` `3.5` · CLAUDE.md hierarchy + `@import`, `.claude/rules/` with `paths:`, `/memory`, `.claude/commands/`, skill with `context: fork` / `allowed-tools` / `argument-hint`, plan mode vs direct

### Phase G: Scenario 5, Claude Code for CI
- [ ] **17 PR review in CI** · `3.6` `4.1` `4.2` `4.6` · `claude -p`, `--output-format json --json-schema`, `--max-turns`, `--max-budget-usd`, `REVIEW.md`, explicit criteria, per-file + integration passes, independent reviewer

### Phase H: Exam practice
- [ ] **18 Mock exams** · quiz runner over the questions collected at each step, score per domain

## API notes for this repo (Dec 2026)

- `claude-opus-5-5` and `claude-sonnet-5-5` reject `tool_choice` `"any"` and `{"type": "tool"}` with a 400. The exam still tests those options: try them on `claude-haiku-5-5`, and on Opus use `"auto"` + `strict: true` + a prompt that names the tool.
- No prefill and no `temperature` on Opus 5.5; thinking is always on (control it with `output_config.effort`).
