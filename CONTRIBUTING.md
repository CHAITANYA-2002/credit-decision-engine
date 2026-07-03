# Contributing to CreditLens

CreditLens is a portfolio demonstration built entirely on synthetic data.
Contributions should preserve that boundary and the existing Flask, SQLite,
and scikit-learn architecture.

## Local setup

1. Fork and clone the repository.
2. Create a Python 3.11 virtual environment.
3. Run `pip install -r requirements.txt`.
4. Run `pytest -q` before opening a pull request.

## Pull requests

- Keep changes focused and backwards-compatible.
- Add regression tests for bug fixes; do not weaken existing assertions.
- Never add real borrower or customer data.
- Update the model card and committed reports when a model retrain changes
  measured results.
- Verify `docker build -t creditlens .` for deployment-related changes.

By participating, you agree to follow [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
