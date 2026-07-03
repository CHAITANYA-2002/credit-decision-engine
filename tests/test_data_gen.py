import pandas as pd

from data.generate_data import generate
from ml.features import FEATURES, FEATURE_ORDER


def test_deterministic_given_seed():
    a = generate(n=2000, seed=7)
    b = generate(n=2000, seed=7)
    pd.testing.assert_frame_equal(a, b)


def test_different_seeds_differ():
    a = generate(n=2000, seed=7)
    b = generate(n=2000, seed=8)
    assert not a.equals(b)


def test_columns_present():
    df = generate(n=500, seed=42)
    for column in FEATURE_ORDER + ["income_band", "defaulted"]:
        assert column in df.columns, f"missing column {column}"


def test_value_ranges_respect_schema():
    df = generate(n=5000, seed=42)
    for name, spec in FEATURES.items():
        if spec["type"] == "category":
            assert set(df[name].unique()) <= set(spec["choices"])
        elif "choices" in spec:
            assert set(df[name].unique()) <= set(spec["choices"])
        else:
            assert df[name].min() >= spec["min"], f"{name} below min"
            assert df[name].max() <= spec["max"], f"{name} above max"


def test_default_rate_in_band():
    df = generate(n=20000, seed=42)
    rate = df["defaulted"].mean()
    assert 0.08 <= rate <= 0.12, f"default rate {rate} outside 8-12%"


def test_income_band_only_three_values():
    df = generate(n=2000, seed=42)
    assert set(df["income_band"].unique()) <= {"low", "mid", "high"}
