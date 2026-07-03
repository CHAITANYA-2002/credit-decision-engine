from app.db import get_db
from app.funnel import run_funnel
from app.samples import PRESETS


def _bundle(app):
    return app.extensions["model_bundle"]


def _audit_count(conn, application_id):
    return conn.execute(
        "SELECT COUNT(*) AS n FROM audit_log WHERE application_id = ?",
        (application_id,)).fetchone()["n"]


def test_safe_payload_auto_approves(app):
    with app.app_context():
        conn = get_db()
        result = run_funnel(dict(PRESETS["safe"]), conn, _bundle(app))
        assert result["status"] == "auto_approved"
        assert result["decision"] == "auto_approved"
        assert result["risk_band"] in {"LOW", "MEDIUM"}
        assert len(result["reasoning"]) >= 1
        # All four stages ran, one audit row each.
        assert [s["stage"] for s in result["stages"]] == [
            "document_verification", "income_validation",
            "risk_scoring", "officer_review"]
        assert _audit_count(conn, result["application_id"]) == 4


def test_risky_payload_auto_rejects(app):
    with app.app_context():
        conn = get_db()
        result = run_funnel(dict(PRESETS["risky"]), conn, _bundle(app))
        assert result["status"] == "auto_rejected"
        assert result["risk_band"] == "CRITICAL"
        risk_stage = result["stages"][2]
        assert risk_stage["result"] == "FAIL"
        assert risk_stage["reason_code"] == "RISK_CRITICAL"
        assert _audit_count(conn, result["application_id"]) == 4


def test_borderline_payload_lands_in_pending_review(app):
    with app.app_context():
        conn = get_db()
        result = run_funnel(dict(PRESETS["borderline"]), conn, _bundle(app))
        assert result["status"] == "pending_review"
        assert result["decision"] is None
        assert result["risk_band"] == "HIGH"
        risk_stage = result["stages"][2]
        assert risk_stage["result"] == "FLAG"
        assert risk_stage["reason_code"] == "RISK_HIGH_REVIEW"
        assert _audit_count(conn, result["application_id"]) == 4


def test_invalid_payload_fails_stage_one(app):
    with app.app_context():
        conn = get_db()
        bad = dict(PRESETS["safe"])
        del bad["annual_income"]
        bad["age"] = 17  # out of range too
        result = run_funnel(bad, conn, _bundle(app))
        assert result["status"] == "auto_rejected"
        assert len(result["stages"]) == 1
        stage = result["stages"][0]
        assert stage["stage"] == "document_verification"
        assert stage["result"] == "FAIL"
        assert stage["reason_code"] == "DOC_MISSING_FIELD"
        codes = {e["error_code"] for e in stage["detail"]["errors"]}
        assert "DOC_MISSING_FIELD" in codes
        assert "DOC_OUT_OF_RANGE" in codes
        # Only the failed stage wrote an audit row.
        assert _audit_count(conn, result["application_id"]) == 1


def test_income_validation_rejects_unaffordable_emi(app):
    with app.app_context():
        conn = get_db()
        payload = dict(PRESETS["safe"])
        payload["annual_income"] = 240_000       # ₹20k/month
        payload["loan_amount"] = 2_000_000       # EMI far beyond income
        payload["loan_term_months"] = 12
        payload["savings_balance"] = min(payload["savings_balance"], 100_000)
        result = run_funnel(payload, conn, _bundle(app))
        assert result["status"] == "auto_rejected"
        income_stage = result["stages"][1]
        assert income_stage["result"] == "FAIL"
        assert income_stage["reason_code"] == "INC_EMI_UNAFFORDABLE"
        assert _audit_count(conn, result["application_id"]) == 2


def test_officer_review_transitions(app):
    from app.funnel import apply_officer_decision

    with app.app_context():
        conn = get_db()
        result = run_funnel(dict(PRESETS["borderline"]), conn, _bundle(app))
        application_id = result["application_id"]

        ok, code = apply_officer_decision(conn, application_id, "approve", "Verified income docs.")
        assert ok and code is None

        row = conn.execute("SELECT status, decision FROM applications WHERE id = ?",
                           (application_id,)).fetchone()
        assert row["status"] == "approved"
        assert row["decision"] == "approved"
        assert _audit_count(conn, application_id) == 5  # 4 stages + officer action

        # A second review is invalid.
        ok, code = apply_officer_decision(conn, application_id, "reject")
        assert not ok and code == "INVALID_STATE"
