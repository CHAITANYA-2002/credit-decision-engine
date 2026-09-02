"""CreditLens Flask application factory.

The model bundle (pipeline + threshold + baselines) and the offline metrics
reports are loaded exactly once here, at startup — never per request.
"""

import json
import os
import sys

from flask import Flask, jsonify, render_template
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

limiter = Limiter(
    key_func=get_remote_address,
    default_limits=["120 per minute"],
    storage_uri="memory://",
)


def create_app(config=None):
    app = Flask(__name__)
    app.config["DATABASE_PATH"] = os.environ.get("DATABASE_PATH", "creditlens.db")
    app.config["SEED_DEMO_DATA"] = True
    app.config["JSON_SORT_KEYS"] = False
    if config:
        app.config.update(config)

    # --- load model + reports once ---------------------------------------
    # A bad artifact set must not take the process down: the container would
    # crash-loop with the reason buried in logs nobody reads. Instead the app
    # boots, /api/health reports "degraded" with the exact cause, and every
    # scoring endpoint returns 503 until it is fixed.
    from ml.explain import ModelBundle, resolve_artifact_dir
    from ml.provenance import ArtifactError

    artifacts = app.config.get("ARTIFACT_DIR") or resolve_artifact_dir()
    app.config["ARTIFACT_DIR"] = artifacts
    app.extensions["model_error"] = None
    try:
        app.extensions["model_bundle"] = ModelBundle(artifacts)
        with open(os.path.join(artifacts, "metrics.json")) as fh:
            app.extensions["model_metrics"] = json.load(fh)
        with open(os.path.join(artifacts, "fairness_report.json")) as fh:
            app.extensions["fairness_report"] = json.load(fh)
    except (ArtifactError, OSError, json.JSONDecodeError) as error:
        if app.config.get("FAIL_FAST_ON_ARTIFACT_ERROR"):
            raise
        app.extensions["model_error"] = f"{type(error).__name__}: {error}"
        app.extensions["model_metrics"] = None
        app.extensions["fairness_report"] = None
        print(f"[creditlens] model unavailable — serving in degraded mode\n{error}",
              file=sys.stderr)

    # --- database ----------------------------------------------------------
    from app import db as db_module

    db_module.init_app(app)

    # --- rate limiting -------------------------------------------------------
    limiter.init_app(app)

    # --- blueprints ----------------------------------------------------------
    from app.api import api_bp

    app.register_blueprint(api_bp)

    @app.route("/")
    def index():
        return render_template("index.html")

    # --- consistent JSON errors ----------------------------------------------
    def _json_error(status, error_code, message):
        response = jsonify({"error_code": error_code, "message": message})
        response.status_code = status
        return response

    @app.errorhandler(400)
    def bad_request(error):
        return _json_error(400, "BAD_REQUEST", str(getattr(error, "description", error)))

    @app.errorhandler(404)
    def not_found(error):
        return _json_error(404, "NOT_FOUND", "The requested resource does not exist.")

    @app.errorhandler(405)
    def method_not_allowed(error):
        return _json_error(405, "METHOD_NOT_ALLOWED", "Method not allowed for this endpoint.")

    @app.errorhandler(422)
    def unprocessable(error):
        return _json_error(422, "VALIDATION_FAILED", str(getattr(error, "description", error)))

    @app.errorhandler(429)
    def rate_limited(error):
        return _json_error(429, "RATE_LIMITED",
                           f"Rate limit exceeded: {getattr(error, 'description', '')}.")

    @app.errorhandler(500)
    def server_error(error):
        return _json_error(500, "INTERNAL_ERROR", "An unexpected error occurred.")

    # --- demo seed data ---------------------------------------------------------
    if app.config["SEED_DEMO_DATA"]:
        from app.samples import seed_demo_applications

        with app.app_context():
            seed_demo_applications(app)

    return app
