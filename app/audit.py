"""Append-only audit log for the eligibility funnel.

Every stage transition writes exactly one row. Rows are never updated or
deleted — the trail is the authoritative record of how a decision was made.
"""

import json
from datetime import datetime, timezone


def _now():
    return datetime.now(timezone.utc).isoformat()


def write_audit(conn, application_id, stage, result, reason_code, detail=None):
    """Append one audit row. `detail` is any JSON-serializable dict."""
    conn.execute(
        "INSERT INTO audit_log (application_id, stage, result, reason_code, "
        "detail_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (
            application_id,
            stage,
            result,
            reason_code,
            json.dumps(detail or {}),
            _now(),
        ),
    )


def fetch_trail(conn, application_id):
    """Full audit trail for one application, oldest first."""
    rows = conn.execute(
        "SELECT stage, result, reason_code, detail_json, created_at "
        "FROM audit_log WHERE application_id = ? ORDER BY id",
        (application_id,),
    ).fetchall()
    return [
        {
            "stage": row["stage"],
            "result": row["result"],
            "reason_code": row["reason_code"],
            "detail": json.loads(row["detail_json"]),
            "created_at": row["created_at"],
        }
        for row in rows
    ]
