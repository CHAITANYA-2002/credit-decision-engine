import json

from app import create_app
from app.samples import PRESETS


def _post(client, path, payload):
    return client.post(path, data=json.dumps(payload),
                       content_type="application/json")


def test_health(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.get_json()
    assert body["status"] == "ok"
    assert body["model_loaded"] is True


def test_health_reports_model_provenance(client):
    """Health must say WHICH model is serving, not just that one loaded."""
    model = client.get("/api/health").get_json()["model"]
    assert model["model_class"] == "GradientBoostingClassifier"
    assert model["training_seed"] == 42
    assert len(model["model_sha256"]) == 64
    # The whole point of the manifest: these two must agree.
    assert model["trained_with"]["scikit-learn"] == model["running_with"]["scikit-learn"]


def test_score_happy_path(client):
    response = _post(client, "/api/score", PRESETS["safe"])
    assert response.status_code == 200
    body = response.get_json()
    for key in ("risk_probability", "approval_confidence", "risk_band",
                "flagged", "threshold", "reasoning", "latency_ms"):
        assert key in body
    assert 0.0 <= body["risk_probability"] <= 1.0
    assert body["risk_band"] in {"LOW", "MEDIUM", "HIGH", "CRITICAL"}
    assert len(body["reasoning"]) <= 5


def test_score_is_stateless(client):
    _post(client, "/api/score", PRESETS["safe"])
    listing = client.get("/api/applications").get_json()
    assert listing["total"] == 0


def test_application_happy_path(client):
    response = _post(client, "/api/applications", PRESETS["safe"])
    assert response.status_code == 201
    body = response.get_json()
    assert body["status"] == "auto_approved"
    application_id = body["application_id"]

    listing = client.get("/api/applications").get_json()
    assert listing["total"] == 1
    assert listing["items"][0]["id"] == application_id

    detail = client.get(f"/api/applications/{application_id}")
    assert detail.status_code == 200
    detail_body = detail.get_json()
    assert detail_body["status"] == "auto_approved"
    assert len(detail_body["audit_trail"]) == 4
    assert detail_body["payload"]["age"] == PRESETS["safe"]["age"]


def test_list_filters_by_status(client):
    _post(client, "/api/applications", PRESETS["safe"])
    _post(client, "/api/applications", PRESETS["borderline"])
    pending = client.get("/api/applications?status=pending_review").get_json()
    assert pending["total"] == 1
    assert pending["items"][0]["status"] == "pending_review"


def test_validation_error_422(client):
    bad = dict(PRESETS["safe"])
    bad["age"] = 17
    response = _post(client, "/api/applications", bad)
    assert response.status_code == 422
    body = response.get_json()
    assert body["error_code"] == "VALIDATION_FAILED"
    assert any(d["field"] == "age" and d["error_code"] == "DOC_OUT_OF_RANGE"
               for d in body["details"])


def test_invalid_json_400(client):
    response = client.post("/api/score", data="not json",
                           content_type="application/json")
    assert response.status_code == 400
    assert response.get_json()["error_code"] == "INVALID_JSON"


def test_unknown_id_404(client):
    response = client.get("/api/applications/doesnotexist")
    assert response.status_code == 404
    assert response.get_json()["error_code"] == "NOT_FOUND"


def test_review_flow(client):
    created = _post(client, "/api/applications", PRESETS["borderline"]).get_json()
    application_id = created["application_id"]
    assert created["status"] == "pending_review"

    # Reviewing an auto-approved application is rejected with 409.
    approved = _post(client, "/api/applications", PRESETS["safe"]).get_json()
    blocked = _post(client, f"/api/applications/{approved['application_id']}/review",
                    {"action": "approve"})
    assert blocked.status_code == 409
    assert blocked.get_json()["error_code"] == "INVALID_STATE"

    # Invalid action.
    invalid = _post(client, f"/api/applications/{application_id}/review",
                    {"action": "escalate"})
    assert invalid.status_code == 422
    assert invalid.get_json()["error_code"] == "INVALID_ACTION"

    # Valid review.
    response = _post(client, f"/api/applications/{application_id}/review",
                     {"action": "approve", "note": "Docs verified manually."})
    assert response.status_code == 200
    assert response.get_json()["decision"] == "approved"

    # Second review now hits INVALID_STATE.
    again = _post(client, f"/api/applications/{application_id}/review",
                  {"action": "reject"})
    assert again.status_code == 409

    # Unknown id.
    missing = _post(client, "/api/applications/nope/review", {"action": "approve"})
    assert missing.status_code == 404


def test_review_rejects_non_object_json(client):
    created = _post(client, "/api/applications", PRESETS["borderline"]).get_json()
    response = _post(
        client,
        f"/api/applications/{created['application_id']}/review",
        ["approve"],
    )
    assert response.status_code == 400
    assert response.get_json()["error_code"] == "INVALID_REQUEST"


def test_metrics_endpoint(client):
    response = client.get("/api/metrics")
    assert response.status_code == 200
    body = response.get_json()
    assert body["model"]["gradient_boosting"]["precision"] >= 0.87
    assert body["model"]["business_simulation"]["simulated_default_reduction_pct"] >= 20
    assert set(body["fairness"]["bands"].keys()) == {"low", "mid", "high"}
    assert "by_status" in body["live"]


def test_samples_endpoint(client):
    body = client.get("/api/samples").get_json()
    assert set(body.keys()) == {"safe", "borderline", "risky"}


def test_rate_limit_enforced(tmp_path):
    """Scoring endpoints are limited to 30/minute and return RATE_LIMITED."""
    # RATELIMIT_ENABLED must be explicit: the module-level Limiter keeps the
    # flag from the most recent init_app, and other fixtures disable it.
    app = create_app({
        "DATABASE_PATH": str(tmp_path / "ratelimit.db"),
        "SEED_DEMO_DATA": False,
        "RATELIMIT_ENABLED": True,
        "TESTING": True,
    })
    client = app.test_client()
    statuses = []
    for _ in range(31):
        # Invalid JSON keeps each request cheap; the limiter counts it anyway.
        response = client.post("/api/score", data="x", content_type="application/json")
        statuses.append(response.status_code)
    assert statuses[:30] == [400] * 30
    assert statuses[30] == 429
    body_429 = client.post("/api/score", data="x",
                           content_type="application/json").get_json()
    assert body_429["error_code"] == "RATE_LIMITED"


def test_demo_seeding_populates_the_queue(tmp_path):
    """The seeded demo data is what every deployment shows on first load."""
    from app import create_app

    app = create_app({
        "DATABASE_PATH": str(tmp_path / "seeded.db"),
        "SEED_DEMO_DATA": True,
        "RATELIMIT_ENABLED": False,
        "TESTING": True,
    })
    client = app.test_client()
    body = client.get("/api/applications").get_json()
    assert body["total"] > 0
    assert {row["status"] for row in body["items"]} <= {
        "auto_approved", "auto_rejected", "pending_review", "approved", "rejected",
    }


def test_demo_seeding_is_idempotent(tmp_path):
    """Restarting the container must not duplicate the demo queue."""
    from app import create_app

    config = {
        "DATABASE_PATH": str(tmp_path / "twice.db"),
        "SEED_DEMO_DATA": True,
        "RATELIMIT_ENABLED": False,
        "TESTING": True,
    }
    first = create_app(dict(config)).test_client().get("/api/applications").get_json()["total"]
    second = create_app(dict(config)).test_client().get("/api/applications").get_json()["total"]
    assert first == second
