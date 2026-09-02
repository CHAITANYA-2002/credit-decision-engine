"""Artifact governance: the model must refuse to serve when it cannot be trusted.

Every test here corresponds to a way a deployed model can be silently wrong:
a runtime that cannot load the pickle, a corrupted artifact, or a feature schema
that drifted away from the trained one. In each case the requirement is the
same - fail loudly, before serving, with a message that names the fix.
"""

import json
import os
import shutil

import pytest

from app import create_app
from ml import provenance
from ml.explain import DEFAULT_ARTIFACT_DIR, ModelBundle
from ml.features import FEATURE_ORDER


@pytest.fixture()
def artifacts(tmp_path):
    """A writable copy of the real artifact set, safe to corrupt."""
    target = tmp_path / "artifacts"
    shutil.copytree(DEFAULT_ARTIFACT_DIR, target)
    return str(target)


def _manifest(artifact_dir):
    with open(os.path.join(artifact_dir, provenance.MANIFEST_NAME)) as fh:
        return json.load(fh)


def _rewrite(artifact_dir, manifest):
    provenance.write_manifest(artifact_dir, manifest)


# ---------------------------------------------------------------------------
# The committed artifacts are self-consistent
# ---------------------------------------------------------------------------

def test_committed_artifacts_verify():
    manifest = provenance.verify(DEFAULT_ARTIFACT_DIR, FEATURE_ORDER)
    assert manifest["schema_version"] == 1
    assert manifest["model_class"] == "GradientBoostingClassifier"
    assert manifest["feature_order"] == FEATURE_ORDER


def test_checksums_ignore_line_ending_rewrites(tmp_path):
    """git rewrites CRLF on checkout; the hash must not care.

    CI caught this the first time the manifest shipped: the four JSON artifacts
    hashed differently on Linux than on Windows, while model.joblib (binary)
    did not.
    """
    lf = tmp_path / "a.json"
    crlf = tmp_path / "b.json"
    body = '{\n  "threshold": 0.6\n}\n'
    lf.write_bytes(body.encode())
    crlf.write_bytes(body.replace("\n", "\r\n").encode())

    assert lf.read_bytes() != crlf.read_bytes()  # genuinely different on disk
    assert provenance.sha256_file(str(lf)) == provenance.sha256_file(str(crlf))
    assert provenance.artifact_size(str(lf)) == provenance.artifact_size(str(crlf))


def test_binary_artifacts_are_hashed_byte_for_byte(tmp_path):
    """Normalisation must never touch a pickle - it would corrupt the check."""
    import hashlib

    raw = tmp_path / "model.joblib"
    payload = b"\x80\x04\r\n\x95binary"
    raw.write_bytes(payload)
    assert provenance.sha256_file(str(raw)) == hashlib.sha256(payload).hexdigest()
    assert provenance.artifact_size(str(raw)) == len(payload)


def test_manifest_covers_every_artifact():
    manifest = _manifest(DEFAULT_ARTIFACT_DIR)
    assert set(manifest["artifacts"]) == set(provenance.ARTIFACT_FILES)
    for name, entry in manifest["artifacts"].items():
        path = os.path.join(DEFAULT_ARTIFACT_DIR, name)
        assert entry["sha256"] == provenance.sha256_file(path)
        assert entry["bytes"] == provenance.artifact_size(path)


def test_recorded_training_version_matches_the_pickle():
    """The manifest must not claim a version the model was not trained with."""
    manifest = _manifest(DEFAULT_ARTIFACT_DIR)
    stamped = provenance.pickled_sklearn_version(
        os.path.join(DEFAULT_ARTIFACT_DIR, "model.joblib")
    )
    assert stamped is not None, "the pickle carries no _sklearn_version stamp"
    assert manifest["versions"]["scikit-learn"] == stamped


def test_the_pinned_runtime_loads_the_model_without_a_version_warning():
    """The property that actually matters: this environment can load this pickle.

    ModelBundle escalates InconsistentVersionWarning to an error, so a clean
    construction is proof that the recorded version is the real one.
    """
    assert ModelBundle(DEFAULT_ARTIFACT_DIR).pipeline is not None


# ---------------------------------------------------------------------------
# Compatibility
# ---------------------------------------------------------------------------

def test_version_skew_is_refused_with_an_actionable_message(artifacts):
    manifest = _manifest(artifacts)
    manifest["versions"]["scikit-learn"] = "0.24.2"
    _rewrite(artifacts, manifest)

    with pytest.raises(provenance.ArtifactCompatibilityError) as excinfo:
        provenance.verify(artifacts, FEATURE_ORDER)

    message = str(excinfo.value)
    assert "0.24.2" in message
    assert "pip install -r requirements.txt" in message
    assert "ml/train.py" in message


def test_patch_level_differences_are_tolerated(artifacts):
    """Pickles survive patch releases; only MAJOR.MINOR is enforced."""
    manifest = _manifest(artifacts)
    installed = provenance.runtime_versions()["scikit-learn"]
    major_minor = ".".join(installed.split(".")[:2])
    manifest["versions"]["scikit-learn"] = f"{major_minor}.99"
    _rewrite(artifacts, manifest)

    assert provenance.verify(artifacts, FEATURE_ORDER)


def test_model_bundle_refuses_to_load_on_skew(artifacts):
    manifest = _manifest(artifacts)
    manifest["versions"]["scikit-learn"] = "0.24.2"
    _rewrite(artifacts, manifest)

    with pytest.raises(provenance.ArtifactCompatibilityError):
        ModelBundle(artifacts)


# ---------------------------------------------------------------------------
# Integrity
# ---------------------------------------------------------------------------

def test_tampered_artifact_is_detected(artifacts):
    path = os.path.join(artifacts, "threshold.json")
    with open(path) as fh:
        config = json.load(fh)
    config["threshold"] = 0.01  # would approve almost everything
    with open(path, "w") as fh:
        json.dump(config, fh)

    with pytest.raises(provenance.ArtifactIntegrityError) as excinfo:
        provenance.verify(artifacts, FEATURE_ORDER)
    assert "threshold.json" in str(excinfo.value)


def test_truncated_model_is_detected(artifacts):
    with open(os.path.join(artifacts, "model.joblib"), "wb") as fh:
        fh.write(b"not a model")

    with pytest.raises(provenance.ArtifactIntegrityError) as excinfo:
        provenance.verify(artifacts, FEATURE_ORDER)
    assert "model.joblib" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Feature contract
# ---------------------------------------------------------------------------

def test_added_feature_is_refused(artifacts):
    with pytest.raises(provenance.FeatureContractError) as excinfo:
        provenance.verify(artifacts, [*FEATURE_ORDER, "credit_score_v2"])
    assert "credit_score_v2" in str(excinfo.value)


def test_removed_feature_is_refused(artifacts):
    with pytest.raises(provenance.FeatureContractError) as excinfo:
        provenance.verify(artifacts, FEATURE_ORDER[:-1])
    assert FEATURE_ORDER[-1] in str(excinfo.value)


def test_reordered_features_are_refused(artifacts):
    """Same names, wrong order - the model would get shuffled columns."""
    reordered = [FEATURE_ORDER[1], FEATURE_ORDER[0], *FEATURE_ORDER[2:]]
    with pytest.raises(provenance.FeatureContractError) as excinfo:
        provenance.verify(artifacts, reordered)
    assert "order" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Missing pieces and the escape hatch
# ---------------------------------------------------------------------------

def test_missing_manifest_is_refused(artifacts):
    os.remove(os.path.join(artifacts, provenance.MANIFEST_NAME))
    with pytest.raises(provenance.ArtifactMissingError) as excinfo:
        provenance.verify(artifacts, FEATURE_ORDER)
    assert "ml/train.py" in str(excinfo.value)


def test_incomplete_artifact_set_is_refused(artifacts):
    os.remove(os.path.join(artifacts, "feature_baselines.json"))
    with pytest.raises(provenance.ArtifactMissingError) as excinfo:
        provenance.verify(artifacts, FEATURE_ORDER)
    assert "feature_baselines.json" in str(excinfo.value)


def test_corrupt_manifest_is_refused(artifacts):
    with open(os.path.join(artifacts, provenance.MANIFEST_NAME), "w") as fh:
        fh.write("{not json")
    with pytest.raises(provenance.ArtifactMissingError):
        provenance.verify(artifacts, FEATURE_ORDER)


def test_escape_hatch_bypasses_strict_checks(artifacts, monkeypatch):
    manifest = _manifest(artifacts)
    manifest["versions"]["scikit-learn"] = "0.24.2"
    _rewrite(artifacts, manifest)

    monkeypatch.setenv(provenance.SKIP_ENV_VAR, "1")
    assert provenance.verify(artifacts, FEATURE_ORDER)  # no raise


# ---------------------------------------------------------------------------
# The app degrades instead of crash-looping
# ---------------------------------------------------------------------------

def _broken_app(artifacts, tmp_path, **config):
    manifest = _manifest(artifacts)
    manifest["versions"]["scikit-learn"] = "0.24.2"
    _rewrite(artifacts, manifest)
    return create_app({
        "DATABASE_PATH": str(tmp_path / "degraded.db"),
        "SEED_DEMO_DATA": False,
        "RATELIMIT_ENABLED": False,
        "TESTING": True,
        "ARTIFACT_DIR": artifacts,
        **config,
    })


def test_app_boots_when_artifacts_are_unusable(artifacts, tmp_path):
    app = _broken_app(artifacts, tmp_path)
    assert app.extensions["model_error"]
    assert "scikit-learn" in app.extensions["model_error"]


def test_health_reports_degraded_with_a_remedy(artifacts, tmp_path):
    client = _broken_app(artifacts, tmp_path).test_client()
    response = client.get("/api/health")
    assert response.status_code == 503
    body = response.get_json()
    assert body["status"] == "degraded"
    assert body["model_loaded"] is False
    assert "requirements.txt" in body["remedy"]


@pytest.mark.parametrize("method,path", [
    ("post", "/api/score"),
    ("post", "/api/applications"),
    ("get", "/api/metrics"),
])
def test_scoring_endpoints_return_503_when_degraded(artifacts, tmp_path, method, path):
    client = _broken_app(artifacts, tmp_path).test_client()
    response = getattr(client, method)(path, json={})
    assert response.status_code == 503
    assert response.get_json()["error_code"] == "MODEL_UNAVAILABLE"


def test_fail_fast_mode_raises_instead_of_degrading(artifacts, tmp_path):
    """Deployments that prefer a crash-loop to a degraded instance can opt in."""
    with pytest.raises(provenance.ArtifactCompatibilityError):
        _broken_app(artifacts, tmp_path, FAIL_FAST_ON_ARTIFACT_ERROR=True)


def test_non_scoring_endpoints_still_work_when_degraded(artifacts, tmp_path):
    client = _broken_app(artifacts, tmp_path).test_client()
    assert client.get("/api/samples").status_code == 200
    assert client.get("/api/applications").status_code == 200
