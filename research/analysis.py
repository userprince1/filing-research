"""Ratios, warning flags and valuation multiples. All plain arithmetic, no AI."""
import math

import pandas as pd

from .formats import missing, money, multiple, pct

RATIO_LABELS = {
    "revenue_growth": ("Revenue growth", pct),
    "gross_margin": ("Gross margin", pct),
    "operating_margin": ("Operating margin", pct),
    "net_margin": ("Net margin", pct),
    "fcf": ("Free cash flow", money),
    "fcf_margin": ("Free cash flow margin", pct),
    "cash_conversion": ("Free cash flow / net income", multiple),
    "roe": ("Return on equity", pct),
    "roic": ("Return on invested capital", pct),
    "current_ratio": ("Current ratio", multiple),
    "net_debt": ("Net debt (negative = net cash)", money),
    "net_debt_ebitda": ("Net debt / EBITDA", multiple),
    "interest_cover": ("Operating income / interest", multiple),
    "share_change": ("Change in diluted shares", pct),
}


def num(x) -> float:
    return math.nan if x is None else float(x)


def div(a, b) -> float:
    """a / b, but only when the answer means something (positive denominator)."""
    a, b = num(a), num(b)
    return a / b if b > 0 and math.isfinite(a) else math.nan


def net_debt(values) -> float:
    cash = num(values.get("cash"))
    if math.isnan(cash):
        return math.nan
    investments = num(values.get("short_investments"))
    debt = num(values.get("debt"))
    return (0 if math.isnan(debt) else debt) - cash - (0 if math.isnan(investments) else investments)


def tax_rate(values, default=0.21) -> float:
    rate = div(values.get("income_tax"), values.get("pretax_income"))
    return default if math.isnan(rate) else min(max(rate, 0.0), 0.35)


def ratios(annual: pd.DataFrame) -> pd.DataFrame:
    out, previous = [], None
    for end, row in annual.iterrows():
        r = row.to_dict()
        fcf = num(r["operating_cash_flow"]) - num(r["capex"])
        nd = net_debt(r)
        ebitda = num(r["operating_income"]) + num(r["depreciation"])
        invested = num(r["equity"]) + num(r["debt"] if not missing(r["debt"]) else 0) - num(r["cash"])
        p = previous
        avg_equity = r["equity"] if p is None or missing(p["equity"]) else (r["equity"] + p["equity"]) / 2
        out.append({
            "period_end": end,
            "fiscal_year": r["fiscal_year"],
            "revenue_growth": math.nan if p is None else div(r["revenue"], p["revenue"]) - 1,
            "gross_margin": div(r["gross_profit"], r["revenue"]),
            "operating_margin": div(r["operating_income"], r["revenue"]),
            "net_margin": div(r["net_income"], r["revenue"]),
            "fcf": fcf,
            "fcf_margin": div(fcf, r["revenue"]),
            "cash_conversion": div(fcf, r["net_income"]),
            "roe": div(r["net_income"], avg_equity) if num(r["equity"]) > 0 else math.nan,
            "roic": div(num(r["operating_income"]) * (1 - tax_rate(r)), invested),
            "current_ratio": div(r["current_assets"], r["current_liabilities"]),
            "net_debt": nd,
            "net_debt_ebitda": div(nd, ebitda),
            "interest_cover": div(r["operating_income"], r["interest_expense"]),
            "share_change": math.nan if p is None else div(r["diluted_shares"], p["diluted_shares"]) - 1,
        })
        previous = r
    return pd.DataFrame(out).set_index("period_end")


def flags(company, table: pd.DataFrame) -> list:
    """Rule-based observations: (level, title, detail). Level is 'watch' or 'strength'."""
    found = []
    now, row = table.iloc[-1], company.annual.iloc[-1]
    year = now["fiscal_year"]
    prev = company.annual.iloc[-2] if len(table) > 1 else None

    def add(level, title, detail):
        found.append((level, title, detail))

    if now["revenue_growth"] < 0:
        add("watch", "Revenue fell", f"{year} revenue changed {pct(now['revenue_growth'])}.")
    elif now["revenue_growth"] > 0.15:
        add("strength", "Fast revenue growth", f"{year} revenue grew {pct(now['revenue_growth'])}.")
    if len(table) >= 4:
        change = now["operating_margin"] - table["operating_margin"].iloc[-4]
        if change < -0.03:
            add("watch", "Margins narrowed",
                f"Operating margin fell {abs(change) * 100:.1f} points over three years to "
                f"{pct(now['operating_margin'])}.")
        elif change > 0.03:
            add("strength", "Margins widened",
                f"Operating margin rose {change * 100:.1f} points over three years to "
                f"{pct(now['operating_margin'])}.")
    if num(row["net_income"]) < 0:
        add("watch", "Loss-making", f"Net loss of {money(abs(row['net_income']))} in {year}.")
    if num(now["fcf"]) < 0:
        add("watch", "Negative free cash flow", f"Free cash flow was {money(now['fcf'])} in {year}.")
    recent = table["cash_conversion"].tail(3).dropna()
    if len(recent) >= 2:
        if recent.mean() < 0.7:
            add("watch", "Earnings not turning into cash",
                f"Free cash flow averaged {multiple(recent.mean())} net income over recent years.")
        elif recent.mean() >= 1:
            add("strength", "Strong cash conversion",
                f"Free cash flow averaged {multiple(recent.mean())} net income over recent years.")
    if not company.is_financial:
        if now["net_debt_ebitda"] > 3:
            add("watch", "High leverage", f"Net debt is {multiple(now['net_debt_ebitda'])} EBITDA.")
        if now["net_debt"] < 0:
            add("strength", "Net cash", f"Cash and short-term investments exceed debt by "
                                        f"{money(abs(now['net_debt']))}.")
        if now["current_ratio"] < 1:
            add("watch", "Short-term liquidity", f"Current ratio is {multiple(now['current_ratio'])}: "
                "current liabilities exceed current assets.")
        if now["interest_cover"] < 3:
            add("watch", "Thin interest cover",
                f"Operating income covers interest {multiple(now['interest_cover'])}.")
        t = company.ttm
        if 0 < num(t.get("operating_income")) < num(t.get("net_income")):
            add("watch", "Profit helped by non-operating items",
                f"Trailing net income of {money(t['net_income'])} exceeds operating income of "
                f"{money(t['operating_income'])}, so price/earnings may flatter the business.")
        if num(row["equity"]) < 0:
            add("watch", "Negative equity", f"Shareholders' equity is {money(row['equity'])}.")
        if prev is not None and not missing(now["revenue_growth"]):
            for key, label in (("receivables", "Receivables"), ("inventory", "Inventory")):
                growth = div(row[key], prev[key]) - 1
                if growth > now["revenue_growth"] + 0.15:
                    add("watch", f"{label} outpacing sales",
                        f"{label} grew {pct(growth)} against revenue growth of "
                        f"{pct(now['revenue_growth'])}.")
    if now["share_change"] > 0.03:
        add("watch", "Shareholder dilution", f"Diluted share count rose {pct(now['share_change'])}.")
    elif now["share_change"] < -0.02:
        add("strength", "Shrinking share count",
            f"Diluted share count fell {pct(abs(now['share_change']))}.")
    sbc = div(row["stock_compensation"], row["revenue"])
    if sbc > 0.10:
        add("watch", "Heavy stock-based pay", f"Stock compensation was {pct(sbc)} of revenue.")
    return found


def multiples(company, share_price: float, shares: float = None, debt_less_cash: float = None) -> dict:
    """Trailing valuation multiples at a share price the user supplies."""
    shares = shares or company.shares
    nd = net_debt(company.balance) if debt_less_cash is None else debt_less_cash
    if not share_price or share_price <= 0 or not shares:
        return {}
    cap = share_price * shares
    ev = cap + nd
    t = company.ttm
    fcf = num(t.get("operating_cash_flow")) - num(t.get("capex"))
    result = {
        "Market value": cap,
        "Enterprise value": ev,
        "Price / earnings": div(cap, t.get("net_income")),
        "Price / book": div(cap, company.balance.get("equity")),
        "EV / sales": div(ev, t.get("revenue")),
        "EV / operating income": div(ev, t.get("operating_income")),
        "Free cash flow yield": div(fcf, cap),
    }
    if company.is_financial:
        for key in ("Enterprise value", "EV / sales", "EV / operating income", "Free cash flow yield"):
            result[key] = math.nan
    return result


MULTIPLE_FORMATS = {
    "Market value": money, "Enterprise value": money, "Price / earnings": multiple,
    "Price / book": multiple, "EV / sales": multiple, "EV / operating income": multiple,
    "Free cash flow yield": pct,
}


def snapshot(company, table: pd.DataFrame) -> dict:
    """Headline numbers used for side-by-side comparison."""
    t = company.ttm
    fcf = num(t.get("operating_cash_flow")) - num(t.get("capex"))
    first, last = company.annual["revenue"].iloc[max(len(table) - 4, 0)], company.annual["revenue"].iloc[-1]
    years = min(3, len(table) - 1)
    cagr = (last / first) ** (1 / years) - 1 if years and first > 0 and last > 0 else math.nan
    latest = table.iloc[-1]
    return {
        "Figures to": company.ttm_end,
        "Revenue (trailing 12m)": money(num(t.get("revenue"))),
        "Revenue growth (3-yr annual)": pct(cagr),
        "Gross margin": pct(div(t.get("gross_profit"), t.get("revenue"))),
        "Operating margin": pct(div(t.get("operating_income"), t.get("revenue"))),
        "Net margin": pct(div(t.get("net_income"), t.get("revenue"))),
        "Free cash flow margin": pct(div(fcf, t.get("revenue"))),
        "Return on equity (latest FY)": pct(latest["roe"]),
        "Return on invested capital (latest FY)": pct(latest["roic"]),
        "Net debt / EBITDA (latest FY)": multiple(latest["net_debt_ebitda"]),
        "Current ratio (latest FY)": multiple(latest["current_ratio"]),
    }
