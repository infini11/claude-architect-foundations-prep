"""Step 5: the agentic loop, applied to Exam Scenario 1 (Customer Support Resolution Agent).

Claude can call 4 backend tools: get_customer, lookup_order, process_refund, escalate_to_human.
Exam task statement 1.1: loop while stop_reason == "tool_use", stop on "end_turn".
"""
import json

from backend import make_client

# ---------- 1. Fake backend (in real life: your CRM / order system behind MCP tools) ----------
CUSTOMERS = {
    "C001": {"id": "C001", "name": "Eva Rossi", "email": "eva.rossi@nordwind.de", "tier": "gold"},
    "C002": {"id": "C002", "name": "Sarah Jenkins", "email": "s.jenkins@apexlogistics.com", "tier": "standard"},
}

ORDERS = {
    "1042": {"order_id": "1042", "customer_id": "C001", "item": "Espresso machine", "amount": 349.00,
             "status": "delivered", "delivered_on": "2026-12-02", "note": "customer reported damage"},
    "1043": {"order_id": "1043", "customer_id": "C001", "item": "Milk frother", "amount": 59.90,
             "status": "shipped", "delivered_on": None, "note": ""},
    "2001": {"order_id": "2001", "customer_id": "C002", "item": "Standing desk", "amount": 820.00,
             "status": "delivered", "delivered_on": "2026-11-20", "note": ""},
}

REFUNDS = []      # refunds we "processed"
ESCALATIONS = []  # tickets handed to a human


def get_customer(email):
    for customer in CUSTOMERS.values():
        if customer["email"].lower() == email.strip().lower():
            return customer
    return {"error": f"No customer with email {email!r}"}


def lookup_order(order_id):
    order = ORDERS.get(order_id.strip().lstrip("#"))
    return order or {"error": f"No order {order_id!r}"}


def process_refund(order_id, amount, reason):
    order = ORDERS.get(order_id)
    if order is None:
        return {"error": f"No order {order_id!r}"}
    if amount > order["amount"]:
        return {"error": f"Refund {amount} is more than the order amount {order['amount']}"}
    refund = {"refund_id": f"R{len(REFUNDS) + 1:03d}", "order_id": order_id, "amount": amount, "reason": reason}
    REFUNDS.append(refund)
    return {"status": "refunded", **refund}


def escalate_to_human(customer_id, summary):
    ticket = {"ticket_id": f"T{len(ESCALATIONS) + 1:03d}", "customer_id": customer_id, "summary": summary}
    ESCALATIONS.append(ticket)
    return {"status": "escalated", **ticket}


# ---------- 2. Tool descriptions sent to Claude (name + description + JSON schema of the input) ----------
# Descriptions are kept SHORT on purpose: step 6 (task statement 2.1) improves them.
TOOLS = [
    {
        "name": "get_customer",
        "description": "Find a customer account by email. Returns id, name, email and tier.",
        "input_schema": {
            "type": "object",
            "properties": {"email": {"type": "string", "description": "Customer email address"}},
            "required": ["email"],
        },
    },
    {
        "name": "lookup_order",
        "description": "Get the details of an order by its order number: item, amount, status, delivery date.",
        "input_schema": {
            "type": "object",
            "properties": {"order_id": {"type": "string", "description": "Order number, e.g. '1042'"}},
            "required": ["order_id"],
        },
    },
    # TODO 0: write the tool definition of process_refund, on the model of the others:
    #   - 3 inputs, all required: order_id (string), amount (number), reason (string)
    #   - a description saying what it does (refund all or part of an order)
    {
        "name": "process_refund",
        "description": "Refund all or part of an order when customer ask for refund.",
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
        "description": "Hand the case over to a human support agent. Use when you cannot resolve the case yourself.",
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

FUNCTIONS = {
    "get_customer": get_customer,
    "lookup_order": lookup_order,
    "process_refund": process_refund,
    "escalate_to_human": escalate_to_human,
}

SYSTEM = """You are the customer support agent of an online kitchenware shop.
You resolve returns, refunds and order questions using your tools.
Identify the customer with get_customer before acting on their orders.
Escalate to a human when the customer asks for one or when you cannot resolve the case."""


# ---------- Business rules enforced in CODE (task statements 1.4 / 1.5) ----------
# The SYSTEM prompt only ASKS Claude to identify the customer first: Claude follows it
# most of the time, not always. These checks make the rule a guarantee.

verified_customer_id = None  # set by the CODE when get_customer really found someone


def check_policy(name, tool_input):
    """Run BEFORE a tool: raise PermissionError if the call breaks a business rule."""
    # Rule 1: no order access and no refund before a verified customer
    if name in ("lookup_order", "process_refund") and verified_customer_id is None:
        raise PermissionError("Customer not verified. Call get_customer with the customer's email first.")

    # Rule 2: a customer can only get refunds on their own orders
    if name == "process_refund":
        order = ORDERS.get(tool_input["order_id"])
        if order and order["customer_id"] != verified_customer_id:
            raise PermissionError("This order does not belong to the verified customer.")


def run_tool(name, tool_input):
    """Run the Python function Claude asked for, with the arguments Claude chose."""
    global verified_customer_id
    print(f"  [tool] {name}({tool_input})")

    # 1. BEFORE: the gate. A PermissionError is caught by chat_with_tools()
    #    and sent back to Claude as a tool_result with is_error=True.
    check_policy(name, tool_input)

    # 2. Run the tool (only reached if the gate let it through)
    result = FUNCTIONS[name](**tool_input)

    # 3. AFTER: remember the verification, only if it really succeeded
    if name == "get_customer" and "error" not in result:
        verified_customer_id = result["id"]

    print(f"  [result] {result}")
    return result


# ---------- 3. The agentic loop ----------
def chat_with_tools(client, history, user_input, model, max_tokens=16000):
    """Send the user message, run every tool Claude asks for, and return the final response."""
    history.append({"role": "user", "content": user_input})

    while True:
        # TODO 1: call client.messages.create(...) like in step 2, adding system=SYSTEM and tools=TOOLS
        response = client.messages.create(
            model=model,
            max_tokens=max_tokens,
            messages=history,
            system=SYSTEM,
            tools=TOOLS
        )
        # TODO 2: append the assistant reply to the history (role "assistant", content = response.content)
        #   (the WHOLE content: thinking + text + tool_use blocks, not only the text)
        history.append({"role":"assistant", "content": response.content})
        # TODO 3: if response.stop_reason != "tool_use": Claude is done -> return response
        if response.stop_reason != "tool_use":
            return response
        # TODO 4: otherwise, for each block in response.content with block.type == "tool_use":
        #   - result = run_tool(block.name, block.input)
        #   - build {"type": "tool_result", "tool_use_id": block.id, "content": json.dumps(result)}
        tool_results = []  # ONE list for all the tools of this turn
        for block in (b for b in response.content if b.type == "tool_use"):
            try:
                result = run_tool(block.name, block.input)
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,  # links the result to Claude's request
                    "content": json.dumps(result),
                })
            except Exception as e:
                # Always answer every tool_use, even on failure, so Claude can react
                print(f"  [error] {block.name}: {e}")
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": f"{type(e).__name__}: {e}",
                    "is_error": True,
                })

        # TODO 5: append ONE user message whose content is the list of tool_result blocks,
        #   then loop again so Claude can read the results
        history.append({"role": "user", "content": tool_results})
            


def reply_text(response):
    return "".join(block.text for block in response.content if block.type == "text")


if __name__ == "__main__":
    client, model = make_client()
    history = []

    while True:
        user_input = input("\nYou: ")
        if user_input.strip().lower() in ("exit", "quit"):
            break
        response = chat_with_tools(client, history, user_input, model=model)
        print(f"\nClaude: {reply_text(response)}")
        print(f"[stop_reason={response.stop_reason} | refunds={REFUNDS} | escalations={ESCALATIONS}]")
