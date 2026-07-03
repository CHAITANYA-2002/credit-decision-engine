"""Synthetic borrower dataset generator for CreditLens.

All data produced here is synthetic. The default-generating process is
deliberately NON-LINEAR (interactions, threshold effects, U-shapes) so that
a gradient-boosted model demonstrates a clear lift over a linear baseline —
which is the point of the case study.

Usage:
    python data/generate_data.py --n 20000 --seed 42 --out data/borrowers.csv
"""

import argparse
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ml.features import income_band  # noqa: E402

TARGET_DEFAULT_RATE = 0.10

# Unobserved-heterogeneity noise on the default logit. Larger => harder
# problem. Tuned so a well-fit GBM reaches ~0.87+ precision at ~0.55-0.70
# recall on held-out data while a logistic baseline clearly trails it.
LOGIT_NOISE_SIGMA = 0.28


def _sigmoid(x):
    return 1.0 / (1.0 + np.exp(-x))


def generate(n=20000, seed=42, return_p=False):
    rng = np.random.default_rng(seed)

    # Latent per-borrower "financial stress" factor. It correlates the
    # behavioural features with each other (as in real bureau data) but is
    # never used directly in the default equation below.
    stress = rng.normal(0.0, 1.0, n)

    age = rng.integers(21, 66, n)

    annual_income = np.exp(rng.normal(13.38, 0.70, n))
    annual_income = np.clip(annual_income, 200_000, 5_000_000).round(0)

    employment_type = rng.choice(
        ["salaried", "self_employed", "contract"], size=n, p=[0.58, 0.27, 0.15]
    )

    max_tenure = np.minimum(30, np.maximum(age - 21, 1))
    employment_tenure_years = (rng.beta(1.8, 2.6, n) * max_tenure).round(1)

    max_history = np.minimum(25, np.maximum(age - 21, 1))
    credit_history_length_years = (rng.beta(2.0, 2.4, n) * max_history).round(1)

    num_open_accounts = np.clip(rng.poisson(3.6, n), 0, 12)

    # Utilization drifts up with stress; sharp risk threshold sits at ~0.7.
    credit_utilization = np.clip(
        rng.beta(2.0, 2.8, n) + 0.10 * stress, 0.0, 1.0
    ).round(3)

    late_lambda = np.exp(-0.55 + 0.85 * stress)
    num_late_payments_12m = np.clip(rng.poisson(late_lambda), 0, 10)

    prior_default_p = _sigmoid(-2.6 + 1.1 * stress)
    prior_defaults = rng.binomial(3, prior_default_p)

    # Bureau-style score: only weakly reflects the true risk drivers (as a
    # stale bureau snapshot would), so a rule-based cutoff on it is sensible
    # but blind to the interactions and thresholds in the default equation.
    repayment_history_score = np.clip(
        660
        - 12 * stress
        - 3 * num_late_payments_12m
        - 8 * prior_defaults
        - 20 * (credit_utilization - 0.40)
        + rng.normal(0, 75, n),
        300,
        900,
    ).round(0).astype(int)

    debt_to_income_ratio = np.clip(
        rng.beta(2.2, 3.4, n) * 0.9 + 0.05 * stress, 0.0, 0.9
    ).round(3)

    existing_emi_burden = np.clip(
        0.35 * debt_to_income_ratio + rng.beta(1.8, 4.5, n) * 0.45, 0.0, 0.7
    ).round(3)

    savings_balance = np.clip(
        annual_income * rng.beta(1.5, 5.0, n) * 1.4 * np.exp(-0.25 * stress),
        0,
        3_000_000,
    ).round(0)

    loan_amount = np.clip(
        annual_income * rng.beta(2.0, 4.0, n) * 1.5, 50_000, 2_500_000
    ).round(0)

    loan_term_months = rng.choice([12, 24, 36, 48, 60], size=n,
                                  p=[0.12, 0.22, 0.30, 0.20, 0.16])

    loan_purpose = rng.choice(
        ["home_improvement", "vehicle", "education", "business",
         "personal", "medical"],
        size=n,
        p=[0.16, 0.22, 0.12, 0.16, 0.24, 0.10],
    )

    residence_type = rng.choice(["owned", "rented", "family"], size=n,
                                p=[0.42, 0.40, 0.18])

    num_dependents = np.clip(rng.poisson(1.3, n), 0, 5)

    # ------------------------------------------------------------------
    # Non-linear default probability
    # ------------------------------------------------------------------
    is_self_emp = (employment_type == "self_employed").astype(float)
    is_contract = (employment_type == "contract").astype(float)

    # 1. DTI x employment-type interaction: self-employed high-DTI borrowers
    #    are disproportionately risky (a linear model cannot represent this).
    dti_effect = debt_to_income_ratio * (4.5 + 15.0 * is_self_emp + 6.0 * is_contract)

    # 2. Sharp threshold on utilization: risk jumps above ~0.7.
    util_effect = 10.0 * _sigmoid(26.0 * (credit_utilization - 0.72))

    # 3. U-shaped term effect: very short terms strain cash flow, very long
    #    terms accumulate exposure; 36 months is the sweet spot.
    term_effect = 1.00 * ((loan_term_months - 36) / 12.0) ** 2

    # 4. Strong behavioural main effects.
    behaviour_effect = (
        1.50 * num_late_payments_12m
        + 3.20 * prior_defaults
        - 0.0100 * (repayment_history_score - 650)
    )

    misc_effect = (
        6.5 * existing_emi_burden
        - 0.90 * np.clip(savings_balance / annual_income, 0, 5)
        - 0.075 * employment_tenure_years
        - 0.055 * credit_history_length_years
        + 0.22 * num_dependents
        + 0.12 * np.clip(num_open_accounts - 6, 0, None)
    )

    noise = rng.normal(0.0, LOGIT_NOISE_SIGMA, n)

    raw_logit = dti_effect + util_effect + term_effect + behaviour_effect + misc_effect + noise

    # Calibrate the intercept so the population default rate lands on target.
    lo, hi = -20.0, 5.0
    for _ in range(60):
        mid = (lo + hi) / 2.0
        if _sigmoid(raw_logit + mid).mean() > TARGET_DEFAULT_RATE:
            hi = mid
        else:
            lo = mid
    intercept = (lo + hi) / 2.0

    p_default = _sigmoid(raw_logit + intercept)
    defaulted = rng.binomial(1, p_default)

    df = pd.DataFrame({
        "age": age,
        "annual_income": annual_income,
        "employment_type": employment_type,
        "employment_tenure_years": employment_tenure_years,
        "credit_history_length_years": credit_history_length_years,
        "num_open_accounts": num_open_accounts,
        "credit_utilization": credit_utilization,
        "num_late_payments_12m": num_late_payments_12m,
        "repayment_history_score": repayment_history_score,
        "prior_defaults": prior_defaults,
        "debt_to_income_ratio": debt_to_income_ratio,
        "existing_emi_burden": existing_emi_burden,
        "savings_balance": savings_balance,
        "loan_amount": loan_amount,
        "loan_term_months": loan_term_months,
        "loan_purpose": loan_purpose,
        "residence_type": residence_type,
        "num_dependents": num_dependents,
    })
    df["income_band"] = df["annual_income"].map(income_band)
    df["defaulted"] = defaulted
    if return_p:
        return df, p_default
    return df


def main():
    parser = argparse.ArgumentParser(description="Generate synthetic borrower data.")
    parser.add_argument("--n", type=int, default=20000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", type=str, default="data/borrowers.csv")
    args = parser.parse_args()

    df = generate(n=args.n, seed=args.seed)
    df.to_csv(args.out, index=False)

    print(f"Wrote {len(df):,} rows to {args.out}")
    print(f"Default rate: {df['defaulted'].mean():.4f}")
    print("Income bands:")
    print(df["income_band"].value_counts().to_string())
    print("Default rate by income band:")
    print(df.groupby("income_band")["defaulted"].mean().round(4).to_string())


if __name__ == "__main__":
    main()
