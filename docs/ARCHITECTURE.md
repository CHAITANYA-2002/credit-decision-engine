# CreditLens — Architecture

> Demo system — all data is synthetic.

## System overview

```mermaid
flowchart LR
    subgraph Client
        SPA[Dashboard SPA<br/>vanilla JS + Chart.js]
    end

    subgraph Flask["Flask app (gunicorn, port 7860)"]
        LIM[flask-limiter<br/>30/min scoring · 120/min global]
        API[API blueprint<br/>app/api.py]
        VAL[Schema validation<br/>ml/features.py]
        FUN[Eligibility funnel<br/>app/funnel.py]
        AUD[Audit writer<br/>app/audit.py]
    end

    subgraph ML["Loaded once at startup"]
        BUN[ModelBundle<br/>pipeline + threshold + baselines]
    end

    DB[(SQLite<br/>applications · audit_log)]

    SPA -->|JSON| LIM --> API
    API --> VAL
    API --> FUN
    FUN --> VAL
    FUN --> BUN
    FUN --> AUD
    AUD --> DB
    FUN --> DB
    API --> DB
```

The trained model is a **single sklearn/imblearn pipeline** (one-hot encoding +
scaling + `GradientBoostingClassifier`) serialized to `ml/artifacts/model.joblib`.
Because preprocessing lives inside the artifact, the API never re-implements
feature engineering — it hands the raw validated payload to the pipeline.

## Request flow — `POST /api/applications`

```mermaid
sequenceDiagram
    participant C as Client
    participant A as API
    participant F as Funnel
    participant M as ModelBundle
    participant D as SQLite

    C->>A: POST /api/applications (18 fields)
    A->>A: validate_application() — 422 on failure
    A->>F: run_funnel(payload)
    F->>D: INSERT application (status=received)
    F->>F: Stage 1 document_verification
    F->>D: audit row (PASS/FAIL + reason code)
    F->>F: Stage 2 income_validation (DTI, EMI @ 12%)
    F->>D: audit row
    F->>M: Stage 3 risk_scoring — P(default), band
    F->>D: audit row + probability + band
    F->>F: Stage 4 routing (auto/pending)
    F->>D: audit row + final status
    F-->>A: stages, probability, band, decision, reasoning
    A-->>C: 201 JSON
```

## Funnel state machine

```mermaid
stateDiagram-v2
    [*] --> received
    received --> docs_verified: document_verification PASS
    received --> auto_rejected: document_verification FAIL
    docs_verified --> income_validated: income_validation PASS
    docs_verified --> auto_rejected: income_validation FAIL
    income_validated --> scored: risk_scoring
    scored --> auto_approved: LOW / MEDIUM band
    scored --> pending_review: HIGH band (FLAG)
    scored --> auto_rejected: CRITICAL band
    pending_review --> approved: officer approve
    pending_review --> rejected: officer reject
    auto_approved --> [*]
    auto_rejected --> [*]
    approved --> [*]
    rejected --> [*]
```

Every transition writes exactly one append-only row to `audit_log`.

## Database schema

```sql
CREATE TABLE applications (
    id               TEXT PRIMARY KEY,      -- 12-char hex
    created_at       TEXT NOT NULL,         -- ISO-8601 UTC
    payload_json     TEXT NOT NULL,         -- validated 18-feature payload
    status           TEXT NOT NULL,         -- state machine above
    risk_probability REAL,                  -- P(default) from the model
    risk_band        TEXT,                  -- LOW | MEDIUM | HIGH | CRITICAL
    decision         TEXT,                  -- auto_approved | auto_rejected | approved | rejected
    decided_at       TEXT
);

CREATE TABLE audit_log (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id TEXT NOT NULL REFERENCES applications(id),
    stage          TEXT NOT NULL,           -- document_verification | income_validation | risk_scoring | officer_review
    result         TEXT NOT NULL,           -- PASS | FAIL | FLAG
    reason_code    TEXT NOT NULL,           -- machine-readable, e.g. INC_DTI_EXCEEDED
    detail_json    TEXT NOT NULL,           -- stage-specific evidence
    created_at     TEXT NOT NULL
);
```

## Reason codes

| Stage | Codes |
|---|---|
| document_verification | `DOC_OK`, `DOC_MISSING_FIELD`, `DOC_INVALID_TYPE`, `DOC_INVALID_CATEGORY`, `DOC_OUT_OF_RANGE` |
| income_validation | `INC_OK`, `INC_DTI_EXCEEDED`, `INC_EMI_UNAFFORDABLE` |
| risk_scoring | `RISK_ACCEPTABLE`, `RISK_HIGH_REVIEW`, `RISK_CRITICAL` |
| officer_review | `REVIEW_PENDING`, `REVIEW_APPROVED`, `REVIEW_REJECTED`, `REVIEW_NOT_REQUIRED` |

## Artifact governance

The trained pipeline is committed, so the boundary between "what the code
expects" and "what the artifact provides" has to be enforced somewhere.
`ml/provenance.py` is that boundary.

```text
ml/train.py
  ├─ writes model.joblib, threshold.json, metrics.json,
  │            fairness_report.json, feature_baselines.json
  └─ writes manifest.json  ← last, so its checksums describe the finished set
                             (versions, seed, feature order, SHA-256 per file)

app factory
  └─ ModelBundle(artifact_dir)
       ├─ provenance.verify()        compatibility · integrity · feature contract
       │      └─ raises ArtifactError → app boots DEGRADED, /api/health 503
       └─ joblib.load() with InconsistentVersionWarning escalated to an error
              (backstop for artifacts predating the manifest)
```

Three failure classes, all caught before a single request is served:

| Class | Exception | Cause |
|---|---|---|
| compatibility | `ArtifactCompatibilityError` | runtime scikit-learn `MAJOR.MINOR` differs from the training one |
| integrity | `ArtifactIntegrityError` | an artifact no longer matches its recorded SHA-256 |
| contract drift | `FeatureContractError` | `ml/features.FEATURE_ORDER` changed since training |

The scikit-learn version is recovered by scanning the pickle **stream** for the
`_sklearn_version` stamp rather than reading the loaded object: scikit-learn
pops that key in `__setstate__`, so a loaded estimator no longer carries it, and
unpickling to read metadata would execute the payload before the compatibility
check has passed.

## Design decisions

- **App factory + module-level limiter** — standard Flask pattern; tests build
  isolated apps with their own SQLite files.
- **Model loaded once** at startup into `app.extensions["model_bundle"]`,
  never per request (median scoring latency ~9 ms).
- **No auth** — this is a public demo. The blueprint structure keeps a future
  `@login_required` decorator or API-key middleware a one-file change.
- **SQLite** — deliberate: zero-dependency persistence that survives within a
  container run and reseeds demo data on a fresh boot.
- **Degrade, don't crash-loop** — an unusable artifact set leaves the app
  running with `/api/health` returning `503` and the exact cause. A container
  that exits on boot buries the reason in logs; one that answers "here is what
  is wrong and here is the fix" does not. `FAIL_FAST_ON_ARTIFACT_ERROR=1` opts
  into the opposite behaviour where an orchestrator prefers it.
- **Artifact checksums over trust** — the model is a committed binary; a
  manifest of SHA-256 hashes turns "probably intact" into a verified fact.
