"""Step 7: enforcement in code, on Exam Scenario 1 (Customer Support Resolution Agent).

Task statements:
  1.4 programmatic prerequisites / gates vs prompt guidance (a prompt has a non-zero failure rate)
  1.5 intercept tool calls BEFORE they run (block refunds above $500, redirect to a human)
      and tool results AFTER they run (normalize heterogeneous data before Claude reads it)

In step 8 these two functions become Agent SDK hooks:
  check_policy()     -> PreToolUse hook  (deny + reason)
  normalize_result() -> PostToolUse hook (rewrite the tool output)

Usage (from the repo root):
  python3 src/step7_enforcement.py --check   # offline: checks your gates and normalization
  python3 src/step7_enforcement.py           # chat with the agent
"""
import json
import sys
from datetime import date, datetime, timezone

from backend import make_client

TODAY = date(2026, 12, 15)
RETURN_WINDOW_DAYS = 30
REFUND_LIMIT = 500.00  # refunds ABOVE this amount need a human

# ---------- 1. Fake backend: TWO order systems with DIFFERENT formats ----------
CUSTOMERS = {
    "C001": {"id": "C001", "name": "Eva Rossi", "email": "eva.rossi@nordwind.de", "tier": "gold"},
    "C002": {"id": "C002", "name": "Sarah Jenkins", "email": "s.jenkins@apexlogistics.com", "tier": "standard"},
}

# Web shop API: string ids, amounts in dollars, ISO 8601 dates, text statuses
SHOP_ORDERS = {
    "1042": {"order_id": "1042", "customer_id": "C001", "item": "Espresso machine", "amount": 349.00,
             "status": "delivered", "delivered_at": "2026-12-02T14:30:00Z", "note": "customer reported damage"},
    "1043": {"order_id": "1043", "customer_id": "C001", "item": "Milk frother", "amount": 59.90,
             "status": "shipped", "delivered_at": None, "note": ""},
    "2001": {"order_id": "2001", "customer_id": "C002", "item": "Standing desk", "amount": 820.00,
             "status": "delivered", "delivered_at": "2026-11-20T09:00:00Z", "note": ""},
}

# Old warehouse system: int ids, other key names, amounts in CENTS, Unix timestamps, numeric status codes
LEGACY_ORDERS = {
    "1045": {"id": 1045, "cust": "C001", "product": "Range cooker", "amount_cents": 129000,
             "status_code": 3, "delivered_ts": 1796724000},  # 2026-12-08 10:00 UTC
    "1046": {"id": 1046, "cust": "C001", "product": "Toaster", "amount_cents": 4500,
             "status_code": 2, "delivered_ts": None},
}
STATUS_CODES = {1: "processing", 2: "shipped", 3: "delivered"}

REFUNDS = []
ESCALATIONS = []


def tool_error(category, message, retryable, customer_message=None):
    error = {"isError": True, "errorCategory": category, "isRetryable": retryable, "message": message}
    if customer_message:
        error["customerMessage"] = customer_message
    return error


# ---------- 2. Normalization: one common format for Claude (task statement 1.5) ----------
# Target format for EVERY order, whatever system it comes from:
#   {"order_id": "1045", "customer_id": "C001", "item": "Range cooker", "amount": 1290.0,
#    "status": "delivered", "delivered_on": "2026-12-08", "note": ""}
#   - order_id: str, amount: float in dollars, status: text, delivered_on: "YYYY-MM-DD" or None

def normalize_order(raw):
    """Turn a raw order from EITHER system into the common format above."""
    # TODO 1: if "amount_cents" in raw -> legacy order:
    #           id -> str, cust -> customer_id, product -> item, amount_cents / 100,
    #           status_code -> STATUS_CODES[...], delivered_ts -> date (UTC!) or None, note ""
    #         else -> shop order: keep the fields, but delivered_at "2026-12-02T14:30:00Z" -> "2026-12-02"
    #   Hints: datetime.fromtimestamp(ts, tz=timezone.utc).date().isoformat()
    #          datetime.fromisoformat("2026-12-02T14:30:00Z").date().isoformat()
    if "amount_cents" in raw:
        return {"order_id" : str(raw["id"]), "customer_id" : raw["cust"], "item" : raw["product"],
                "amount" : raw["amount_cents"]/100, "status" : STATUS_CODES[raw["status_code"]],
                "delivered_on" : datetime.fromtimestamp(raw["delivered_ts"], tz=timezone.utc).date().isoformat() if raw["delivered_ts"] else None,
                "note" : ""
            }
    return {
        "order_id" : raw["order_id"], "customer_id" : raw["customer_id"], "item" : raw["item"],
        "amount" : raw["amount"], "status" : raw["status"],
        "delivered_on" : datetime.fromisoformat(raw["delivered_at"]).date().isoformat() if raw["delivered_at"] else None,
        "note" : raw["note"]
    }


def find_raw_order(order_id):
    return SHOP_ORDERS.get(order_id) or LEGACY_ORDERS.get(order_id)


def get_customer(email):
    for customer in CUSTOMERS.values():
        if customer["email"].lower() == email.strip().lower():
            return customer
    return tool_error("validation", f"No customer with email {email!r}. Ask the customer to check it.", False)


def lookup_order(order_id):
    """Returns the RAW order, as its system stores it (normalize_result() fixes it afterwards)."""
    order_id = str(order_id).strip().lstrip("#")
    raw = find_raw_order(order_id)
    if raw is None:
        return tool_error("validation", f"No order {order_id!r}. Check the number or use get_order_history.", False)
    return raw


def get_order_history(customer_id):
    """Returns RAW orders from both systems, mixed."""
    orders = [o for o in SHOP_ORDERS.values() if o["customer_id"] == customer_id]
    orders += [o for o in LEGACY_ORDERS.values() if o["cust"] == customer_id]
    return {"customer_id": customer_id, "orders": orders}


def refunded_so_far(order_id):
    return sum(r["amount"] for r in REFUNDS if r["order_id"] == order_id)


def process_refund(order_id, amount, reason):
    raw = find_raw_order(order_id)
    if raw is None:
        return tool_error("validation", f"No order {order_id!r}.", False)
    order = normalize_order(raw)  # the backend reads both systems through the same function
    if order["status"] != "delivered":
        return tool_error("business", f"Order {order_id} is {order['status']}, not delivered", False,
                          "Your order has not been delivered yet. You can ask for a refund once it arrives.")
    if (TODAY - date.fromisoformat(order["delivered_on"])).days > RETURN_WINDOW_DAYS:
        return tool_error("business", f"Order {order_id} was delivered more than {RETURN_WINDOW_DAYS} days ago",
                          False, f"Returns are accepted up to {RETURN_WINDOW_DAYS} days after delivery.")
    # Partial refunds are allowed now, up to the order amount in total
    if refunded_so_far(order_id) + amount > order["amount"]:
        return tool_error("validation",
                          f"Refunds on order {order_id} would total more than its amount {order['amount']} "
                          f"(already refunded: {refunded_so_far(order_id)}).", False)
    refund = {"refund_id": f"R{len(REFUNDS) + 1:03d}", "order_id": order_id, "amount": amount, "reason": reason}
    REFUNDS.append(refund)
    return {"status": "refunded", **refund}


def escalate_to_human(customer_id, summary):
    ticket = {"ticket_id": f"T{len(ESCALATIONS) + 1:03d}", "customer_id": customer_id, "summary": summary}
    ESCALATIONS.append(ticket)
    return {"status": "escalated", **ticket}


TICKETS = []  # non-urgent tickets, answered by email within 48 h


def create_support_ticket(customer_id, topic, details):
    """A NON-urgent ticket: the team answers by email within 48 h. The conversation goes on with the agent."""
    if not topic.strip():
        return tool_error("validation", "topic is empty. Give a short topic, e.g. 'invoice error'.", False)
    ticket = {"ticket_id": f"S{len(TICKETS) + 1:03d}", "customer_id": customer_id, "topic": topic,
              "details": details, "answer_within": "48h by email"}
    TICKETS.append(ticket)
    return {"status": "ticket_created", **ticket}


# ---------- 3. Tools (descriptions from step 6) ----------
TOOLS = [
    {
        "name": "get_customer",
        "description": (
            "Find a customer account by email address and verify the customer. Returns id, name, email and tier. "
            "Call it FIRST, before any order or refund tool. Input: the full email, e.g. 'eva.rossi@nordwind.de'. "
            "Unknown email -> validation error: ask the customer to check the address."
        ),
        "input_schema": {"type": "object", "properties": {"email": {"type": "string"}}, "required": ["email"]},
    },
    {
        "name": "lookup_order",
        "description": (
            "Get the FULL details of ONE order: item, amount (dollars), status, delivery date (YYYY-MM-DD), note. "
            "Use it when you have the order number; if the customer does not know it, use get_order_history first. "
            "Input: digits only, e.g. '1042'. Unknown number -> validation error."
        ),
        "input_schema": {"type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]},
    },
    {
        "name": "get_order_history",
        "description": (
            "List ALL orders of the verified customer. Use it when the customer does not give an order number, "
            "then call lookup_order for one order. Input: the customer id from get_customer, e.g. 'C001'. "
            "An empty 'orders' list is a valid answer, not an error."
        ),
        "input_schema": {"type": "object", "properties": {"customer_id": {"type": "string"}},
                         "required": ["customer_id"]},
    },
    {
        "name": "process_refund",
        "description": (
            "Refund all or part of ONE delivered order of the verified customer (within 30 days of delivery). "
            "Partial refunds are allowed, up to the order amount in total. Amount in dollars, e.g. 349.0. "
            "Refunds above $500 are not allowed for you: use escalate_to_human instead."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"order_id": {"type": "string"}, "amount": {"type": "number"}, "reason": {"type": "string"}},
            "required": ["order_id", "amount", "reason"],
        },
    },
    # TODO 5 (task statement 2.1, written by YOU this time): escalate_to_human and create_support_ticket
    #   both "send the case to people", so Claude will mix them up. Rewrite BOTH descriptions so that
    #   each one answers:
    #     1. what it does and what it returns
    #     2. WHEN to use it rather than the other one   <- the key point
    #     3. the input format, with an example
    #     4. edge cases (customer not verified, empty topic, ...)
    #   Facts: escalate_to_human = a human takes over the conversation NOW.
    #          create_support_ticket = the team answers by EMAIL within 48 h, the chat goes on with you.
    #   Your descriptions must settle these 3 requests:
    #     "I want to talk to someone right now"                 -> ?
    #     "My invoice has an error, no rush"                     -> ?
    #     "My $1290 refund was blocked by the limit"             -> ?
    {
        "name": "escalate_to_human",
        "description": (
            "forward the urgent case over to a human support agent. It returns status, ticket_id, customer_id and summary. "
            "It used when customer ask to talk directly with human or when agent met retriction policy: refund over the limit e.g. above $500. "
            "End the conversation with customer to let human support agent continue. Input :  the id of the customer and summary about the case. "
            "For non-urgent requests (e.g. an invoice error, no rush), use create_support_ticket instead."
            # edge cases: what NOT to escalate (no verification gate on this tool: a customer who asks
            # for a human must always get one, even before get_customer)
            " Edge cases: it works even if the customer is not verified yet."
            " Do NOT escalate errors you can fix yourself: retry a transient error once, ask the customer to correct"
            " an unknown email or order number (validation error)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "customer_id": {"type": "string" , "description": "the id of the customer"}, 
                "summary": {"type": "string", "description" : "a resume of the case with order_id and the amount"}},
            "required": ["customer_id", "summary"],
        },
    },
    {
        "name": "create_support_ticket",
        "description": (
            "Creates a ticket for the support team for non urgent cases. So human support can will reply by EMAIL within 48 h. "
            "The creation of the ticket will not end the conversation with the customer. So the agent can continue with the customer. "
            "It take as inputs : customer_id ('C001'), topic (e.g. inoivce error)  and details. And return status and informations about the created ticket. "
            "If the customer wants a human now, or a refund is above $500, use escalate_to_human instead."
            # edge cases
            " Edge cases: the customer must be verified with get_customer first, otherwise you get a permission error."
            " An empty topic returns a validation error: give a short topic, e.g. 'invoice error'."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "customer_id": {"type": "string", "description": "the id of the customer"},
                "topic": {"type": "string", "description" : "the scope of the ticket"},
                "details": {"type": "string", "description": "the details of the ticket"},
            },
            "required": ["customer_id", "topic", "details"],
        },
    },
]

FUNCTIONS = {f.__name__: f for f in (get_customer, lookup_order, get_order_history, process_refund,
                                     escalate_to_human, create_support_ticket)}

SYSTEM = """You are the customer support agent of an online kitchenware shop.
You resolve returns, refunds and order questions using your tools.
Identify the customer with get_customer before acting on their orders.
Refunds above $500 must go to a human with escalate_to_human.
When a tool returns an error, react to its errorCategory:
- transient -> retry the same call once
- validation -> fix the input or ask the customer to correct it
- business -> do not retry; tell the customer the customerMessage
- permission -> do what the message says, never work around it
"""


# ---------- 4. BEFORE the tool runs: the gates (task statements 1.4 / 1.5) ----------
verified_customer_id = None


def check_policy(name, tool_input):
    """Return a structured error if the call breaks a rule, else None. (step 8: PreToolUse hook)"""
    if name in ("lookup_order", "get_order_history", "process_refund", "create_support_ticket") \
            and verified_customer_id is None:
        return tool_error("permission", "Customer not verified. Call get_customer with the customer's email first.",
                          False)
    if name == "get_order_history" and tool_input.get("customer_id") != verified_customer_id:
        return tool_error("permission", "You can only list the orders of the verified customer.", False)
    if name == "process_refund":
        raw = find_raw_order(tool_input["order_id"])
        if raw and normalize_order(raw)["customer_id"] != verified_customer_id:
            return tool_error("permission", "This order does not belong to the verified customer.", False)

        # TODO 2: a refund ABOVE REFUND_LIMIT is blocked and REDIRECTED to a human.
        #   Return tool_error("permission", ..., False) whose message tells Claude to call
        #   escalate_to_human, and what to put in the summary (order id, amount, reason).
        #   Exactly $500 is still allowed ("above").
        #   Why "permission" and not "business"? The refund is legitimate: a human CAN do it, the agent cannot.
        # TODO 3: close the loophole. Partial refunds are allowed, so Claude could split a $1290 refund
        #   into 3 x $430, each under the limit. Block when refunded_so_far(order_id) + amount > REFUND_LIMIT.
        #   (You can merge TODO 2 and 3 into one condition.)
        # TODO 2 + 3 merged: refunded_so_far() is 0 when nothing was refunded yet, so the limit on a
        # single refund (TODO 2) is just a special case of the limit on the total (TODO 3).
        order_id = tool_input["order_id"]
        amount = tool_input["amount"]                      # the amount Claude ASKS for, not the order amount
        already = refunded_so_far(order_id)
        if already + amount > REFUND_LIMIT:
            return tool_error(
                "permission",                              # a human CAN do it, the agent cannot
                f"Refunds above ${REFUND_LIMIT:.0f} per order need a human. "
                f"Do not call process_refund again for this order: call escalate_to_human instead. "
                f"Put in the summary: order {order_id}, requested amount ${amount}, "
                f"already refunded ${already}, customer's reason: {tool_input.get('reason', 'not given')!r}.",
                False,
            )

    return None


# ---------- 5. AFTER the tool runs: normalization (task statement 1.5) ----------
def normalize_result(name, result):
    """Rewrite a tool result before Claude reads it. (step 8: PostToolUse hook)"""
    # TODO 4: - errors (result.get("isError")) are returned unchanged
    #         - lookup_order: return normalize_order(result)
    #         - get_order_history: normalize every order of result["orders"]
    #         - other tools: unchanged
    if result.get("isError"):
        return result
    if name == "lookup_order": return normalize_order(result)
    if name == "get_order_history":
        structured_result = {**result, "orders" : [normalize_order(res) for res in result["orders"]]}
        return structured_result
    return result


def run_tool(name, tool_input):
    global verified_customer_id
    print(f"  [tool] {name}({tool_input})")
    result = check_policy(name, tool_input)                 # BEFORE: may block the call
    if result is None:
        raw = FUNCTIONS[name](**tool_input)
        print(f"  [raw] {raw}")
        result = normalize_result(name, raw)                # AFTER: Claude only sees the clean version
    if name == "get_customer" and not result.get("isError"):
        verified_customer_id = result["id"]
    print(f"  [result] {result}")
    return result


# ---------- 6. The agentic loop (from step 6) ----------
def chat_with_tools(client, history, user_input, model, max_tokens=16000):
    history.append({"role": "user", "content": user_input})
    while True:
        response = client.messages.create(model=model, max_tokens=max_tokens, system=SYSTEM,
                                          tools=TOOLS, messages=history)
        history.append({"role": "assistant", "content": response.content})
        if response.stop_reason != "tool_use":
            return response
        tool_results = []
        for block in (b for b in response.content if b.type == "tool_use"):
            try:
                result = run_tool(block.name, block.input)
                tool_result = {"type": "tool_result", "tool_use_id": block.id, "content": json.dumps(result)}
                if result.get("isError"):
                    tool_result["is_error"] = True
                tool_results.append(tool_result)
            except Exception as e:
                print(f"  [error] {block.name}: {e}")
                tool_results.append({"type": "tool_result", "tool_use_id": block.id,
                                     "content": f"{type(e).__name__}: {e}", "is_error": True})
        history.append({"role": "user", "content": tool_results})


def reply_text(response):
    return "".join(block.text for block in response.content if block.type == "text")


# ---------- 7. Offline check (no API call). Answer key: try the TODOs first. ----------
NORMALIZED_1042 = {"order_id": "1042", "customer_id": "C001", "item": "Espresso machine", "amount": 349.0,
                   "status": "delivered", "delivered_on": "2026-12-02", "note": "customer reported damage"}
NORMALIZED_1045 = {"order_id": "1045", "customer_id": "C001", "item": "Range cooker", "amount": 1290.0,
                   "status": "delivered", "delivered_on": "2026-12-08", "note": ""}


def description(tool_name):
    return next(t["description"] for t in TOOLS if t["name"] == tool_name)


def is_permission_to_human(r):
    return isinstance(r, dict) and r.get("errorCategory") == "permission" and "escalate_to_human" in r.get("message", "")


CASES = [
    # (label, call, test on the result, what we want)
    ("shop order (ISO 8601)", lambda: normalize_order(SHOP_ORDERS["1042"]),
     lambda r: r == NORMALIZED_1042, NORMALIZED_1042),
    ("legacy order (cents, Unix ts, code 3)", lambda: normalize_order(LEGACY_ORDERS["1045"]),
     lambda r: r == NORMALIZED_1045, NORMALIZED_1045),
    ("legacy order not delivered", lambda: normalize_order(LEGACY_ORDERS["1046"]),
     lambda r: r["status"] == "shipped" and r["delivered_on"] is None and r["amount"] == 45.0,
     "status 'shipped', delivered_on None, amount 45.0"),
    ("lookup_order result normalized", lambda: normalize_result("lookup_order", LEGACY_ORDERS["1045"]),
     lambda r: r == NORMALIZED_1045, NORMALIZED_1045),
    ("history: every order normalized", lambda: normalize_result("get_order_history", get_order_history("C001")),
     lambda r: [o["status"] for o in r["orders"]] == ["delivered", "shipped", "delivered", "shipped"],
     "statuses ['delivered', 'shipped', 'delivered', 'shipped']"),
    ("error left unchanged", lambda: normalize_result("lookup_order", lookup_order("9999")),
     lambda r: r.get("errorCategory") == "validation", "the validation error, unchanged"),
    ("refund $349 (under limit)", lambda: check_policy("process_refund", {"order_id": "1042", "amount": 349}),
     lambda r: r is None, "None (allowed)"),
    ("refund $500 exactly", lambda: check_policy("process_refund", {"order_id": "1045", "amount": 500}),
     lambda r: r is None, "None (allowed: the limit is ABOVE $500)"),
    ("refund $1290 (above limit)", lambda: check_policy("process_refund", {"order_id": "1045", "amount": 1290}),
     is_permission_to_human, "permission error whose message names escalate_to_human"),
    ("split refund: $430 after $430", lambda: (REFUNDS.append({"order_id": "1045", "amount": 430.0}),
                                                check_policy("process_refund", {"order_id": "1045", "amount": 430}))[1],
     is_permission_to_human, "permission error (430 + 430 > 500)"),
    # TODO 5: a code check can only see if the descriptions point to each other; the real test is the chat
    ("escalate description names the other tool", lambda: description("escalate_to_human"),
     lambda d: "create_support_ticket" in d, "the text 'create_support_ticket' (when NOT to escalate)"),
    ("ticket description names the other tool + 48 h", lambda: description("create_support_ticket"),
     lambda d: "escalate_to_human" in d and "48" in d, "the texts 'escalate_to_human' and '48'"),
]


def self_check():
    global verified_customer_id
    verified_customer_id = "C001"
    ok = 0
    for label, call, test, want in CASES:
        try:
            result = call()
            good = bool(test(result))
        except Exception as e:
            result, good = f"raised {type(e).__name__}: {e}", False
        ok += good
        print(f"{'✔' if good else '✘'} {label}" + ("" if good else f"\n    got:  {result}\n    want: {want}"))
    REFUNDS.clear()
    print(f"\n{ok}/{len(CASES)} correct")


if __name__ == "__main__":
    if "--check" in sys.argv:
        self_check()
        sys.exit()

    client, model = make_client()
    history = []
    while True:
        user_input = input("\nYou: ")
        if user_input.strip().lower() in ("exit", "quit"):
            break
        response = chat_with_tools(client, history, user_input, model=model)
        print(f"\nClaude: {reply_text(response)}")
        print(f"[stop_reason={response.stop_reason} | refunds={REFUNDS} | escalations={ESCALATIONS} | tickets={TICKETS}]")
