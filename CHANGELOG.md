# Changelog

All notable changes to CreditLens are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.1.0] - 2026-09-02

### Added

- **Model artifact governance.** `ml/provenance.py` writes a `manifest.json`
  alongside the artifacts recording the training seed, dataset size, model
  class, feature order, the scikit-learn version read from the pickle stream,
  and a SHA-256 for every artifact. `ModelBundle` verifies all of it before
  loading anything.
- `python -m ml.provenance` verifies the committed artifacts and prints their
  provenance. It runs in CI on every push.
- A CI job that installs a deliberately mismatched scikit-learn and asserts the
  guard rejects it, so the guard cannot silently stop working.
- `CREDITLENS_ARTIFACT_DIR` for deployments that mount artifacts outside the
  image, and `FAIL_FAST_ON_ARTIFACT_ERROR` for operators who prefer a
  crash-loop to a degraded instance.
- Coverage reporting with an 88% floor, and a container health smoke test in CI.

### Changed

- `GET /api/health` returns 503 with the exact cause and remedy when the model
  cannot be served, and includes model provenance when it can. Orchestrators
  and Render health checks now fail an instance that cannot score instead of
  routing traffic to it.
- Scoring endpoints return a structured `503 MODEL_UNAVAILABLE` instead of
  raising, and the app boots in degraded mode rather than crash-looping.

### Fixed

- A scikit-learn version mismatch between the runtime and the committed model
  used to surface as `AttributeError: 'ColumnTransformer' object has no
  attribute '_name_to_fitted_passthrough'` from six frames inside sklearn,
  during a request, with nothing naming the real cause. It is now caught at
  startup with a message that names both remedies.

[1.1.0]: https://github.com/CHAITANYA-2002/credit-decision-engine/releases/tag/v1.1.0

## [1.0.0] - 2026-07-02

### Added

- Reproducible 20,000-row synthetic borrower generator and data dictionary.
- Gradient-boosted credit-risk pipeline with training-only SMOTE, threshold
  selection, logistic baseline, fairness report, and committed artifacts.
- Four-stage eligibility funnel with structured, append-only SQLite audit logs.
- Rate-limited Flask API and responsive loan-officer dashboard.
- Docker, Hugging Face Spaces, Render, CI, and community documentation.

### Fixed

- Mobile layouts no longer overflow behind the desktop sidebar.
- Officer review rejects non-object JSON with a structured client error.
- Runtime and test dependencies were moved to security-fixed compatible pins;
  the model artifact was retrained under the pinned scikit-learn runtime.

[1.0.0]: https://github.com/CHAITANYA-2002/credit-decision-engine/releases/tag/v1.0.0
