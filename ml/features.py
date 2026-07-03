"""Feature schema for CreditLens.

Single source of truth for feature names, types, valid ranges and allowed
categories. Reused by:
  - data/generate_data.py (synthetic generator respects these ranges)
  - app/funnel.py stage 1 (document verification)
  - app/api.py (request validation for /api/score and /api/applications)
"""

# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

FEATURES = {
    "age": {"type": "int", "min": 21, "max": 65},
    "annual_income": {"type": "float", "min": 200_000, "max": 5_000_000},
    "employment_type": {
        "type": "category",
        "choices": ["salaried", "self_employed", "contract"],
    },
    "employment_tenure_years": {"type": "float", "min": 0, "max": 30},
    "credit_history_length_years": {"type": "float", "min": 0, "max": 25},
    "num_open_accounts": {"type": "int", "min": 0, "max": 12},
    "credit_utilization": {"type": "float", "min": 0.0, "max": 1.0},
    "num_late_payments_12m": {"type": "int", "min": 0, "max": 10},
    "repayment_history_score": {"type": "int", "min": 300, "max": 900},
    "prior_defaults": {"type": "int", "min": 0, "max": 3},
    "debt_to_income_ratio": {"type": "float", "min": 0.0, "max": 0.9},
    "existing_emi_burden": {"type": "float", "min": 0.0, "max": 0.7},
    "savings_balance": {"type": "float", "min": 0, "max": 3_000_000},
    "loan_amount": {"type": "float", "min": 50_000, "max": 2_500_000},
    "loan_term_months": {"type": "int", "choices": [12, 24, 36, 48, 60]},
    "loan_purpose": {
        "type": "category",
        "choices": [
            "home_improvement",
            "vehicle",
            "education",
            "business",
            "personal",
            "medical",
        ],
    },
    "residence_type": {"type": "category", "choices": ["owned", "rented", "family"]},
    "num_dependents": {"type": "int", "min": 0, "max": 5},
}

FEATURE_ORDER = list(FEATURES.keys())

CATEGORICAL_FEATURES = [
    name for name, spec in FEATURES.items() if spec["type"] == "category"
]

NUMERIC_FEATURES = [
    name for name in FEATURE_ORDER if name not in CATEGORICAL_FEATURES
]

# Income bands used ONLY for fairness analysis — never a model feature.
INCOME_BAND_EDGES = {"low": (0, 500_000), "mid": (500_000, 1_500_000), "high": (1_500_000, float("inf"))}


def income_band(annual_income):
    """Map annual income (INR) to a fairness-analysis band."""
    if annual_income < 500_000:
        return "low"
    if annual_income <= 1_500_000:
        return "mid"
    return "high"


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def _coerce_number(value):
    """Accept int/float (and numeric strings from form posts). Reject bools."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def validate_application(payload):
    """Validate a raw application payload against the schema.

    Returns (errors, cleaned) where errors is a list of
    {error_code, field, message} dicts and cleaned is a dict of coerced
    values (only meaningful when errors is empty).
    """
    errors = []
    cleaned = {}
    if not isinstance(payload, dict):
        return (
            [{"error_code": "DOC_INVALID_PAYLOAD", "field": None,
              "message": "Request body must be a JSON object."}],
            {},
        )

    for name, spec in FEATURES.items():
        if name not in payload or payload[name] is None or payload[name] == "":
            errors.append({
                "error_code": "DOC_MISSING_FIELD",
                "field": name,
                "message": f"Required field '{name}' is missing.",
            })
            continue

        value = payload[name]

        if spec["type"] == "category":
            if not isinstance(value, str) or value not in spec["choices"]:
                errors.append({
                    "error_code": "DOC_INVALID_CATEGORY",
                    "field": name,
                    "message": (
                        f"'{name}' must be one of {spec['choices']}, got {value!r}."
                    ),
                })
                continue
            cleaned[name] = value
            continue

        number = _coerce_number(value)
        if number is None:
            errors.append({
                "error_code": "DOC_INVALID_TYPE",
                "field": name,
                "message": f"'{name}' must be a number, got {value!r}.",
            })
            continue

        if spec["type"] == "int":
            if float(number) != int(number):
                errors.append({
                    "error_code": "DOC_INVALID_TYPE",
                    "field": name,
                    "message": f"'{name}' must be an integer, got {value!r}.",
                })
                continue
            number = int(number)

        if "choices" in spec:
            if number not in spec["choices"]:
                errors.append({
                    "error_code": "DOC_OUT_OF_RANGE",
                    "field": name,
                    "message": f"'{name}' must be one of {spec['choices']}, got {value!r}.",
                })
                continue
        else:
            if number < spec["min"] or number > spec["max"]:
                errors.append({
                    "error_code": "DOC_OUT_OF_RANGE",
                    "field": name,
                    "message": (
                        f"'{name}' must be between {spec['min']} and "
                        f"{spec['max']}, got {value!r}."
                    ),
                })
                continue

        cleaned[name] = number

    return errors, cleaned
