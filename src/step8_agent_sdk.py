"""Step 8: the support agent of step 7, ported to the Claude Agent SDK.

Task statements:
  1.5 hooks: PreToolUse intercepts a call BEFORE it runs (deny + reason),
      PostToolUse rewrites the result BEFORE Claude reads it
  2.4 tools exposed through an MCP server (here an in-process SDK MCP server)

Same business logic as step 7 (imported, not copied): backend, check_policy, normalize_result,
descriptions, system prompt. Only the PLUMBING changes:

  step 7 (anthropic SDK, your code)          step 8 (Agent SDK)
  ---------------------------------          ------------------
  TOOLS list of JSON dicts                -> @tool functions + create_sdk_mcp_server
  while stop_reason == "tool_use" loop    -> the SDK runs the loop
  FUNCTIONS[name](**tool_input)           -> the SDK calls your @tool function
  check_policy() inside run_tool()        -> PreToolUse hook
  normalize_result() inside run_tool()    -> PostToolUse hook
  tool_result + is_error assembly         -> the SDK builds them

Usage (from the repo root, Anthropic backend; set MODEL=claude-haiku-5-5 in .env.anthropic to save money):
  python3 src/step8_agent_sdk.py --check   # offline: calls your tools and hooks directly, no API call
  python3 src/step8_agent_sdk.py           # chat with the agent
"""
import asyncio
import json
import sys

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    HookMatcher,
    ResultMessage,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
    create_sdk_mcp_server,
    tool,
)

import step7_enforcement as s7  # the business logic of step 7
from backend import make_client

SERVER = "support"
PREFIX = f"mcp__{SERVER}__"  # Claude sees the tools as mcp__support__get_customer, mcp__support__lookup_order, ...

DESCRIPTIONS = {t["name"]: t["description"] for t in s7.TOOLS}  # your step 6/7 descriptions, unchanged
SCHEMAS = {t["name"]: t["input_schema"] for t in s7.TOOLS}


def as_mcp_result(result):
    """Python dict from the backend -> MCP tool result. Step 6 isError -> MCP is_error."""
    return {
        "content": [{"type": "text", "text": json.dumps(result)}],
        "is_error": bool(result.get("isError")),
    }


# ---------- 1. Tools: an in-process MCP server (task statement 2.4) ----------
# Each @tool function receives ONE dict (the arguments Claude chose) and must be async.
# It calls the step 7 backend and returns the RAW result: normalizing is the PostToolUse hook's job.

@tool("get_customer", DESCRIPTIONS["get_customer"], SCHEMAS["get_customer"])
async def get_customer(args):
    return as_mcp_result(s7.get_customer(**args))

# TODO 1: write the 5 other tools the same way:
#   lookup_order, get_order_history, process_refund, escalate_to_human, create_support_ticket
#   (same name, DESCRIPTIONS[...] and SCHEMAS[...], body calls s7.<function>(**args))
@tool("lookup_order", DESCRIPTIONS["lookup_order"], SCHEMAS["lookup_order"])
async def lookup_order(args):
    return as_mcp_result(s7.lookup_order(**args))

@tool("get_order_history", DESCRIPTIONS["get_order_history"], SCHEMAS["get_order_history"])
async def get_order_history(args):
    return as_mcp_result(s7.get_order_history(**args))

@tool("process_refund", DESCRIPTIONS["process_refund"], SCHEMAS["process_refund"])
async def process_refund(args):
    return as_mcp_result(s7.process_refund(**args))

@tool("escalate_to_human", DESCRIPTIONS["escalate_to_human"], SCHEMAS["escalate_to_human"])
async def escalate_to_human(args):
    return as_mcp_result(s7.escalate_to_human(**args))

@tool("create_support_ticket", DESCRIPTIONS["create_support_ticket"], SCHEMAS["create_support_ticket"])
async def create_support_ticket(args):
    return as_mcp_result(s7.create_support_ticket(**args))


TOOL_LIST = [get_customer, lookup_order, get_order_history, process_refund, escalate_to_human, create_support_ticket]  # TODO 1: add your 5 tools
support_server = create_sdk_mcp_server(SERVER, tools=TOOL_LIST)


# ---------- 2. PreToolUse hook = check_policy (task statements 1.4 / 1.5) ----------
# input_data (verified on this SDK version):
#   {"hook_event_name": "PreToolUse", "tool_name": "mcp__support__process_refund",
#    "tool_input": {"order_id": "1045", "amount": 1290, "reason": "..."}, "tool_use_id": "...", ...}
# Return {} to let the call run, or a deny to block it:
#   {"hookSpecificOutput": {"hookEventName": "PreToolUse",
#                           "permissionDecision": "deny", "permissionDecisionReason": "<text Claude reads>"}}
# Claude receives the reason as a tool_result with is_error=True: the tool never runs.

async def pre_tool_use(input_data, tool_use_id, context):
    # TODO 2: - name = the tool name WITHOUT the "mcp__support__" prefix (hint: str.removeprefix)
    #         - error = s7.check_policy(name, input_data["tool_input"])
    #         - None -> return {}
    #         - else -> return a deny whose reason is json.dumps(error)
    #           (the whole structured error: Claude keeps errorCategory, message, ...)
    tool_name = input_data["tool_name"].split("mcp__support__")[-1]
    error = s7.check_policy(tool_name, input_data["tool_input"])
    if error is None:
        return {}
    
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": json.dumps(error),
        }
    }
        

# ---------- 3. PostToolUse hook = verification tracking + normalize_result (task statement 1.5) ----------
# input_data (verified on this SDK version):
#   {"hook_event_name": "PostToolUse", "tool_name": "mcp__support__lookup_order", "tool_input": {...},
#    "tool_response": [{"type": "text", "text": "<the JSON string your tool returned>"}], ...}
# PostToolUse only fires when the tool SUCCEEDED (is_error False): errors never reach this hook.
# Return {} to keep the output, or replace what Claude will read:
#   {"hookSpecificOutput": {"hookEventName": "PostToolUse", "updatedMCPToolOutput": as_mcp_result(new_result)}}

async def post_tool_use(input_data, tool_use_id, context):
    # TODO 3: - name without the prefix
    #         - result = json.loads(...) of the text in input_data["tool_response"]
    #         - if name == "get_customer": s7.verified_customer_id = result["id"]
    #             (on the s7 MODULE: that is the variable s7.check_policy reads)
    #         - return the updatedMCPToolOutput with s7.normalize_result(name, result)
    result = json.loads(input_data["tool_response"][0]["text"])
    tool_name = input_data["tool_name"].split("mcp__support__")[-1]
    
    if tool_name == "get_customer":
        s7.verified_customer_id = result["id"]
    
    return {
        "hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "updatedMCPToolOutput": as_mcp_result(s7.normalize_result(tool_name, result)),
        }
    }

# ---------- 4. Options: what the agent can do ----------
def make_options(model):
    # TODO 4: return ClaudeAgentOptions(...) with:
    #   model=model, system_prompt=s7.SYSTEM
    #   mcp_servers={SERVER: support_server}
    #   allowed_tools=[PREFIX + t.name for t in TOOL_LIST]   (auto-approved, no permission prompt)
    #   tools=[]                 -> NO built-in tool (Bash, Read, Write...): a support agent needs no shell
    #   setting_sources=[]       -> do not load YOUR ~/.claude settings, hooks and CLAUDE.md into this agent
    #   hooks={"PreToolUse": [HookMatcher(hooks=[pre_tool_use])],
    #          "PostToolUse": [HookMatcher(hooks=[post_tool_use])]}
    #   max_turns=20             -> a safety net only, NOT the way the loop stops (step 5)
    return ClaudeAgentOptions(
        model=model,
        system_prompt=s7.SYSTEM,
        mcp_servers={SERVER: support_server},
        allowed_tools=[PREFIX + t.name for t in TOOL_LIST],
        tools=[],                              
        setting_sources=[],
        hooks={"PreToolUse": [HookMatcher(hooks=[pre_tool_use])],
                "PostToolUse": [HookMatcher(hooks=[post_tool_use])]},
        max_turns=20
    )


# ---------- 5. Chat: no while loop to write anymore ----------
def result_text(content):
    """A tool result as the SDK shows it (str, list of blocks, or a replaced MCP output) -> plain text."""
    if isinstance(content, dict):
        content = content.get("content", content)
    if isinstance(content, list):
        return " ".join(b.get("text", "") for b in content if isinstance(b, dict))
    return str(content)


async def chat(model):
    async with ClaudeSDKClient(make_options(model)) as client:
        while True:
            user_input = input("\nYou: ")
            if user_input.strip().lower() in ("exit", "quit"):
                break
            await client.query(user_input)
            async for message in client.receive_response():   # every message until the end of this turn
                if isinstance(message, AssistantMessage):
                    for block in message.content:
                        if isinstance(block, ToolUseBlock):
                            print(f"  [tool] {block.name.removeprefix(PREFIX)}({block.input})")
                        elif isinstance(block, TextBlock):
                            print(f"\nClaude: {block.text}")
                elif isinstance(message, UserMessage) and isinstance(message.content, list):
                    for block in message.content:
                        if isinstance(block, ToolResultBlock):
                            tag = "error" if block.is_error else "result"
                            print(f"  [{tag}] {result_text(block.content)[:300]}")
                elif isinstance(message, ResultMessage):
                    print(f"[turns={message.num_turns} | cost=${message.total_cost_usd or 0:.4f} | "
                          f"refunds={s7.REFUNDS} | escalations={s7.ESCALATIONS} | tickets={s7.TICKETS}]")


# ---------- 6. Offline check (no API call). Answer key: try the TODOs first. ----------
def hook_input(event, name, tool_input, tool_response=None):
    data = {"hook_event_name": event, "tool_name": PREFIX + name, "tool_input": tool_input,
            "tool_use_id": "toolu_test", "session_id": "test", "transcript_path": "", "cwd": "."}
    if tool_response is not None:
        data["tool_response"] = tool_response
    return data


def raw_response(result):
    return as_mcp_result(result)["content"]  # what the SDK puts in tool_response for a successful tool


def reset(verified=None):
    s7.verified_customer_id = verified
    s7.REFUNDS.clear()


def run(coro):
    return asyncio.run(coro)


def tool_text(name, args):
    tool_def = next(t for t in TOOL_LIST if t.name == name)
    return json.loads(run(tool_def.handler(args))["content"][0]["text"])


def denied_with(result, text):
    out = (result or {}).get("hookSpecificOutput", {})
    return out.get("permissionDecision") == "deny" and text in out.get("permissionDecisionReason", "")


def updated_output(result):
    return json.loads(result["hookSpecificOutput"]["updatedMCPToolOutput"]["content"][0]["text"])


EXPECTED_TOOLS = {"get_customer", "lookup_order", "get_order_history", "process_refund",
                  "escalate_to_human", "create_support_ticket"}

CASES = [
    # (label, setup + call, test, what we want)
    ("6 tools on the MCP server", lambda: {t.name for t in TOOL_LIST},
     lambda r: r == EXPECTED_TOOLS, sorted(EXPECTED_TOOLS)),
    ("lookup_order tool returns RAW data", lambda: (reset("C001"), tool_text("lookup_order", {"order_id": "1045"}))[1],
     lambda r: r.get("amount_cents") == 129000, "the raw legacy order (amount_cents): the hook normalizes, not the tool"),
    ("pre: not verified -> deny", lambda: (reset(None), run(pre_tool_use(
        hook_input("PreToolUse", "lookup_order", {"order_id": "1042"}), "t", {})))[1],
     lambda r: denied_with(r, "not verified"), "a deny whose reason contains 'not verified'"),
    ("pre: refund $349 -> allowed", lambda: (reset("C001"), run(pre_tool_use(
        hook_input("PreToolUse", "process_refund", {"order_id": "1042", "amount": 349, "reason": "damaged"}), "t", {})))[1],
     lambda r: r == {}, "{} (no decision: the call runs)"),
    ("pre: refund $1290 -> deny + escalate", lambda: (reset("C001"), run(pre_tool_use(
        hook_input("PreToolUse", "process_refund", {"order_id": "1045", "amount": 1290, "reason": "broken"}), "t", {})))[1],
     lambda r: denied_with(r, "escalate_to_human"), "a deny whose reason names escalate_to_human"),
    ("post: get_customer sets the verified id", lambda: (reset(None), run(post_tool_use(
        hook_input("PostToolUse", "get_customer", {"email": "eva.rossi@nordwind.de"},
                   raw_response(s7.CUSTOMERS["C001"])), "t", {})), s7.verified_customer_id)[2],
     lambda r: r == "C001", "s7.verified_customer_id == 'C001'"),
    ("post: lookup_order normalized", lambda: (reset("C001"), updated_output(run(post_tool_use(
        hook_input("PostToolUse", "lookup_order", {"order_id": "1045"}, raw_response(s7.LEGACY_ORDERS["1045"])),
        "t", {}))))[1],
     lambda r: r == s7.NORMALIZED_1045, s7.NORMALIZED_1045),
    ("options: no built-in tools, isolated", lambda: make_options("claude-haiku-5-5"),
     lambda o: o.tools == [] and o.setting_sources == [] and SERVER in o.mcp_servers,
     "tools=[], setting_sources=[], mcp_servers has 'support'"),
    ("options: 6 tools auto-allowed", lambda: set(make_options("claude-haiku-5-5").allowed_tools),
     lambda r: r == {PREFIX + n for n in EXPECTED_TOOLS}, "the 6 mcp__support__* names"),
    ("options: both hooks wired", lambda: make_options("claude-haiku-5-5").hooks,
     lambda h: pre_tool_use in h["PreToolUse"][0].hooks and post_tool_use in h["PostToolUse"][0].hooks,
     "PreToolUse -> pre_tool_use, PostToolUse -> post_tool_use"),
]


def self_check():
    ok = 0
    for label, call, test, want in CASES:
        try:
            result = call()
            good = bool(test(result))
        except Exception as e:
            result, good = f"raised {type(e).__name__}: {e}", False
        ok += good
        print(f"{'✔' if good else '✘'} {label}" + ("" if good else f"\n    got:  {result}\n    want: {want}"))
    reset(None)
    print(f"\n{ok}/{len(CASES)} correct")


if __name__ == "__main__":
    if "--check" in sys.argv:
        self_check()
        sys.exit()
    _, model = make_client()  # loads .env.anthropic (API key + MODEL) for the Agent SDK
    asyncio.run(chat(model))
