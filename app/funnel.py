"""Multi-stage eligibility funnel.

Stages (each writes exactly one audit row):
    1. document_verification  — schema/type/range checks (ml/features.py)
    2. income_validation      — DTI + affordability rules (12% annual EMI)
    3. risk_scoring           — model probability, risk band, threshold
    4. officer_review         — human decision for flagged applications

Status flow:
    received -> docs_verified -> income_validated -> scored
        -> auto_approved | auto_rejected | pending_review
    pending_review -> approved | rejected   (officer action)
"""

import json
import uuid
from datetime import datetime, timezone

from app.audit import write_audit
from ml.features import validate_application

PASS, FAIL, FLAG = "PASS", "FAIL", "FLAG"

ANNUAL_INTEREST_RATE = 0.12
MAX_DTI = 0.65
MAX_EMI_BURDEN = 0.60
MAX_TOTAL_BURDEN = 0.65


def _now():
    return datetime.now(timezone.utc).isoformat()


def monthly_emi(principal, annual_rate, term_months):
    """Standard EMI formula: P * r * (1+r)^n / ((1+r)^n - 1)."""
    r = annual_rate / 12.0
    factor = (1 + r) ** term_months
    return principal * r * factor / (factor - 1)


# ---------------------------------------------------------------------------
# Stages
# ---------------------------------------------------------------------------

def stage_document_verification(payload):
    errors, cleaned = validate_application(payload)
    if errors:
        # Lead with the most severe class of problem for the headline code.
        missing = [e for e in errors if e["error_code"] == "DOC_MISSING_FIELD"]
        headline = "DOC_MISSING_FIELD" if missing else errors[0]["error_code"]
        return FAIL, headline, {"errors": errors}, None
    return PASS, "DOC_OK", {"fields_validated": len(cleaned)}, cleaned


def stage_income_validation(application):
    monthly_income = application["annual_income"] / 12.0
    dti = application["debt_to_income_ratio"]
    existing_burden = application["existing_emi_burden"]

    if dti > MAX_DTI:
        return FAIL, "INC_DTI_EXCEEDED", {
            "debt_to_income_ratio": dti, "limit": MAX_DTI}
    if existing_burden > MAX_EMI_BURDEN:
        return FAIL, "INC_EMI_UNAFFORDABLE", {
            "existing_emi_burden": existing_burden, "limit": MAX_EMI_BURDEN}

    new_emi = monthly_emi(application["loan_amount"], ANNUAL_INTEREST_RATE,
                          application["loan_term_months"])
    total_burden = existing_burden + new_emi / monthly_income
    if total_burden > MAX_TOTAL_BURDEN:
        return FAIL, "INC_EMI_UNAFFORDABLE", {
            "proposed_emi": round(new_emi, 2),
            "total_burden": round(total_burden, 4),
            "limit": MAX_TOTAL_BURDEN,
        }
    return PASS, "INC_OK", {
        "proposed_emi": round(new_emi, 2),
        "total_burden": round(total_burden, 4),
    }


def stage_risk_scoring(application, bundle):
    probability = bundle.probability(application)
    band = bundle.band(probability)
    detail = {
        "probability": round(probability, 4),
        "risk_band": band,
        "threshold": bundle.threshold,
    }
    if band == "CRITICAL":
        return FAIL, "RISK_CRITICAL", detail, probability, band
    if band == "HIGH":
        return FLAG, "RISK_HIGH_REVIEW", detail, probability, band
    return PASS, "RISK_ACCEPTABLE", detail, probability, band


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def run_funnel(payload, conn, bundle):
    """Run one application through the funnel, persisting every transition.

    Returns a result dict mirroring what the API responds with.
    """
    application_id = uuid.uuid4().hex[:12]
    created_at = _now()
    conn.execute(
        "INSERT INTO applications (id, created_at, payload_json, status) "
        "VALUES (?, ?, ?, ?)",
        (application_id, created_at, json.dumps(payload, default=str), "received"),
    )

    stages = []

    # Stage 1 — document verification
    result, code, detail, cleaned = stage_document_verification(payload)
    write_audit(conn, application_id, "document_verification", result, code, detail)
    stages.append({"stage": "document_verification", "result": result,
                   "reason_code": code, "detail": detail})
    if result == FAIL:
        conn.execute(
            "UPDATE applications SET status = ?, decision = ?, decided_at = ? "
            "WHERE id = ?",
            ("auto_rejected", "auto_rejected", _now(), application_id))
        conn.commit()
        return {"application_id": application_id, "status": "auto_rejected",
                "decision": "auto_rejected", "stages": stages,
                "risk_probability": None, "risk_band": None, "reasoning": []}

    conn.execute("UPDATE applications SET status = ?, payload_json = ? WHERE id = ?",
                 ("docs_verified", json.dumps(cleaned), application_id))

    # Stage 2 — income validation
    result, code, detail = stage_income_validation(cleaned)
    write_audit(conn, application_id, "income_validation", result, code, detail)
    stages.append({"stage": "income_validation", "result": result,
                   "reason_code": code, "detail": detail})
    if result == FAIL:
        conn.execute(
            "UPDATE applications SET status = ?, decision = ?, decided_at = ? "
            "WHERE id = ?",
            ("auto_rejected", "auto_rejected", _now(), application_id))
        conn.commit()
        return {"application_id": application_id, "status": "auto_rejected",
                "decision": "auto_rejected", "stages": stages,
                "risk_probability": None, "risk_band": None, "reasoning": []}

    conn.execute("UPDATE applications SET status = ? WHERE id = ?",
                 ("income_validated", application_id))

    # Stage 3 — risk scoring
    result, code, detail, probability, band = stage_risk_scoring(cleaned, bundle)
    write_audit(conn, application_id, "risk_scoring", result, code, detail)
    stages.append({"stage": "risk_scoring", "result": result,
                   "reason_code": code, "detail": detail})
    conn.execute(
        "UPDATE applications SET status = ?, risk_probability = ?, risk_band = ? "
        "WHERE id = ?",
        ("scored", probability, band, application_id))

    reasoning = bundle.explain(cleaned)

    # Stage 4 routing
    if result == FAIL:  # CRITICAL band
        status, decision = "auto_rejected", "auto_rejected"
        write_audit(conn, application_id, "officer_review", "PASS",
                    "REVIEW_NOT_REQUIRED",
                    {"note": "Auto-rejected in risk scoring; no review needed."})
        stages.append({"stage": "officer_review", "result": "PASS",
                       "reason_code": "REVIEW_NOT_REQUIRED",
                       "detail": {"note": "Auto-rejected; no review needed."}})
        conn.execute(
            "UPDATE applications SET status = ?, decision = ?, decided_at = ? "
            "WHERE id = ?", (status, decision, _now(), application_id))
    elif result == FLAG:  # HIGH band -> officer queue
        status, decision = "pending_review", None
        write_audit(conn, application_id, "officer_review", FLAG,
                    "REVIEW_PENDING",
                    {"note": "HIGH risk band — queued for loan-officer review."})
        stages.append({"stage": "officer_review", "result": FLAG,
                       "reason_code": "REVIEW_PENDING",
                       "detail": {"note": "Queued for loan-officer review."}})
        conn.execute("UPDATE applications SET status = ? WHERE id = ?",
                     (status, application_id))
    else:  # LOW / MEDIUM -> auto approve
        status, decision = "auto_approved", "auto_approved"
        write_audit(conn, application_id, "officer_review", PASS,
                    "REVIEW_NOT_REQUIRED",
                    {"note": "Auto-approved below review threshold."})
        stages.append({"stage": "officer_review", "result": PASS,
                       "reason_code": "REVIEW_NOT_REQUIRED",
                       "detail": {"note": "Auto-approved below review threshold."}})
        conn.execute(
            "UPDATE applications SET status = ?, decision = ?, decided_at = ? "
            "WHERE id = ?", (status, decision, _now(), application_id))

    conn.commit()
    return {
        "application_id": application_id,
        "status": status,
        "decision": decision,
        "stages": stages,
        "risk_probability": round(probability, 4),
        "risk_band": band,
        "approval_confidence": round((1 - probability) * 100, 1),
        "reasoning": reasoning,
    }


def apply_officer_decision(conn, application_id, action, note=""):
    """Officer approves/rejects a pending_review application.

    Returns (ok, error_code). Callers translate error codes to HTTP responses.
    """
    row = conn.execute("SELECT status FROM applications WHERE id = ?",
                       (application_id,)).fetchone()
    if row is None:
        return False, "NOT_FOUND"
    if row["status"] != "pending_review":
        return False, "INVALID_STATE"
    if action not in ("approve", "reject"):
        return False, "INVALID_ACTION"

    decision = "approved" if action == "approve" else "rejected"
    write_audit(conn, application_id, "officer_review",
                PASS if action == "approve" else FAIL,
                "REVIEW_APPROVED" if action == "approve" else "REVIEW_REJECTED",
                {"note": note or "", "actor": "loan_officer"})
    conn.execute(
        "UPDATE applications SET status = ?, decision = ?, decided_at = ? "
        "WHERE id = ?", (decision, decision, _now(), application_id))
    conn.commit()
    return True, None
