from decimal import Decimal, ROUND_HALF_UP
from math import isfinite


SETTINGS_RANGE = "D1:E3"
SETTING_KEYS = ("RentalPrimePlusPct", "RentalEarlyRecoveryMonths", "RentalSecondTerm")
SETTING_LABELS = ("Prime Plus", "Early Recovery Months", "Second-term option")
DEFAULT_SETTINGS = (2.0, 12, "Extend")
SECOND_TERM_OPTIONS = ("Extend", "New")
SUPPORT_ID = "G-SER-004"
MONITORING_ID = "G-SER-001"
VAT_RATE = Decimal("0.15")


def read_settings(sheet):
    rows = sheet.get(SETTINGS_RANGE)
    if not rows:
        return DEFAULT_SETTINGS
    if (
        len(rows) != len(SETTING_KEYS)
        or any(len(row) != 2 for row in rows)
        or any(
            str(row[0]).strip().casefold() not in (key.casefold(), label.casefold())
            for row, key, label in zip(rows, SETTING_KEYS, SETTING_LABELS)
        )
    ):
        raise ValueError("The rental settings range contains unexpected entries.")
    spread = float(str(rows[0][1]).strip().removesuffix("%").strip())
    early_months = float(rows[1][1])
    renewal = rows[2][1]
    if (not isfinite(spread) or spread < 0 or not early_months.is_integer()
            or early_months < 0 or renewal not in SECOND_TERM_OPTIONS):
        raise ValueError("The saved rental settings contain an invalid value.")
    return spread, int(early_months), renewal


def money(value):
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def payment(principal, annual_rate_pct, months):
    if months <= 0 or not isfinite(annual_rate_pct) or annual_rate_pct < 0:
        raise ValueError("Use a nonnegative rate and at least one payback month.")
    monthly_rate = Decimal(str(annual_rate_pct)) / 1200
    if not monthly_rate:
        return principal / months
    return principal * monthly_rate / (1 - (1 + monthly_rate) ** -months)


def calculate_rental(items, term_months, prime_pct, settings):
    spread, early_months, renewal = settings
    payback_months = term_months - early_months
    ids = items["Product ID"].fillna("").astype(str).str.strip().str.upper()
    if ids.eq("").any():
        raise ValueError("Every rental item needs a Product ID. Add it from the product list.")
    if (any(not isfinite(qty) or qty <= 0 for qty in items["Qty"])
            or any(not isfinite(amount) or amount < 0 for amount in items["Total"])):
        raise ValueError("Rental quantities must be positive and line totals must be finite and nonnegative.")
    annual_rate = prime_pct + spread
    support = money(items.loc[ids.eq(SUPPORT_ID), "Total"].sum())
    monitoring = money(items.loc[ids.eq(MONITORING_ID), "Total"].sum())
    financed_lines = ~ids.isin([SUPPORT_ID, MONITORING_ID])
    financed = Decimal(str(items.loc[financed_lines, "Total"].sum()))
    financed_cost = Decimal(str(items.loc[financed_lines, "Line Cost"].sum()))
    monthly_financing_cost = money(payment(financed_cost, prime_pct, term_months))
    monthly = money(payment(financed, annual_rate, payback_months))
    monthly_vat = money(monthly * VAT_RATE)
    support_vat = money(support * VAT_RATE)
    monitoring_vat = money(monitoring * VAT_RATE)
    subtotal = monthly * term_months + support + monitoring
    vat = monthly_vat * term_months + support_vat + monitoring_vat
    return {
        "term_months": term_months,
        "prime_pct": prime_pct,
        "spread_pct": spread,
        "early_months": early_months,
        "payback_months": payback_months,
        "second_term_option": renewal,
        "monthly_financing_cost": float(monthly_financing_cost),
        "monthly_incl_vat": float(monthly + monthly_vat),
        "upfront_incl_vat": float(support + support_vat),
        "annual_incl_vat": float(monitoring + monitoring_vat),
        "subtotal": float(subtotal),
        "vat": float(vat),
        "total": float(subtotal + vat),
        "product_ids": ids.tolist(),
    }
