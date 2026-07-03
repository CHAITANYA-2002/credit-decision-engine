# Changelog

All notable changes to CreditLens are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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

[1.0.0]: https://github.com/CHAITANYA-2002/creditlens/releases/tag/v1.0.0
