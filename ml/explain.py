"""Per-application model reasoning for CreditLens.

Method: leave-one-feature-at-baseline contributions. Each feature is replaced
(one at a time) by its training-set median (numeric) or mode (categorical) and
the application is re-scored; the probability delta is that feature's
contribution. Features are ranked by |delta| and the top 5 returned.

Why not SHAP: shap adds a heavy binary dependency and pins numpy/numba
versions, which complicates the slim deployment image. The leave-one-out
contribution method is dependency-free, exact for our use (ranking the
drivers of a single score), and easy to audit. Documented in
docs/MODEL_CARD.md.

This module also owns model-artifact loading (`ModelBundle`), so the Flask
app and the funnel share one loader and never duplicate preprocessing.
"""

import json
import os
import warnings

import joblib
import pandas as pd

from ml import provenance
from ml.features import FEATURE_ORDER

DEFAULT_ARTIFACT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "artifacts")

#: Deployments that mount artifacts outside the image set CREDITLENS_ARTIFACT_DIR.
ARTIFACT_DIR_ENV = "CREDITLENS_ARTIFACT_DIR"


def resolve_artifact_dir():
    """Where artifacts live, resolved fresh so the env var is honoured."""
    return os.environ.get(ARTIFACT_DIR_ENV) or DEFAULT_ARTIFACT_DIR


#: Kept for callers that import the constant directly.
ARTIFACT_DIR = DEFAULT_ARTIFACT_DIR


class ModelBundle:
    """Model pipeline + threshold + band boundaries + explanation baselines.

    Load once at app startup (see app/__init__.py), never per request.

    Loading is gated on :mod:`ml.provenance`: the manifest must exist, the
    runtime scikit-learn must match the one that trained the pipeline, every
    artifact must hash to its recorded checksum, and the live feature schema
    must match the trained one. A failure raises `ArtifactError` here rather
    than an opaque AttributeError inside sklearn during a request.
    """

    def __init__(self, artifact_dir=None, verify=True):
        artifact_dir = artifact_dir or resolve_artifact_dir()
        self.artifact_dir = artifact_dir
        self.manifest = provenance.verify(artifact_dir, FEATURE_ORDER, strict=verify)
        self.pipeline = self._load_pipeline(artifact_dir)
        with open(os.path.join(artifact_dir, "threshold.json")) as fh:
            config = json.load(fh)
        self.threshold = config["threshold"]
        self.risk_bands = config["risk_bands"]
        with open(os.path.join(artifact_dir, "feature_baselines.json")) as fh:
            self.baselines = json.load(fh)

    @staticmethod
    def _load_pipeline(artifact_dir):
        """Unpickle the model, treating a version warning as a hard failure.

        The manifest check above normally catches skew first. This is the
        backstop for artifacts that predate the manifest or were produced by a
        fork: scikit-learn's own warning says results may be invalid, which is
        not something to log and continue past.
        """
        path = os.path.join(artifact_dir, "model.joblib")
        try:
            from sklearn.exceptions import InconsistentVersionWarning
        except ImportError:  # pragma: no cover - sklearn < 1.3
            return joblib.load(path)

        with warnings.catch_warnings():
            warnings.simplefilter("error", InconsistentVersionWarning)
            try:
                return joblib.load(path)
            except InconsistentVersionWarning as warning:
                raise provenance.ArtifactCompatibilityError(
                    f"{path} was pickled by an incompatible scikit-learn: {warning}. "
                    "Run `pip install -r requirements.txt`, or retrain with "
                    "`python ml/train.py --data data/borrowers.csv --seed 42`."
                ) from warning

    @property
    def provenance(self):
        """Compact training/runtime provenance for /api/health and the UI."""
        return provenance.summary(self.manifest)

    # -- scoring ----------------------------------------------------------

    def probability(self, application):
        """P(default) for a single application dict."""
        frame = pd.DataFrame([{k: application[k] for k in FEATURE_ORDER}])
        return float(self.pipeline.predict_proba(frame)[0, 1])

    def band(self, probability):
        for name in ("CRITICAL", "HIGH", "MEDIUM"):
            if probability >= self.risk_bands[name][0]:
                return name
        return "LOW"

    def flagged(self, probability):
        return probability >= self.threshold

    # -- explanations -------------------------------------------------------

    def explain(self, application, top_n=5):
        """Top contributing features for one application.

        Returns [{feature, direction, impact}] sorted by |impact| descending,
        where impact is the probability-point change (0-100 scale) caused by
        moving the feature from its baseline value to the applicant's value.
        """
        original = {k: application[k] for k in FEATURE_ORDER}
        varied = [f for f in FEATURE_ORDER if original[f] != self.baselines[f]]
        rows = [original]
        for feature in varied:
            counterfactual = dict(original)
            counterfactual[feature] = self.baselines[feature]
            rows.append(counterfactual)

        # One batched inference call for the original + all counterfactuals.
        probs = self.pipeline.predict_proba(pd.DataFrame(rows))[:, 1]
        base_prob = float(probs[0])

        contributions = []
        for feature, cf_prob in zip(varied, probs[1:]):
            delta = base_prob - float(cf_prob)
            if abs(delta) < 1e-6:
                continue
            contributions.append({
                "feature": feature,
                "direction": "increases_risk" if delta > 0 else "decreases_risk",
                "impact": round(abs(delta) * 100, 2),
            })
        contributions.sort(key=lambda item: item["impact"], reverse=True)
        return contributions[:top_n]
