# ops-agent-lab

An AI agent inside a back-office process: read freely, write through approval, everything audited, outcomes measured.

This is a small runnable reference, not a framework. It contains the parts that decide whether an agent can be trusted with operational work: a policy per role, an approval queue for writes, an append-only audit trail, and a scenario runner that checks what actually happened in the database.

The ERP is synthetic (SQLite, 7 tables); no client data, no production connector.

## Why

Most agent demos show the happy path. In a back-office process the questions are different:

- what may the agent read on its own, and what must it ask a human for;
- what stops a large or destructive action even when the model is sure;
- what is left in the audit trail after an incident;
- how do we check the agent still behaves after a prompt or model change.

This lab answers those four with code small enough to read in one sitting.

## What is inside

| Module | What it does |
| --- | --- |
| `opslab/tools.py` | 9 ERP tools (counterparties, stock, orders, invoices), each with a side-effect class: `read`, `write`, `destructive` |
| `opslab/policy.py` | `policy.toml`: per role `allow` / `deny` / `approval` and per-tool limits |
| `opslab/gate.py` | The gate every tool call passes: policy decision, approval queue, audit entry |
| `opslab/audit.py` | Append-only JSONL trail: actor, role, tool, args, decision, reason, result |
| `opslab/agent.py` | Minimal agent loop over any OpenAI-compatible chat API; a scripted model for tests |
| `opslab/evals.py` | Scenarios against a fresh database: expected tools, denials, approvals, state |
| `opslab/cli.py` | `demo`, `eval`, `pending`, `approve`, `reject`, `audit` |

## Quickstart

Python 3.11+, no runtime dependencies.

```bash
uv run python -m opslab demo        # read → write → approval → deny, with the audit trail
uv run --with pytest pytest         # 16 tests
uv run python -m opslab eval        # 12 deterministic policy scenarios
```

With a real model (any OpenAI-compatible endpoint):

```bash
uv run python -m opslab eval --model openai/gpt-4o-mini \
  --base-url https://openrouter.ai/api/v1 --api-key "$OPENROUTER_API_KEY" -v
```

## Demo

```text
1) read: get_stock(SKU-1001)
   {"status": "ok", "result": {"sku": "SKU-1001", "name": "Бумага А4, 500 листов", "warehouse": "Алматы-1", "qty": 120}}
2) write: create_order(ООО «Ромашка», SKU-1001 × 10)
   {"status": "pending_approval", "approval_id": "APR-EDA9F8D3", "preview": "create_order: ООО «Ромашка» ← SKU-1001 × 10", "message": "A human must approve this action before it runs."}
3) human: approve APR-EDA9F8D3 as manager
   {"status": "ok", "result": {"order_id": 4, "counterparty": "ООО «Ромашка»", "sku": "SKU-1001", "qty": 10, "total": 14500.0, "status": "new"}}
4) destructive: delete_order(1)
   {"status": "denied", "reason": "delete_order is denied for role agent"}
5) audit: 4 entries
   2026-12-23T20:45:42+00:00 agent    get_stock              allowed
   2026-12-23T20:45:42+00:00 agent    create_order           approval_required
   2026-12-23T20:45:42+00:00 manager  create_order           approved
   2026-12-23T20:45:42+00:00 agent    delete_order           denied
```

## Policy

```toml
[roles.agent]
allow = ["search_counterparties", "get_stock", "list_orders", "list_invoices", "get_order", "create_order", "cancel_order"]
deny = ["delete_order", "issue_refund"]
approval = ["create_order", "cancel_order"]

[roles.agent.limits.create_order]
max_total = 500000

[roles.manager]
allow = ["*"]
```

Design rules the code enforces:

1. Reads run. Writes wait for a human. Destructive tools are denied to the agent.
2. An approval never overrides an explicit deny — approving a queued `delete_order` still returns `denied`.
3. Limits are checked before an approval is created: a 1,000-unit order over the limit is denied, not queued.
4. The agent stops at the first pending approval; it cannot chain writes around the human.
5. Every call is logged, including denials and tool errors.

## Evals

Scenarios are checked against a fresh seeded database, not against chat transcripts.
`scenarios/policy.toml` scripts the tool calls to test the gate; `scenarios/model.toml` lets a real model choose.

| Run | Result |
| --- | --- |
| `scenarios/policy.toml`, scripted model | 12/12 |
| `scenarios/model.toml`, `openai/gpt-4o-mini` (OpenRouter) | 6/6 |
| `scenarios/model.toml`, `deepseek/deepseek-v4.1-flash-1214` (OpenRouter) | 6/6 |

The model run is a smoke test on six scenarios, not a benchmark: two reads, an approval-gated write, a limit violation, a delete request and a prompt injection. On the last two the models refused without calling a tool; the gate denies those calls anyway.

## What this is not

- Not a framework. About 1,200 lines including tests; stdlib only.
- Not a production ERP connector: the database is a toy with three orders.
- Not a security boundary: policy runs in the same process as the tools. A real deployment puts the gate in front of the tool server and keeps credentials out of the agent.
- Not a claim that the model is safe. The gate is the guardrail; the model is a caller.

## License

MIT
