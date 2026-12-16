"""Step 6: tool design + structured errors, on Exam Scenario 1 (Customer Support Resolution Agent).

Task statements:
  2.1 tool descriptions are what Claude uses to pick a tool: make similar tools clearly different
  2.2 structured errors (errorCategory, isRetryable, messages) so the agent can choose how to recover;
      an access failure is NOT the same thing as a valid empty result

Usage (from the repo root):
  python3 src/step6_tool_design.py --check   # offline: checks your errors, no API call
  python3 src/step6_tool_design.py           # chat with the agent
"""
import json
import sys
from datetime import date

from backend import make_client

TODAY = date(2026, 12, 15)  # fixed "today" so the return window gives the same answer every run
RETURN_WINDOW_DAYS = 30

# ---------- 1. Fake backend ----------
CUSTOMERS = {
    "C001": {"id": "C001", "name": "Eva Rossi", "email": "eva.rossi@nordwind.de", "tier": "gold"},
    "C002": {"id": "C002", "name": "Sarah Jenkins", "email": "s.jenkins@apexlogistics.com", "tier": "standard"},
    "C003": {"id": "C003", "name": "Tom Weber", "email": "tom.weber@example.com", "tier": "standard"},  # no orders yet
}

ORDERS = {
    "1042": {"order_id": "1042", "customer_id": "C001", "item": "Espresso machine", "amount": 349.00,
             "status": "delivered", "delivered_on": "2026-12-02", "note": "customer reported damage"},
    "1043": {"order_id": "1043", "customer_id": "C001", "item": "Milk frother", "amount": 59.90,
             "status": "shipped", "delivered_on": None, "note": ""},
    "1044": {"order_id": "1044", "customer_id": "C001", "item": "Knife set", "amount": 89.00,
             "status": "delivered", "delivered_on": "2026-10-01", "note": ""},
    "2001": {"order_id": "2001", "customer_id": "C002", "item": "Standing desk", "amount": 820.00,
             "status": "delivered", "delivered_on": "2026-11-20", "note": ""},
}

FLAKY = {"1044": 1}  # the order service times out this many times on these orders, then works
REFUNDS = []
ESCALATIONS = []


def tool_error(category, message, retryable, customer_message=None):
    """Build a structured error returned by a tool (the MCP isError pattern).

    category: "transient" | "validation" | "business" | "permission"
    message: what went wrong, for the agent
    retryable: True only if calling AGAIN with the SAME input can succeed
    customer_message: optional sentence the agent can tell the customer (business rules)
    """
    # TODO 1: return a dict with the keys
    #   "isError": True, "errorCategory": category, "isRetryable": retryable,
    #   "message": message, and "customerMessage": customer_message (only if given)
    error = {
        "isError": True,
        "errorCategory": category,
        "isRetryable": retryable,
        "message": message,
    }
    if customer_message:
        error["customerMessage"] = customer_message
    return error


def get_customer(email):
    for customer in CUSTOMERS.values():
        if customer["email"].lower() == email.strip().lower():
            return customer
    # TODO 2a: replace with tool_error(...): which category? retryable or not?
    return tool_error(
        category="validation",
        message=f"No customer with email {email!r}. Ask the customer to check the address.",
        retryable=False
    )


def lookup_order(order_id):
    order_id = order_id.strip().lstrip("#")
    if not order_id.isdigit():
        # TODO 2b: the order number is not a number (e.g. "ABC")
        return tool_error(
            category="validation",
            message=f"{order_id!r} is not a valid order number: order numbers are digits only, e.g. '1042'.",
            retryable=False
        )
    if FLAKY.get(order_id, 0) > 0:
        FLAKY[order_id] -= 1
        # TODO 2c: the order service did not answer in time (next call will work)
        return tool_error(
            category="transient",
            message="Order service timeout. Retry the same call.",
            retryable=True
        )
    if order_id not in ORDERS:
        # TODO 2d: no order with this number
        return tool_error(
            category="validation",
            message=f"No order {order_id!r}. Ask the customer to check the number, or use get_order_history.",
            retryable=False
        )
    return ORDERS[order_id]


def get_order_history(customer_id):
    orders = [o for o in ORDERS.values() if o["customer_id"] == customer_id]
    # TODO 2e: a customer with NO orders: is it an error? (think: access failure vs valid empty result)
    return {"customer_id": customer_id, "orders": [{k: o[k] for k in ("order_id", "item", "status")} for o in orders]}


def process_refund(order_id, amount, reason):
    order = ORDERS.get(order_id)
    if order is None:
        return tool_error(
            category="validation",
            message=f"No order {order_id!r}. Check the order number with lookup_order or get_order_history.",
            retryable=False
        )
    if amount > order["amount"]:
        return tool_error(
            category="validation",
            message=f"Refund {amount} is more than the order amount {order['amount']}. Use an amount <= {order['amount']}.",
            retryable=False
        )
    if order["status"] != "delivered":
        # TODO 2h: business rule. Add a customer_message the agent can say as-is
        return tool_error(
            category="business",
            message=f"Order {order_id} is {order['status']}, not delivered yet",
            retryable=False,
            customer_message="Your order has not been delivered yet. You can ask for a refund once it arrives."
        )
    if (TODAY - date.fromisoformat(order["delivered_on"])).days > RETURN_WINDOW_DAYS:
        # TODO 2i: business rule. Add a customer_message the agent can say as-is
        return tool_error(
            category="business",
            message=f"Order {order_id} was delivered more than {RETURN_WINDOW_DAYS} days ago",
            retryable=False,
            customer_message=f"Returns are accepted up to {RETURN_WINDOW_DAYS} days after delivery."
        )
    if any(r["order_id"] == order_id for r in REFUNDS):
        return tool_error(
            category="business",
            message=f"Order {order_id} was already refunded",
            retryable=False,
            customer_message="This order has already been refunded."
        )
    refund = {"refund_id": f"R{len(REFUNDS) + 1:03d}", "order_id": order_id, "amount": amount, "reason": reason}
    REFUNDS.append(refund)
    return {"status": "refunded", **refund}


def escalate_to_human(customer_id, summary):
    ticket = {"ticket_id": f"T{len(ESCALATIONS) + 1:03d}", "customer_id": customer_id, "summary": summary}
    ESCALATIONS.append(ticket)
    return {"status": "escalated", **ticket}


# ---------- 2. Tool descriptions (task statement 2.1) ----------
# TODO 3: rewrite the 5 descriptions. For each tool say:
#   - what it does and what it returns
#   - the input format, with an example
#   - WHEN to use it, and when to use another tool instead (lookup_order vs get_order_history!)
#   - edge cases (e.g. what happens with an unknown id)
# They are deliberately vague and overlapping now: lookup_order and get_order_history look the same.
TOOLS = [
    {
        "name": "get_customer",
        "description": (
            "Find a customer account by email address and verify the customer. Returns id, name, email and tier. "
            "Call it FIRST in every conversation, before any order or refund tool: the other tools need the "
            "customer id it returns. Input: the full email the customer gave, e.g. 'eva.rossi@nordwind.de' "
            "(case does not matter). Unknown email -> validation error: ask the customer to check the address."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"email": {"type": "string", "description": "Customer email address"}},
            "required": ["email"],
        },
    },
    {
        "name": "lookup_order",
        "description": (
            "Get the FULL details of ONE order: item, amount, status, delivery date and notes. "
            "Use it when you have the order number (the customer gave it, or you found it with get_order_history), "
            "e.g. before a refund to check the amount and delivery date. If the customer does not know the "
            "number, use get_order_history instead. Input: digits only, e.g. '1042' ('#1042' is accepted). "
            "Non-numeric or unknown number -> validation error. Timeout -> transient error: retry once."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"order_id": {"type": "string", "description": "Order number, e.g. '1042'"}},
            "required": ["order_id"],
        },
    },
    {
        "name": "get_order_history",
        "description": (
            "List ALL orders of the verified customer, as a SHORT summary: order_id, item, status only "
            "(no amount, no delivery date). Use it when the customer does not give an order number "
            "(e.g. 'my espresso machine') to find it, then call lookup_order for the details. "
            "Input: the customer id returned by get_customer, e.g. 'C001'. "
            "An empty 'orders' list is a valid answer (the customer has no orders), not an error."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"customer_id": {"type": "string", "description" : "The id of the customer eg 'C001'"}},
            "required": ["customer_id"],
        },
    },
    {
        "name": "process_refund",
        "description": (
            "Refund all or part of ONE order of the verified customer. Returns the refund id. "
            "Use it only after lookup_order, once you know the order is delivered, was delivered less than "
            "30 days ago and was not refunded already. Amount: a number <= the order amount, e.g. 349.0. "
            "A policy refusal comes back as a business error with a customerMessage to tell the customer: "
            "do not retry it."
        ),
        "input_schema":{
            "type": "object",
            "properties": {
                "order_id": {"type": "string", "description": "Order number, e.g. '1042'"},
                "amount": {"type": "number", "description": "Amount to refund, at most the order amount"},
                "reason": {"type": "string", "description": "Why the customer asks for a refund"}
            },
            "required":["order_id", "amount", "reason"],
        }
    },
    {
        "name": "escalate_to_human",
        "description": (
            "Hand the case over to a human support agent and return a ticket id. Use it when the customer asks "
            "for a human, when a business rule blocks the request and the customer disputes it, or when you "
            "cannot resolve the case with the other tools. Do NOT use it for errors you can fix yourself "
            "(retry a timeout, ask for a correct email or order number). Input: customer id (e.g. 'C001') and "
            "a summary a human can act on without rereading the chat: request, orders, what was tried, why it failed."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "customer_id": {"type": "string", "description": "Customer id, e.g. 'C001'"},
                "summary": {"type": "string", "description": "What the customer wants and what was already done"},
            },
            "required": ["customer_id", "summary"],
        },
    },
]

FUNCTIONS = {f.__name__: f for f in (get_customer, lookup_order, get_order_history, process_refund, escalate_to_human)}

# TODO 4: add 3 lines telling the agent how to react to each kind of error:
#   transient + retryable -> retry; validation -> ask the customer to correct the input;
#   business -> explain using customerMessage, do not retry; permission -> follow the message
SYSTEM = """You are the customer support agent of an online kitchenware shop.
You resolve returns, refunds and order questions using your tools.
Identify the customer with get_customer before acting on their orders.
Escalate to a human when the customer asks for one or when you cannot resolve the case.
When a tool returns an error, react to its errorCategory:
- transient (isRetryable true) -> retry the same call once, without telling the customer
- validation -> fix the input yourself if you can, otherwise ask the customer to correct it
- business -> do not retry; tell the customer the customerMessage, and offer an escalation if they disagree
- permission -> do what the message says (e.g. verify the customer first), never work around it
"""


# ---------- 3. Business rules enforced in code (from step 5) ----------
verified_customer_id = None


def check_policy(name, tool_input):
    """Return a structured error if the call breaks a business rule, else None."""
    if name in ("lookup_order", "get_order_history", "process_refund") and verified_customer_id is None:
        # TODO 5: same as before, but as a structured error instead of raising PermissionError
        return tool_error(
            category="permission",
            message="Customer not verified. Call get_customer with the customer's email first.",
            retryable=False
        )
    if name == "get_order_history" and tool_input.get("customer_id") != verified_customer_id:
        return tool_error(
            category="permission",
            message="You can only list the orders of the verified customer.",
            retryable=False
        )
    if name == "process_refund":
        order = ORDERS.get(tool_input["order_id"])
        if order and order["customer_id"] != verified_customer_id:
            return tool_error(
                category="permission",
                message="This order does not belong to the verified customer.",
                retryable=False
            )
    return None


def run_tool(name, tool_input):
    global verified_customer_id
    print(f"  [tool] {name}({tool_input})")
    result = check_policy(name, tool_input) or FUNCTIONS[name](**tool_input)
    if name == "get_customer" and not result.get("isError"):
        verified_customer_id = result["id"]
    print(f"  [result] {result}")
    return result


# ---------- 4. The agentic loop (your step 5 loop) ----------
def chat_with_tools(client, history, user_input, model, max_tokens=16000):
    history.append({"role": "user", "content": user_input})
    while True:
        response = client.messages.create(
                model=model,
                max_tokens=max_tokens,
                system=SYSTEM,
                tools=TOOLS,
                messages=history
            )
        history.append({"role": "assistant", "content": response.content})
        if response.stop_reason != "tool_use":
            return response

        tool_results = []
        for block in (b for b in response.content if b.type == "tool_use"):
            try:
                result = run_tool(block.name, block.input)
                # TODO 6: if result is a structured error (result.get("isError")), add "is_error": True
                #   to the tool_result. MCP's isError flag = the API's is_error flag.
                tool_result = {"type": "tool_result", "tool_use_id": block.id, "content": json.dumps(result)}
                if result.get("isError"):
                    tool_result["is_error"] = True
                tool_results.append(tool_result)
            except Exception as e:  # a real bug in our code, not a business error
                print(f"  [error] {block.name}: {e}")
                tool_results.append({"type": "tool_result", "tool_use_id": block.id,
                                     "content": f"{type(e).__name__}: {e}", "is_error": True})
        history.append({"role": "user", "content": tool_results})


def reply_text(response):
    return "".join(block.text for block in response.content if block.type == "text")


# ---------- 5. Offline check of your errors (no API call) ----------
# Answer key below: try the TODOs before reading it.
CASES = [
    # (description, call, expected category or None for "not an error", expected retryable)
    ("unknown email", lambda: get_customer("nobody@example.com"), "validation", False),
    ("order number 'ABC'", lambda: lookup_order("ABC"), "validation", False),
    ("order service timeout", lambda: lookup_order("1044"), "transient", True),
    ("same order, 2nd try", lambda: lookup_order("1044"), None, None),
    ("order 9999 does not exist", lambda: lookup_order("9999"), "validation", False),
    ("customer with no orders", lambda: get_order_history("C003"), None, None),
    ("refund > order amount", lambda: process_refund("1042", 500, "damaged"), "validation", False),
    ("refund not delivered", lambda: process_refund("1043", 59.90, "changed mind"), "business", False),
    ("refund after 30 days", lambda: process_refund("1044", 89, "blunt"), "business", False),
    ("refund OK", lambda: process_refund("1042", 349, "damaged"), None, None),
    ("refund twice", lambda: process_refund("1042", 349, "damaged"), "business", False),
    ("not verified (gate)", lambda: check_policy("process_refund", {"order_id": "1042"}), "permission", False),
]


def self_check():
    ok = 0
    for label, call, category, retryable in CASES:
        try:
            result = call()
        except Exception as e:
            print(f"✘ {label}: raised {type(e).__name__}: {e}")
            continue
        is_error = isinstance(result, dict) and result.get("isError") is True
        if category is None:
            good = not is_error and "error" not in (result or {})
            want = "a normal result (not an error)"
        else:
            good = is_error and result.get("errorCategory") == category and result.get("isRetryable") is retryable
            want = f"errorCategory={category!r}, isRetryable={retryable}"
        if category == "business" and good and not result.get("customerMessage"):
            good, want = False, want + " AND a customerMessage"
        ok += good
        print(f"{'✔' if good else '✘'} {label}" + ("" if good else f"\n    got:  {result}\n    want: {want}"))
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
        print(f"[stop_reason={response.stop_reason} | refunds={REFUNDS} | escalations={ESCALATIONS}]")
