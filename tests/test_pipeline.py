import json
import os

import pandas as pd

from ml.explain import ARTIFACT_DIR, ModelBundle
from ml.features import FEATURE_ORDER

EXPECTED_ARTIFACTS = [
    "model.joblib",
    "threshold.json",
    "metrics.json",
    "fairness_report.json",
    "feature_baselines.json",
]


def test_artifacts_exist():
    for name in EXPECTED_ARTIFACTS:
        assert os.path.exists(os.path.join(ARTIFACT_DIR, name)), f"missing {name}"


def test_test_set_precision_meets_claim():
    with open(os.path.join(ARTIFACT_DIR, "metrics.json")) as fh:
        metrics = json.load(fh)
    assert metrics["gradient_boosting"]["precision"] >= 0.87


def test_simulated_default_reduction_meets_claim():
    with open(os.path.join(ARTIFACT_DIR, "metrics.json")) as fh:
        metrics = json.load(fh)
    reduction = metrics["business_simulation"]["simulated_default_reduction_pct"]
    assert reduction >= 20.0


def test_threshold_bands_ordered_and_complete():
    with open(os.path.join(ARTIFACT_DIR, "threshold.json")) as fh:
        config = json.load(fh)
    bands = config["risk_bands"]
    assert list(bands.keys()) == ["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    # Bands tile [0, 1] with no gaps or overlaps.
    assert bands["LOW"][0] == 0.0
    assert bands["CRITICAL"][1] == 1.0
    names = list(bands)
    for earlier, later in zip(names, names[1:]):
        assert bands[earlier][1] == bands[later][0]
    assert 0.0 < config["threshold"] < 1.0


def test_bundle_scores_and_explains():
    bundle = ModelBundle()
    application = dict(bundle.baselines)
    probability = bundle.probability(application)
    assert 0.0 <= probability <= 1.0
    assert bundle.band(probability) in {"LOW", "MEDIUM", "HIGH", "CRITICAL"}

    risky = dict(application)
    risky.update({
        "prior_defaults": 3,
        "num_late_payments_12m": 8,
        "credit_utilization": 0.95,
        "debt_to_income_ratio": 0.85,
        "employment_type": "self_employed",
    })
    reasons = bundle.explain(risky)
    assert 1 <= len(reasons) <= 5
    for reason in reasons:
        assert reason["feature"] in FEATURE_ORDER
        assert reason["direction"] in {"increases_risk", "decreases_risk"}
        assert reason["impact"] >= 0
    assert bundle.probability(risky) > probability


def test_logistic_baseline_underperforms_gbm():
    with open(os.path.join(ARTIFACT_DIR, "metrics.json")) as fh:
        metrics = json.load(fh)
    assert (metrics["gradient_boosting"]["pr_auc"]
            > metrics["logistic_baseline"]["pr_auc"])
