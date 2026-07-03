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

import joblib
import pandas as pd

from ml.features import FEATURE_ORDER

ARTIFACT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "artifacts")


class ModelBundle:
    """Model pipeline + threshold + band boundaries + explanation baselines.

    Load once at app startup (see app/__init__.py), never per request.
    """

    def __init__(self, artifact_dir=ARTIFACT_DIR):
        self.pipeline = joblib.load(os.path.join(artifact_dir, "model.joblib"))
        with open(os.path.join(artifact_dir, "threshold.json")) as fh:
            config = json.load(fh)
        self.threshold = config["threshold"]
        self.risk_bands = config["risk_bands"]
        with open(os.path.join(artifact_dir, "feature_baselines.json")) as fh:
            self.baselines = json.load(fh)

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
