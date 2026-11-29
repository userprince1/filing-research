"""Five-year driver-based forecast and discounted cash flow valuation.

Free cash flow = operating income x (1 - tax) + D&A - capex - extra working capital.
Stock-based pay is left in operating costs (treated as a real expense).
"""
import math
from dataclasses import asdict, dataclass, replace

import pandas as pd

from .analysis import div, net_debt, num, tax_rate

YEARS = 5


class ModelError(Exception):
    pass


@dataclass
class Assumptions:
    base_revenue: float
    growth_start: float      # year 1 revenue growth
    growth_end: float        # year 5 revenue growth (straight line in between)
    margin_start: float      # year 1 operating margin
    margin_end: float        # year 5 operating margin
    tax: float
    da_pct: float            # depreciation and amortisation, % of revenue
    capex_pct: float         # capital expenditure, % of revenue
    nwc_pct: float           # working capital needed per extra dollar of revenue
    wacc: float              # discount rate
    terminal_growth: float
    net_debt: float
    shares: float

    def as_dict(self):
        return asdict(self)


def _clip(x, low, high):
    return min(max(x, low), high)


def default_assumptions(company):
    """Starting points derived from filed history. Returns (assumptions, notes)."""
    if company.is_financial:
        raise ModelError("This cash-flow model does not suit banks, insurers or other financial companies. "
                         "Compare them on price/earnings, price/book and return on equity instead.")
    annual = company.annual
    base = num(company.ttm.get("revenue"))
    if not base > 0:
        base = num(annual["revenue"].iloc[-1])
    if not base > 0:
        raise ModelError("A forecast needs positive revenue, and none was found.")
    margins = (annual["operating_income"] / annual["revenue"]).replace([math.inf, -math.inf], math.nan)
    if margins.tail(3).dropna().empty:
        raise ModelError("No operating income was found, so the model has no starting margin.")
    notes = []

    revenue = annual["revenue"].dropna().tail(4)
    if len(revenue) >= 2 and revenue.iloc[0] > 0 and revenue.iloc[-1] > 0:
        history = (revenue.iloc[-1] / revenue.iloc[0]) ** (1 / (len(revenue) - 1)) - 1
        notes.append(f"Year 1 growth starts from the {len(revenue) - 1}-year annual revenue growth of "
                     f"{history:.1%}, limited to between -10% and 30%.")
    else:
        history = 0.03
        notes.append("Not enough revenue history, so year 1 growth is set to 3%.")
    start = _clip(history, -0.10, 0.30)

    current = div(company.ttm.get("operating_income"), base)
    average = float(margins.tail(3).mean())
    if math.isnan(current):
        current = average
    notes.append(f"Operating margin moves from the latest {current:.1%} to the recent average {average:.1%}.")

    def average_ratio(column, fallback, label):
        series = (annual[column] / annual["revenue"]).tail(3).dropna()
        if series.empty:
            notes.append(f"No {label} data: assumed {fallback:.0%} of revenue.")
            return fallback
        return float(series.mean())

    da = average_ratio("depreciation", 0.03, "depreciation")
    capex = average_ratio("capex", 0.04, "capital expenditure")
    notes.append("D&A and capital spending use three-year averages.")
    if capex > 2 * da and capex > 0.05:
        notes.append("Capital spending is more than twice depreciation. Held at that level forever it "
                     "lowers the valuation sharply, so decide whether it is temporary.")

    latest_capex = div(company.ttm.get("capex"), base)
    if abs(latest_capex - capex) > 0.03:
        notes.append(f"Capital spending over the latest 12 months was {latest_capex:.1%} of revenue, well "
                     f"away from the {capex:.1%} average used. Choose which better reflects the future.")

    last = annual.iloc[-1]
    working = (num(last["receivables"]) + (0 if math.isnan(num(last["inventory"])) else num(last["inventory"]))
               - num(last["payables"]))
    nwc = div(working, last["revenue"])
    nwc = 0.05 if math.isnan(nwc) else _clip(nwc, 0.0, 0.30)

    nd = net_debt(company.balance)
    if math.isnan(nd):
        nd = 0.0
        notes.append("Cash was not found, so net debt is set to zero. Enter it yourself.")
    shares = company.shares or 0.0
    notes.append("Discount rate (9%) and terminal growth (2.5%) are generic placeholders, not estimates "
                 "for this company. They move the answer a great deal.")
    notes.append("Net debt counts only cash and short-term investments against borrowings. Leases, "
                 "long-term investments and minority interests are left out.")

    return Assumptions(
        base_revenue=base, growth_start=start, growth_end=_clip(start / 2, 0.025, 0.12),
        margin_start=current, margin_end=average, tax=tax_rate(last.to_dict()), da_pct=da,
        capex_pct=capex, nwc_pct=nwc, wacc=0.09, terminal_growth=0.025, net_debt=nd, shares=shares,
    ), notes


def project(a: Assumptions) -> pd.DataFrame:
    rows, previous = [], a.base_revenue
    for year in range(1, YEARS + 1):
        step = (year - 1) / (YEARS - 1)
        growth = a.growth_start + (a.growth_end - a.growth_start) * step
        margin = a.margin_start + (a.margin_end - a.margin_start) * step
        revenue = previous * (1 + growth)
        ebit = revenue * margin
        tax = max(ebit, 0) * a.tax
        da, capex = revenue * a.da_pct, revenue * a.capex_pct
        working = (revenue - previous) * a.nwc_pct
        fcf = ebit - tax + da - capex - working
        factor = (1 + a.wacc) ** -year
        rows.append({"year": year, "growth": growth, "revenue": revenue, "operating_margin": margin,
                     "operating_income": ebit, "tax": tax, "da": da, "capex": capex,
                     "working_capital": working, "fcf": fcf, "discount_factor": factor,
                     "present_value": fcf * factor})
        previous = revenue
    return pd.DataFrame(rows).set_index("year")


def value(a: Assumptions) -> dict:
    if not a.wacc > 0:
        raise ModelError("Enter a discount rate above zero.")
    if a.wacc < a.terminal_growth + 0.005 - 1e-12:
        raise ModelError("The discount rate must be at least 0.5 points above terminal growth.")
    if not a.shares > 0:
        raise ModelError("Enter a share count above zero.")
    table = project(a)
    final = table["fcf"].iloc[-1]
    terminal = final * (1 + a.terminal_growth) / (a.wacc - a.terminal_growth)
    pv_flows = table["present_value"].sum()
    pv_terminal = terminal * table["discount_factor"].iloc[-1]
    enterprise = pv_flows + pv_terminal
    equity = enterprise - a.net_debt
    warnings = []
    if final <= 0:
        warnings.append("Year 5 free cash flow is negative, so this valuation is not meaningful.")
    elif enterprise > 0 and pv_terminal / enterprise > 0.8:
        warnings.append(f"{pv_terminal / enterprise:.0%} of the value comes from after year 5. "
                        "Treat the result as highly uncertain.")
    if equity <= 0:
        warnings.append("Debt exceeds the modelled business value.")
    return {"pv_flows": pv_flows, "terminal_value": terminal, "pv_terminal": pv_terminal,
            "enterprise_value": enterprise, "equity_value": equity, "per_share": equity / a.shares,
            "table": table, "warnings": warnings}


def sensitivity(a: Assumptions, waccs=None, growths=None) -> pd.DataFrame:
    waccs = waccs or [a.wacc + d for d in (-0.02, -0.01, 0, 0.01, 0.02)]
    growths = growths or [a.terminal_growth + d for d in (-0.01, -0.005, 0, 0.005, 0.01)]
    grid = {}
    for g in growths:
        column = []
        for w in waccs:
            try:
                column.append(value(replace(a, wacc=w, terminal_growth=g))["per_share"])
            except ModelError:
                column.append(math.nan)
        grid[g] = column
    return pd.DataFrame(grid, index=waccs)


def scenarios(a: Assumptions) -> dict:
    out = {}
    for name, growth, later, margin in (("Bear", -0.04, -0.02, -0.03), ("Base", 0, 0, 0),
                                        ("Bull", 0.04, 0.02, 0.03)):
        s = replace(a, growth_start=a.growth_start + growth, growth_end=a.growth_end + later,
                    margin_end=a.margin_end + margin)
        out[name] = {"assumptions": s, "per_share": value(s)["per_share"]}
    return out


def implied_growth(a: Assumptions, share_price: float):
    """The constant 5-year growth rate at which the model equals the share price (None if none fits)."""
    if not share_price or share_price <= 0:
        return None

    def gap(g):
        return value(replace(a, growth_start=g, growth_end=g))["per_share"] - share_price

    low, high = -0.5, 1.0
    low_gap, high_gap = gap(low), gap(high)
    if low_gap * high_gap > 0:
        return None
    for _ in range(80):
        mid = (low + high) / 2
        mid_gap = gap(mid)
        if low_gap * mid_gap <= 0:
            high = mid
        else:
            low, low_gap = mid, mid_gap
    return (low + high) / 2
