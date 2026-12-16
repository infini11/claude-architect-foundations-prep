# Structured tool errors (task statement 2.2)

## The idea
A tool never returns a bare "Operation failed". It returns a **structured error** that tells the agent **how to react**:

```json
{
  "isError": true,
  "errorCategory": "business",
  "isRetryable": false,
  "message": "Order 1044 was delivered more than 30 days ago",
  "customerMessage": "Returns are accepted up to 30 days after delivery."
}
```

| Field | Reader | Role |
|---|---|---|
| `isError` | code + agent | marks an error (MCP `isError`, which becomes `is_error: true` in the API `tool_result`) |
| `errorCategory` | agent | which reaction to choose |
| `isRetryable` | agent | can the **same call** succeed if made again? |
| `message` | **agent** | what happened and what to do next (always present) |
| `customerMessage` | **customer** | official sentence to say as-is (**only for `business`**) |

## The 4 categories

| Category | Cause | Examples | `isRetryable` | Agent reaction | `customerMessage` |
|---|---|---|---|---|---|
| **`transient`** | temporary system failure | timeout, service down | **True** | retry silently | no |
| **`validation`** | wrong input | unknown email, order "ABC" / 9999, amount > order | False | fix it or ask the customer | no |
| **`business`** | valid request blocked by a **company rule** | > 30 days, not delivered, already refunded | False | do not retry, give `customerMessage`, offer escalation | **yes** |
| **`permission`** | caller **not allowed** | customer not verified, another customer's order | False | do the missing step (`get_customer`), never work around it | no |

## How to choose (2 questions)
1. **Can the same call succeed if made again?** Yes → `transient` (the ONLY one with `isRetryable = True`).
2. **If not, where is the block?**
   - the **input** is wrong or points to nothing → `validation`
   - a **company policy** says no → `business`
   - the caller **has no right** → `permission`

## Traps
- **`validation` vs `business`**: "refund ABC" is a wrong input → `validation`; "refund my order from 2 months ago" is valid but forbidden → `business`.
- **Refund > order amount** → `validation` (impossible input; a corrected amount will pass).
- **Already refunded** → `business` (the customer has the right, the policy blocks).
- **Empty result ≠ error**: a customer with no orders → `{"orders": []}`. Do not confuse it with an **access failure** (timeout), which IS an error.
- **`isRetryable = True` in the wrong place** → the agent loops on an error that will never go away.

## Why `customerMessage` only for `business`
- `transient` / `validation` / `permission`: **the agent fixes it itself** → `message` is enough.
- `business`: **the customer must learn the answer is no** → the backend sets the official wording: the rule stays exact, consistent for every customer, and Claude cannot promise an exception.

> If the agent can fix it → `message`. If the customer must hear "no" → `customerMessage`.

## Exam takeaways
- A generic error prevents recovery; a structured error (category + retryable + message) lets the agent choose.
- Valid empty result ≠ access failure.
- MCP `isError` ↔ API `is_error`.
- Rules that must be exact are guaranteed by code (`customerMessage`, gates), not by the prompt.
- Claude calls the wrong tool between two similar tools → improve the **descriptions** (2.1).

Code: [`src/step6_tool_design.py`](../src/step6_tool_design.py)
