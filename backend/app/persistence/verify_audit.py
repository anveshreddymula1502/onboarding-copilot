"""Verify the hash chain of every workflow's audit trail (audit-access procedure).

    python -m app.persistence.verify_audit            # uses DATABASE_URL
    python -m app.persistence.verify_audit --json

Exit code 0 if every chain verifies, 1 if any is broken or has gaps. Read-only.
"""

import argparse
import asyncio
import json
import sys

from sqlalchemy import func, select

from app.config import get_settings
from app.persistence.audit import verify_chain
from app.persistence.db import Database
from app.persistence.models import AuditEventRow, WorkflowRow


async def verify_all(db: Database) -> dict[str, object]:
    async with db.session() as session:
        rows = (await session.execute(select(WorkflowRow.id, WorkflowRow.ticket_number))).all()
        events = await session.scalar(select(func.count()).select_from(AuditEventRow)) or 0
        broken = []
        for workflow_id, ticket in rows:
            result = await verify_chain(session, workflow_id)
            if not result.ok:
                broken.append(
                    {
                        "ticket": f"ONB-{ticket}",
                        "workflow_id": str(workflow_id),
                        "first_bad_seq": result.first_bad_seq,
                    }
                )
    return {"workflows": len(rows), "audit_events": events, "broken": broken, "ok": not broken}


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    db = Database(get_settings().database_url.get_secret_value())
    try:
        report = await verify_all(db)
    finally:
        await db.dispose()
    if args.json:
        print(json.dumps(report))
    else:
        print(
            f"{report['workflows']} workflows, {report['audit_events']} audit events: "
            f"{'all chains verified' if report['ok'] else 'BROKEN CHAINS FOUND'}"
        )
        for b in report["broken"]:  # type: ignore[attr-defined]
            print(f"  {b['ticket']} ({b['workflow_id']}): first bad event #{b['first_bad_seq']}")
    sys.exit(0 if report["ok"] else 1)


if __name__ == "__main__":
    asyncio.run(main())
