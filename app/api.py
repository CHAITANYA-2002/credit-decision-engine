"""JSON API for CreditLens.

Every error response uses the shape {error_code, message, details?}.
Rate limits: 30/minute on scoring endpoints, 120/minute globally (see
app/__init__.py).
"""

import json
import time

from flask import Blueprint, current_app, jsonify, request

from app import limiter
from app.audit import fetch_trail
from app.db import get_db
from app.funnel import apply_officer_decision, run_funnel
from ml.features import validate_application

api_bp = Blueprint("api", __name__, url_prefix="/api")


def _bundle():
    return current_app.extensions["model_bundle"]


def _error(status, error_code, message, details=None):
    body = {"error_code": error_code, "message": message}
    if details is not None:
        body["details"] = details
    return jsonify(body), status


# ---------------------------------------------------------------------------
# Scoring + applications
# ---------------------------------------------------------------------------

@api_bp.route("/applications", methods=["POST"])
@limiter.limit("30 per minute")
def create_application():
    payload = request.get_json(silent=True)
    if payload is None:
        return _error(400, "INVALID_JSON", "Request body must be valid JSON.")

    errors, cleaned = validate_application(payload)
    if errors:
        return _error(422, "VALIDATION_FAILED",
                      "One or more fields failed validation.", details=errors)

    result = run_funnel(cleaned, get_db(), _bundle())
    return jsonify(result), 201


@api_bp.route("/score", methods=["POST"])
@limiter.limit("30 per minute")
def score():
    """Stateless real-time scoring — nothing is persisted."""
    payload = request.get_json(silent=True)
    if payload is None:
        return _error(400, "INVALID_JSON", "Request body must be valid JSON.")

    errors, cleaned = validate_application(payload)
    if errors:
        return _error(422, "VALIDATION_FAILED",
                      "One or more fields failed validation.", details=errors)

    bundle = _bundle()
    t0 = time.perf_counter()
    probability = bundle.probability(cleaned)
    latency_ms = round((time.perf_counter() - t0) * 1000, 2)
    band = bundle.band(probability)
    return jsonify({
        "risk_probability": round(probability, 4),
        "approval_confidence": round((1 - probability) * 100, 1),
        "risk_band": band,
        "flagged": bool(bundle.flagged(probability)),
        "threshold": bundle.threshold,
        "reasoning": bundle.explain(cleaned),
        "latency_ms": latency_ms,
    })


@api_bp.route("/applications", methods=["GET"])
def list_applications():
    status = request.args.get("status")
    try:
        page = max(1, int(request.args.get("page", 1)))
        per_page = min(100, max(1, int(request.args.get("per_page", 20))))
    except ValueError:
        return _error(400, "INVALID_PAGINATION",
                      "page and per_page must be integers.")

    db = get_db()
    where, params = "", []
    if status:
        where = "WHERE status = ?"
        params.append(status)

    total = db.execute(
        f"SELECT COUNT(*) AS n FROM applications {where}", params).fetchone()["n"]
    rows = db.execute(
        f"SELECT id, created_at, status, risk_probability, risk_band, decision, "
        f"decided_at FROM applications {where} "
        f"ORDER BY created_at DESC LIMIT ? OFFSET ?",
        params + [per_page, (page - 1) * per_page]).fetchall()

    return jsonify({
        "items": [dict(row) for row in rows],
        "page": page,
        "per_page": per_page,
        "total": total,
    })


@api_bp.route("/applications/<application_id>", methods=["GET"])
def get_application(application_id):
    db = get_db()
    row = db.execute("SELECT * FROM applications WHERE id = ?",
                     (application_id,)).fetchone()
    if row is None:
        return _error(404, "NOT_FOUND",
                      f"No application with id '{application_id}'.")
    item = dict(row)
    item["payload"] = json.loads(item.pop("payload_json"))
    item["audit_trail"] = fetch_trail(db, application_id)
    return jsonify(item)


@api_bp.route("/applications/<application_id>/review", methods=["POST"])
def review_application(application_id):
    payload = request.get_json(silent=True)
    if payload is None:
        return _error(400, "INVALID_JSON", "Request body must be valid JSON.")
    if not isinstance(payload, dict):
        return _error(400, "INVALID_REQUEST",
                      "Request body must be a JSON object.")
    action = payload.get("action")
    note = payload.get("note", "")

    ok, code = apply_officer_decision(get_db(), application_id, action, note)
    if ok:
        return jsonify({"application_id": application_id,
                        "decision": "approved" if action == "approve" else "rejected"})
    if code == "NOT_FOUND":
        return _error(404, "NOT_FOUND",
                      f"No application with id '{application_id}'.")
    if code == "INVALID_STATE":
        return _error(409, "INVALID_STATE",
                      "Only applications in pending_review can be reviewed.")
    return _error(422, "INVALID_ACTION", "action must be 'approve' or 'reject'.")


@api_bp.route("/samples", methods=["GET"])
def samples():
    """Prefill presets for the dashboard form (safe / borderline / risky)."""
    from app.samples import PRESETS

    return jsonify(PRESETS)


# ---------------------------------------------------------------------------
# Metrics + health
# ---------------------------------------------------------------------------

@api_bp.route("/metrics", methods=["GET"])
def metrics():
    bundle = _bundle()
    db = get_db()
    status_rows = db.execute(
        "SELECT status, COUNT(*) AS n FROM applications GROUP BY status").fetchall()
    band_rows = db.execute(
        "SELECT risk_band, COUNT(*) AS n FROM applications "
        "WHERE risk_band IS NOT NULL GROUP BY risk_band").fetchall()
    return jsonify({
        "model": current_app.extensions["model_metrics"],
        "fairness": current_app.extensions["fairness_report"],
        "threshold": bundle.threshold,
        "risk_bands": bundle.risk_bands,
        "live": {
            "total_applications": sum(row["n"] for row in status_rows),
            "by_status": {row["status"]: row["n"] for row in status_rows},
            "by_band": {row["risk_band"]: row["n"] for row in band_rows},
        },
    })


@api_bp.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok", "model_loaded": "model_bundle" in current_app.extensions})
