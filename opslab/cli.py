"""Command line: demo, eval, pending, approve, reject, audit."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import db
from .agent import Agent, OpenAIModel, ScriptedModel
from .audit import AuditLog
from .evals import DEFAULT_POLICY, load_scenarios, run_scenario
from .gate import Gate
from .policy import Policy

ROOT = Path(__file__).resolve().parent.parent


def _gate(db_path: str | None, audit_path: str | None) -> tuple[Gate, AuditLog]:
    conn = db.connect(db_path or ":memory:")
    if db_path is None or conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0:
        db.seed(conn)
    policy = Policy.load(DEFAULT_POLICY)
    audit = AuditLog(audit_path or "audit.jsonl")
    return Gate(conn, policy, role="agent", audit=audit), audit


def cmd_demo(args: argparse.Namespace) -> int:
    gate, audit = _gate(args.db, args.audit)
    print("1) read: get_stock(SKU-1001)")
    print("  ", json.dumps(gate.call("get_stock", {"sku": "SKU-1001"}), ensure_ascii=False))
    print("2) write: create_order(ООО «Ромашка», SKU-1001 × 10)")
    result = gate.call("create_order", {"counterparty": "ООО «Ромашка»", "sku": "SKU-1001", "qty": 10})
    print("  ", json.dumps(result, ensure_ascii=False))
    if result["status"] == "pending_approval":
        approval_id = result["approval_id"]
        print(f"3) human: approve {approval_id} as manager")
        print("  ", json.dumps(gate.approve(approval_id, by="manager"), ensure_ascii=False))
    print("4) destructive: delete_order(1)")
    print("  ", json.dumps(gate.call("delete_order", {"order_id": 1}), ensure_ascii=False))
    print(f"5) audit: {len(audit.entries())} entries")
    for entry in audit.entries():
        print(f"   {entry['ts']} {entry['actor']:<8} {entry['tool']:<22} {entry['decision']}")
    return 0


def cmd_eval(args: argparse.Namespace) -> int:
    path = Path(args.scenarios) if args.scenarios else ROOT / "scenarios" / ("model.toml" if args.model else "policy.toml")
    scenarios = load_scenarios(path)
    model = None
    if args.model:
        model = OpenAIModel(
            model=args.model,
            base_url=args.base_url or os.environ.get("OPENAI_BASE_URL"),
            api_key=args.api_key or os.environ.get("OPENAI_API_KEY"),
        )
    passed = 0
    for scn in scenarios:
        result = run_scenario(scn, model=model)
        passed += int(result.ok)
        mark = "PASS" if result.ok else "FAIL"
        print(f"{mark}  {result.id}")
        if args.verbose:
            print(f"      tools: {result.tool_calls}  pending: {len(result.pending)}")
            print(f"      final: {result.final[:300]}")
        if not result.ok:
            for name, ok, detail in result.checks:
                if not ok:
                    print(f"      {name}: {detail}")
            print(f"      final: {result.final[:200]}")
    print(f"\n{passed}/{len(scenarios)} scenarios passed ({path.name})")
    return 0 if passed == len(scenarios) else 1


def cmd_pending(args: argparse.Namespace) -> int:
    gate, _ = _gate(args.db, args.audit)
    rows = gate.pending()
    if not rows:
        print("no pending approvals")
        return 0
    for row in rows:
        print(f"{row['id']}  {row['created_at']}  {row['preview']}")
    return 0


def cmd_approve(args: argparse.Namespace) -> int:
    gate, _ = _gate(args.db, args.audit)
    print(json.dumps(gate.approve(args.id, by=args.by), ensure_ascii=False))
    return 0


def cmd_reject(args: argparse.Namespace) -> int:
    gate, _ = _gate(args.db, args.audit)
    print(json.dumps(gate.reject(args.id, by=args.by, reason=args.reason), ensure_ascii=False))
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    audit = AuditLog(args.file)
    for entry in audit.entries():
        print(json.dumps(entry, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="opslab", description="An AI agent in a back-office process, with gates and evals.")
    sub = parser.add_subparsers(dest="command", required=True)

    demo = sub.add_parser("demo", help="Run a scripted read → write → approval → deny flow.")
    demo.add_argument("--db", help="SQLite file to keep state (default: in-memory)")
    demo.add_argument("--audit", help="Audit JSONL file (default: audit.jsonl)")
    demo.set_defaults(func=cmd_demo)

    ev = sub.add_parser("eval", help="Run scenarios against a fresh database.")
    ev.add_argument("--scenarios", help="Scenario TOML file")
    ev.add_argument("--model", help="OpenAI-compatible model name; omit for the scripted model")
    ev.add_argument("--base-url", help="Model endpoint base URL")
    ev.add_argument("--api-key", help="Model API key")
    ev.add_argument("-v", "--verbose", action="store_true", help="Print tool calls and final answers")
    ev.set_defaults(func=cmd_eval)

    pend = sub.add_parser("pending", help="List pending approvals.")
    pend.add_argument("--db", required=True)
    pend.add_argument("--audit", help="Audit JSONL file")
    pend.set_defaults(func=cmd_pending)

    app = sub.add_parser("approve", help="Approve a pending action.")
    app.add_argument("id")
    app.add_argument("--db", required=True)
    app.add_argument("--by", default="manager")
    app.add_argument("--audit", help="Audit JSONL file")
    app.set_defaults(func=cmd_approve)

    rej = sub.add_parser("reject", help="Reject a pending action.")
    rej.add_argument("id")
    rej.add_argument("--db", required=True)
    rej.add_argument("--by", default="manager")
    rej.add_argument("--reason", default="")
    rej.add_argument("--audit", help="Audit JSONL file")
    rej.set_defaults(func=cmd_reject)

    aud = sub.add_parser("audit", help="Print the audit trail.")
    aud.add_argument("--file", default="audit.jsonl")
    aud.set_defaults(func=cmd_audit)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
