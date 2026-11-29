"""Invented companies, shaped like SEC data, so the app can be tried (and tested) without setup."""
from datetime import date, timedelta

PROFILES = {
    "DEMOA": dict(name="Demo Software (fictional)", sic="7372", industry="Software (fictional)",
                  revenue=1_200e6, growth=[0.28, 0.24, 0.21, 0.18, 0.16], gross=0.76, margin=0.18,
                  drift=0.015, capex=0.03, da=0.025, debt=300e6, cash=900e6, shares=210e6,
                  dilution=0.025, sbc=0.12),
    "DEMOB": dict(name="Demo Retail (fictional)", sic="5331", industry="Retail (fictional)",
                  revenue=18_000e6, growth=[0.05, 0.04, 0.03, 0.02, -0.01], gross=0.27, margin=0.065,
                  drift=-0.006, capex=0.035, da=0.022, debt=4_200e6, cash=800e6, shares=340e6,
                  dilution=-0.02, sbc=0.006),
    "DEMOC": dict(name="Demo Industrial (fictional)", sic="3560", industry="Machinery (fictional)",
                  revenue=5_400e6, growth=[0.09, 0.12, 0.07, 0.05, 0.08], gross=0.36, margin=0.14,
                  drift=0.004, capex=0.045, da=0.035, debt=1_900e6, cash=650e6, shares=125e6,
                  dilution=0.002, sbc=0.015),
}


def sample_facts(ticker: str) -> dict:
    p = PROFILES[ticker]
    facts = {"us-gaap": {}}

    def add(tag, val, end, filed, form, start=None, unit="USD"):
        row = {"end": end, "val": val, "filed": filed, "form": form, "accn": f"DEMO-{filed}"}
        if start:
            row["start"] = start
        facts["us-gaap"].setdefault(tag, {"units": {}})["units"].setdefault(unit, []).append(row)

    def year_values(revenue, margin, shares):
        ebit = revenue * margin
        interest = p["debt"] * 0.05
        pretax = ebit - interest + p["cash"] * 0.03
        tax = max(pretax, 0) * 0.2
        net = pretax - tax
        flows = {
            "Revenues": revenue, "CostOfRevenue": revenue * (1 - p["gross"]),
            "OperatingIncomeLoss": ebit, "InterestExpense": interest,
            "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest": pretax,
            "IncomeTaxExpenseBenefit": tax, "NetIncomeLoss": net,
            "NetCashProvidedByUsedInOperatingActivities": net + revenue * (p["da"] + p["sbc"] - 0.01),
            "PaymentsToAcquirePropertyPlantAndEquipment": revenue * p["capex"],
            "DepreciationDepletionAndAmortization": revenue * p["da"],
            "ShareBasedCompensation": revenue * p["sbc"],
        }
        return {k: round(v) for k, v in flows.items()}, net / shares

    def balance(revenue, scale):
        assets = revenue * 1.1 + p["cash"] * scale
        liabilities = revenue * 0.35 + p["debt"]
        values = {
            "CashAndCashEquivalentsAtCarryingValue": p["cash"] * scale,
            "AccountsReceivableNetCurrent": revenue * 0.12,
            "InventoryNet": revenue * (0.01 if ticker == "DEMOA" else 0.14),
            "AssetsCurrent": revenue * 0.35 + p["cash"] * scale, "Assets": assets,
            "AccountsPayableCurrent": revenue * 0.09, "LiabilitiesCurrent": revenue * 0.30,
            "Liabilities": liabilities, "StockholdersEquity": assets - liabilities,
            "LongTermDebtNoncurrent": p["debt"] * 0.9, "LongTermDebtCurrent": p["debt"] * 0.1,
        }
        return {k: round(v) for k, v in values.items()}

    revenue, shares, last_year = p["revenue"], p["shares"], date.today().year - 1
    for i, growth in enumerate([0.0] + p["growth"]):
        year = last_year - 5 + i
        revenue *= 1 + growth
        shares *= 1 + (p["dilution"] if i else 0)
        margin = p["margin"] + p["drift"] * i
        start, end, filed = f"{year}-01-01", f"{year}-12-31", f"{year + 1}-02-20"
        flows, eps = year_values(revenue, margin, shares)
        for tag, val in flows.items():
            add(tag, val, end, filed, "10-K", start)
        for tag, val in balance(revenue, 0.7 + 0.06 * i).items():
            add(tag, val, end, filed, "10-K")
        add("EarningsPerShareDiluted", round(eps, 2), end, filed, "10-K", start, "USD/shares")
        add("WeightedAverageNumberOfDilutedSharesOutstanding", round(shares), end, filed, "10-K", start, "shares")

    # Half-year figures after the last annual report, so trailing totals have something to work with.
    year = last_year + 1
    half_end = date(year, 6, 30)
    if half_end + timedelta(days=45) < date.today():
        for y, factor, filed in ((last_year, 1.0, f"{last_year}-08-05"), (year, 1.07, f"{year}-08-05")):
            base = revenue / (1 + p["growth"][-1]) if y == last_year else revenue
            flows, _ = year_values(base * factor, p["margin"] + p["drift"] * 5, shares)
            for tag, val in flows.items():
                add(tag, round(val * 0.48), f"{y}-06-30", filed, "10-Q", f"{y}-01-01")
        for tag, val in balance(revenue * 1.07, 1.05).items():
            add(tag, val, half_end.isoformat(), f"{year}-08-05", "10-Q")
    return {"cik": 0, "entityName": p["name"], "facts": facts}


def sample_sections(ticker: str) -> dict:
    name = PROFILES[ticker]["name"]
    return {
        "Risk factors": f"Invented text for {name}. Competition could reduce prices. A small number of "
                        "suppliers provide key inputs. Changes in interest rates could raise borrowing costs.",
        "Management discussion": f"Invented text for {name}. Management attributes the year's results to "
                                 "changes in sales volume and pricing, and plans continued investment.",
    }
