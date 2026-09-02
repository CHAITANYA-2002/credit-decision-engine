# CreditLens — ML Credit Scoring & Loan Decisioning

**A gradient-boosted credit-risk model wrapped in a four-stage eligibility funnel, with real-time scoring, audit logging, per-decision explanations, and fairness reporting — end to end in one deployable app.**

![Python](https://img.shields.io/badge/python-3.11-blue)
![scikit-learn](https://img.shields.io/badge/scikit--learn-1.9-orange)
![Flask](https://img.shields.io/badge/flask-3.1-black)
![CI](https://github.com/CHAITANYA-2002/credit-decision-engine/actions/workflows/ci.yml/badge.svg)
![Tests](https://img.shields.io/badge/tests-31%20passed-brightgreen)
![License](https://img.shields.io/badge/license-MIT-green)
![Data](https://img.shields.io/badge/data-100%25%20synthetic-lightgrey)

> **Demo system — all data is synthetic.** Every borrower record is generated
> by `data/generate_data.py`. No real customer data appears anywhere in this
> repository or the live demo.

![CreditLens decision dashboard](docs/screenshots/decision-dashboard.png)

| Applications queue | Model metrics | Fairness validation |
|---|---|---|
| ![Applications queue](docs/screenshots/applications-queue.png) | ![Model metrics](docs/screenshots/model-metrics.png) | ![Fairness validation](docs/screenshots/fairness-validation.png) |

## Headline results (held-out test set, committed in `ml/artifacts/metrics.json`)

| Claim | Measured | Where |
|---|---|---|
| Precision on risk flags ≥ 0.87 | **0.8856** | `gradient_boosting.precision` |
| Default reduction ≥ 20% vs rule-based decisioning | **53.7%** | `business_simulation.simulated_default_reduction_pct` |
| Real-time scoring | **8.68 ms** median full-pipeline latency | `median_scoring_latency_ms` |

**How the 20% claim is computed (no hand-waving):** a naive rule-based
baseline approves anyone with `repayment_history_score ≥ 650` and
`debt-to-income ≤ 0.5`. On the untouched test set, 4.35% of its approved
loans default. The model's approved pool (applications below the risk
threshold) defaults at 2.02%. That is a 53.7% relative reduction — the
website's "20%" figure is deliberately conservative. Decision *time* works
the same way: single-application scoring takes ~9 ms, so an end-to-end
funnel decision — including a human officer reviewing flagged cases from the
dashboard queue — lands in minutes, versus multi-day manual processing.

## Why a GBM (the case-study argument)

The synthetic default process is intentionally non-linear: high DTI is far
riskier for self-employed borrowers (interaction), risk jumps sharply above
70% credit utilization (threshold), and loan tenure has a U-shaped effect.
A logistic regression trained on the identical preprocessing + SMOTE pipeline
and held to the same precision bar only reaches **59% recall vs the GBM's
81%** — at matched precision it misses four in ten defaulters the GBM
catches. Full comparison in [docs/MODEL_CARD.md](docs/MODEL_CARD.md).

## Architecture

```mermaid
flowchart LR
    U[Dashboard SPA] -->|JSON| R[flask-limiter\n30/min scoring]
    R --> A[Flask API]
    A -->|validate| S[Feature schema\nml/features.py]
    A --> F[Eligibility funnel]
    F -->|1| D1[Document verification]
    F -->|2| D2[Income validation\nEMI @ 12% p.a.]
    F -->|3| D3[Risk scoring\nGBM pipeline]
    F -->|4| D4[Officer review]
    F --> L[(SQLite\napplications + audit_log)]
    D3 --> M[ModelBundle\nloaded once at startup]
```

Every stage transition writes exactly one append-only audit row. Full
diagrams (request flow, state machine, DB schema):
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Quickstart

```bash
git clone https://github.com/CHAITANYA-2002/credit-decision-engine.git
cd creditlens
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python run.py                      # http://localhost:7860
```

Model artifacts are committed, so this works from a clean clone with no
training step. The SQLite database is created and seeded with 13 demo
applications on first boot.

Retrain from scratch (fully reproducible, ~8 minutes):

```bash
python data/generate_data.py --n 20000 --seed 42 --out data/borrowers.csv
python ml/train.py --data data/borrowers.csv --seed 42
```

Run the tests:

```bash
pytest -q          # 31 passed
```

### Docker

```bash
docker build -t creditlens .
docker run --rm -p 7860:7860 creditlens

# In another terminal:
curl http://localhost:7860/api/health
```

## API reference

All responses are JSON. Errors use `{error_code, message, details?}`.
Scoring endpoints are rate-limited to 30/minute (global default 120/minute);
a `429` returns `error_code: RATE_LIMITED`.

| Method | Path | Description |
|---|---|---|
| POST | `/api/applications` | Run the full funnel; persists the application + audit trail. `422` with per-field error codes on invalid input. |
| POST | `/api/score` | Stateless real-time scoring: probability, risk band, top-5 reasoning, latency. Nothing persisted. |
| GET | `/api/applications` | Paginated list; `?status=pending_review&page=1&per_page=20`. |
| GET | `/api/applications/<id>` | Full detail including the complete audit trail. |
| POST | `/api/applications/<id>/review` | Officer decision `{action: approve\|reject, note}`; only valid from `pending_review` (else `409`). |
| GET | `/api/metrics` | Offline metrics + fairness report + live DB counts. |
| GET | `/api/samples` | Safe / borderline / risky form presets. |
| GET | `/api/health` | `200` with model provenance when servable; `503` with the cause and remedy when the artifacts cannot be loaded. |

## Project structure

```
creditlens/
├── run.py                  # dev entry point (python run.py)
├── data/
│   ├── generate_data.py    # synthetic dataset generator (CLI, seeded)
│   └── DATA_DICTIONARY.md
├── ml/
│   ├── features.py         # single source of truth: schema, ranges, validation
│   ├── train.py            # split → SMOTE → grid search → threshold → reports
│   ├── explain.py          # ModelBundle + per-decision reasoning
│   ├── provenance.py       # artifact manifest, checksums, compatibility gate
│   └── artifacts/          # model.joblib, threshold.json, metrics.json,
│                           # fairness_report.json, manifest.json
│                           # (committed on purpose)
├── app/
│   ├── __init__.py         # app factory; model loaded once at startup
│   ├── api.py              # JSON API blueprint
│   ├── funnel.py           # 4-stage eligibility funnel
│   ├── audit.py            # append-only audit log
│   ├── db.py               # SQLite schema + connection handling
│   ├── samples.py          # demo presets + first-boot seed data
│   ├── static/ templates/  # loan-officer dashboard (vanilla JS + Chart.js)
├── tests/                  # pytest: data gen, pipeline, funnel, API, provenance
└── docs/                   # ARCHITECTURE.md, MODEL_CARD.md
```

## Model artifact governance

The trained pipeline is committed so a deployment never depends on retraining.
That creates a failure mode worth taking seriously: **a pickled scikit-learn
pipeline is only valid under the version that created it.**

Get that wrong and scikit-learn emits a warning nobody reads, loading appears to
succeed, and the request fails later with

```text
AttributeError: 'ColumnTransformer' object has no attribute '_name_to_fitted_passthrough'
```

six frames inside sklearn. Nothing in that message says "your runtime and your
model disagree". This was reproduced on a machine with scikit-learn 1.3.0
against artifacts trained on 1.9.0.

`ml/train.py` therefore writes a `manifest.json` next to the artifacts, and
`ModelBundle` verifies it before loading anything:

| Check | Catches |
|---|---|
| scikit-learn `MAJOR.MINOR` match | a runtime that cannot load the pickle |
| SHA-256 per artifact | partial checkout, corrupted download, hand-edited threshold |
| `FEATURE_ORDER` match | `ml/features.py` drifting from the trained schema — the model would silently receive the wrong columns |
| Completeness | a missing artifact or manifest |

The recorded scikit-learn version is read **out of the pickle stream itself**,
not from the ambient runtime, so the manifest stays truthful even if it is
regenerated elsewhere. The stream is scanned as bytes rather than unpickled —
this runs before the compatibility check has passed.

```bash
python -m ml.provenance     # verify + print provenance; exits non-zero on failure
```

```json
{
  "app_version": "1.1.0",
  "trained_at": "2026-07-02T17:20:16+00:00",
  "training_seed": 42,
  "dataset_rows": 20000,
  "model_class": "GradientBoostingClassifier",
  "trained_with": { "python": "3.11.9", "scikit-learn": "1.9.0", "numpy": "1.25.2" },
  "running_with": { "python": "3.11.9", "scikit-learn": "1.9.0", "numpy": "1.25.2" },
  "model_sha256": "287a3f6047a5d47aaf5be0a560d284bfed1d585fc2ce7ff95f2d8707eb0efc37"
}
```

On a mismatch the app **still boots**, because a crash-looping container hides
the reason in logs nobody reads. Instead `/api/health` returns `503` naming the
cause and the fix, scoring endpoints return a structured
`503 MODEL_UNAVAILABLE`, and the read-only endpoints keep working:

```json
{
  "status": "degraded",
  "model_loaded": false,
  "error": "ArtifactCompatibilityError: scikit-learn: artifacts were built with 1.9.0, this runtime has 1.3.0",
  "remedy": "Match the pinned environment (pip install -r requirements.txt) or retrain (python ml/train.py --data data/borrowers.csv --seed 42)."
}
```

Operators who prefer a crash-loop to a degraded instance set
`FAIL_FAST_ON_ARTIFACT_ERROR=1`. Deployments mounting artifacts outside the
image set `CREDITLENS_ARTIFACT_DIR`.

CI enforces all of it two ways: `python -m ml.provenance` runs on every push,
and a dedicated job installs a **deliberately mismatched** scikit-learn and
fails if the guard does *not* reject it — so the guard cannot quietly stop
working.

## Deploy

### Hugging Face Spaces (recommended — free, always-on)

1. Create a new **Docker** Space at huggingface.co/new-space.
2. Add this frontmatter to the top of `README.md` in the Space repo:
   ```yaml
   ---
   title: CreditLens
   emoji: 🏦
   sdk: docker
   app_port: 7860
   ---
   ```
3. Push this repository to the Space (`git push space main`). Done — the
   Dockerfile already binds gunicorn to port 7860 and writes SQLite to
   `/tmp/creditlens.db` (`DATABASE_PATH` env var).

### Render (alternative)

`render.yaml` is included — create a new Blueprint service pointing at the
repo and Render provisions the Docker web service with a `/api/health` check.

## Synthetic data & limitations

The dataset is generated, not collected — the generator's default process was
tuned so that a well-fit gradient-boosted model reaches the case study's
operating point (precision ≥ 0.87 at ~81% recall). Real credit data is
noisier: expect lower AUCs, calibration drift, missing values, and reporting
lags. The fairness check demonstrates the *reporting mechanism* on income
bands, not a compliance result for protected attributes. Decision thresholds
would need monitoring and periodic recalibration in any real deployment. See
[docs/MODEL_CARD.md](docs/MODEL_CARD.md) for the full limitations list.

## Release and project policy

CreditLens is released under the [MIT License](LICENSE). See
[CHANGELOG.md](CHANGELOG.md) and the [v1.0.0 release notes](docs/releases/v1.0.0.md)
for the release scope. Contributions follow [CONTRIBUTING.md](CONTRIBUTING.md),
and security reports should use the private process in [SECURITY.md](SECURITY.md).

## Design decisions (made autonomously, documented here)

- **Leave-one-feature-at-baseline explanations instead of SHAP** — avoids a
  heavy compiled dependency in the slim image; method documented in the model
  card and implemented in `ml/explain.py` with one batched inference call.
- **Validation precision target 0.88 for a 0.87 claim** — thresholds chosen
  on a 3,000-row validation set carry ±1–2pp sampling noise to test; the
  margin ensures the committed test-set precision stays above the claim.
- **Preprocessing inside the model artifact** — the API and funnel never
  duplicate encoder logic; `model.joblib` is the whole inference path.
- **`/api/samples` endpoint** — form presets live server-side next to the
  seed data so the dashboard, seeds, and tests share one source of truth.
- **SQLite over Postgres** — zero-config persistence appropriate for a demo;
  the DB layer is isolated in `app/db.py` if anyone wants to swap it.
