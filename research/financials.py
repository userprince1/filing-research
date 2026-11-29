"""Turns the SEC's XBRL 'company facts' into a tidy set of annual and trailing figures.

Things that matter when reading this data:
* A fact's 'fy' field is the year of the FILING, not of the number, so periods are
  identified by their start and end dates.
* Companies change tags over time, so each metric has a priority list, applied per period.
* When a figure was restated, the most recently filed value wins.
"""
from dataclasses import dataclass, field
from datetime import date

import pandas as pd

ANNUAL_FORMS = ("10-K", "10-K/A", "10-KT")
ALL_FORMS = ANNUAL_FORMS + ("10-Q", "10-Q/A")

FLOWS = {
    "revenue": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet",
                "SalesRevenueGoodsNet"],
    "cost_of_revenue": ["CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold"],
    "gross_profit": ["GrossProfit"],
    "research_development": ["ResearchAndDevelopmentExpense"],
    "operating_income": ["OperatingIncomeLoss"],
    "interest_expense": ["InterestExpense", "InterestExpenseNonoperating", "InterestAndDebtExpense"],
    "pretax_income": [
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"],
    "income_tax": ["IncomeTaxExpenseBenefit"],
    "net_income": ["NetIncomeLoss", "ProfitLoss"],
    "operating_cash_flow": ["NetCashProvidedByUsedInOperatingActivities",
                            "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"],
    "capex": ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"],
    "depreciation": ["DepreciationDepletionAndAmortization", "DepreciationAmortizationAndAccretionNet",
                     "DepreciationAndAmortization", "Depreciation"],
    "stock_compensation": ["ShareBasedCompensation"],
    "dividends": ["PaymentsOfDividendsCommonStock", "PaymentsOfDividends"],
    "buybacks": ["PaymentsForRepurchaseOfCommonStock"],
}

BALANCES = {
    "cash": ["CashAndCashEquivalentsAtCarryingValue",
             "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"],
    "short_investments": ["ShortTermInvestments", "MarketableSecuritiesCurrent",
                          "AvailableForSaleSecuritiesDebtSecuritiesCurrent", "DebtSecuritiesCurrent"],
    "receivables": ["AccountsReceivableNetCurrent"],
    "inventory": ["InventoryNet"],
    "current_assets": ["AssetsCurrent"],
    "assets": ["Assets"],
    "payables": ["AccountsPayableCurrent"],
    "current_liabilities": ["LiabilitiesCurrent"],
    "liabilities": ["Liabilities"],
    "equity": ["StockholdersEquity",
               "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"],
}

DEBT_TAGS = {
    "noncurrent": ["LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations",
                   "ConvertibleDebtNoncurrent", "ConvertibleLongTermNotesPayable"],
    "debt_current": ["DebtCurrent"],
    "long_current": ["LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent",
                     "ConvertibleDebtCurrent"],
    "short": ["ShortTermBorrowings", "CommercialPaper"],
    "long_total": ["LongTermDebt"],
}


class DataError(Exception):
    pass


@dataclass
class Company:
    ticker: str
    name: str
    cik: int
    annual: pd.DataFrame              # one row per fiscal year end, oldest first
    ttm: dict                         # trailing twelve months
    ttm_end: str
    balance: dict                     # latest balance sheet, annual or quarterly
    balance_date: str
    shares: float
    shares_note: str
    sources: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    sic: str = ""
    sic_description: str = ""
    filings: list = field(default_factory=list)
    sections: dict = field(default_factory=dict)
    sections_source: str = ""
    demo: bool = False

    @property
    def is_financial(self) -> bool:
        return self.sic.isdigit() and 6000 <= int(self.sic) <= 6799


def _days(fact) -> int:
    return (date.fromisoformat(fact["end"]) - date.fromisoformat(fact["start"])).days


def _gap(later: str, earlier: str) -> int:
    return (date.fromisoformat(later) - date.fromisoformat(earlier)).days


def _facts(raw, tag, unit="USD", taxonomy="us-gaap"):
    return raw.get("facts", {}).get(taxonomy, {}).get(tag, {}).get("units", {}).get(unit, [])


def _latest_filed(facts, key):
    best = {}
    for f in facts:
        k = key(f)
        if k not in best or f.get("filed", "") >= best[k].get("filed", ""):
            best[k] = f
    return best


def annual_flow(raw, tags, unit="USD") -> dict:
    out = {}
    for tag in tags:
        rows = [f for f in _facts(raw, tag, unit)
                if f.get("form") in ANNUAL_FORMS and f.get("start") and 340 <= _days(f) <= 385]
        for end, f in _latest_filed(rows, lambda f: f["end"]).items():
            out.setdefault(end, {**f, "tag": tag})
    return out


def balances(raw, tags, forms=ALL_FORMS) -> dict:
    out = {}
    for tag in tags:
        rows = [f for f in _facts(raw, tag) if f.get("form") in forms and not f.get("start")]
        for end, f in _latest_filed(rows, lambda f: f["end"]).items():
            out.setdefault(end, {**f, "tag": tag})
    return out


def year_end_balances(raw, tags) -> dict:
    """Annual-report values first; gaps are filled from the year-end column of later quarterly reports."""
    out = balances(raw, tags, ANNUAL_FORMS)
    for end, fact in balances(raw, tags).items():
        out.setdefault(end, fact)
    return out


def total_debt(tables: dict, end: str):
    """Borrowings at a date, without double counting overlapping tags. Excludes operating leases."""
    def val(group):
        fact = tables[group].get(end)
        return None if fact is None else fact["val"]

    noncurrent, short = val("noncurrent"), val("short")
    if noncurrent is not None:
        if val("debt_current") is not None:
            return noncurrent + val("debt_current")
        return noncurrent + (val("long_current") or 0) + (short or 0)
    if val("long_total") is not None:
        return val("long_total") + (short or 0)
    parts = [v for v in (val("debt_current"),) if v is not None]
    if not parts:
        parts = [v for v in (val("long_current"), short) if v is not None]
    return sum(parts) if parts else None


def fiscal_year_ends(flows: dict, limit: int) -> list:
    candidates = sorted(set(flows["revenue"]) | set(flows["net_income"]), reverse=True)
    chosen = []
    for end in candidates:
        if not chosen or _gap(chosen[-1], end) >= 300:
            chosen.append(end)
    return sorted(chosen[:limit])


def fiscal_label(end: str) -> str:
    """Years that finish in the first week of January (52/53-week calendars) belong to the year before."""
    d = date.fromisoformat(end)
    return f"FY{d.year - 1 if d.month == 1 and d.day <= 7 else d.year}"


def _interim_end(raw, last_end: str):
    """Latest year-to-date period that starts right after the last fiscal year."""
    ends = []
    for metric in ("revenue", "net_income"):
        for tag in FLOWS[metric]:
            ends += [f["end"] for f in _facts(raw, tag)
                     if f.get("form", "").startswith("10-Q") and f.get("start")
                     and f["end"] > last_end and -7 <= _gap(f["start"], last_end) <= 12]
    return max(ends, default=None)


def trailing_value(raw, tags, fy_end: str, interim_end: str):
    """Last fiscal year + current year-to-date - same period a year earlier, using one tag."""
    for tag in tags:
        fy = annual_flow(raw, [tag]).get(fy_end)
        if fy is None:
            continue
        rows = [f for f in _facts(raw, tag) if f.get("start") and f.get("form") in ALL_FORMS]
        current = [f for f in rows if f["end"] == interim_end and -7 <= _gap(f["start"], fy_end) <= 12]
        if not current:
            continue
        cur = max(current, key=lambda f: (_days(f), f.get("filed", "")))
        prior = [f for f in rows
                 if 350 <= _gap(interim_end, f["end"]) <= 380 and abs(_days(f) - _days(cur)) <= 10]
        if not prior:
            continue
        old = max(prior, key=lambda f: f.get("filed", ""))
        return fy["val"] + cur["val"] - old["val"]
    return None


def _share_count(raw):
    options = (
        ("us-gaap", "WeightedAverageNumberOfDilutedSharesOutstanding", "diluted weighted average"),
        ("dei", "EntityCommonStockSharesOutstanding", "cover-page shares outstanding"),
        ("us-gaap", "WeightedAverageNumberOfSharesOutstandingBasic", "basic weighted average"),
    )
    found = []
    for priority, (taxonomy, tag, label) in enumerate(options):
        rows = [f for f in _facts(raw, tag, "shares", taxonomy)
                if f.get("form") in ALL_FORMS and f["val"] > 0]
        if rows:
            end = max(f["end"] for f in rows)
            # shortest period ending on that date = the latest quarter; newest filing breaks ties
            same = [f for f in rows if f["end"] == end]
            shortest = min(_days(f) if f.get("start") else 0 for f in same)
            pick = max((f for f in same if (_days(f) if f.get("start") else 0) == shortest),
                       key=lambda f: f.get("filed", ""))
            found.append((priority, end, pick["val"], f"{label}, period ending {end}"))
    if not found:
        return None, "not reported in a usable form"
    newest = max(end for _, end, _, _ in found)
    # Prefer diluted shares unless that figure is more than ~6 months staler than another.
    for _, end, value, note in sorted(found):
        if _gap(newest, end) <= 190:
            return float(value), note


def build_company(raw: dict, ticker: str, years: int = 6) -> Company:
    if "us-gaap" not in raw.get("facts", {}):
        raise DataError("This company has no US-GAAP data in the SEC's XBRL feed. "
                        "Foreign companies reporting under IFRS are not supported.")
    flows = {name: annual_flow(raw, tags) for name, tags in FLOWS.items()}
    ends = fiscal_year_ends(flows, years)
    if not ends:
        raise DataError("No annual (10-K) revenue or earnings figures were found.")
    stock = {name: year_end_balances(raw, tags) for name, tags in BALANCES.items()}
    debt = {name: year_end_balances(raw, tags) for name, tags in DEBT_TAGS.items()}
    eps = annual_flow(raw, ["EarningsPerShareDiluted"], "USD/shares")
    diluted = annual_flow(raw, ["WeightedAverageNumberOfDilutedSharesOutstanding"], "shares")
    cik = int(raw.get("cik", 0))

    rows, sources = [], []
    for end in ends:
        label = fiscal_label(end)
        if any(r["fiscal_year"] == label for r in rows):  # changed year end: keep labels unique
            label = f"{label} ({end[5:7]}/{end[8:]})"
        row = {"period_end": end, "fiscal_year": label}
        for name, table in {**flows, **stock, "eps_diluted": eps, "diluted_shares": diluted}.items():
            fact = table.get(end)
            row[name] = None if fact is None else fact["val"]
            if fact is not None:
                sources.append({"metric": name, "period_end": end, "value": fact["val"],
                                "tag": fact["tag"], "form": fact.get("form"),
                                "filed": fact.get("filed"), "accession": fact.get("accn")})
        row["debt"] = total_debt(debt, end)
        if row["gross_profit"] is None and None not in (row["revenue"], row["cost_of_revenue"]):
            row["gross_profit"] = row["revenue"] - row["cost_of_revenue"]
        rows.append(row)
    annual = pd.DataFrame(rows).set_index("period_end")
    numeric = [c for c in annual.columns if c != "fiscal_year"]
    annual[numeric] = annual[numeric].apply(pd.to_numeric, errors="coerce").astype(float)

    warnings = []
    last_end = ends[-1]
    interim = _interim_end(raw, last_end)
    last = rows[-1]
    if interim:
        ttm = {n: trailing_value(raw, tags, last_end, interim) for n, tags in FLOWS.items()}
        if ttm["gross_profit"] is None and None not in (ttm["revenue"], ttm["cost_of_revenue"]):
            ttm["gross_profit"] = ttm["revenue"] - ttm["cost_of_revenue"]
        ttm_end = interim
        if ttm["revenue"] is None and ttm["net_income"] is None:
            interim = None
    if not interim:
        ttm = {n: last.get(n) for n in FLOWS}
        ttm_end = last_end

    stock_all = {name: balances(raw, tags) for name, tags in BALANCES.items()}
    debt_all = {name: balances(raw, tags) for name, tags in DEBT_TAGS.items()}
    dates = set(stock_all["assets"]) | set(stock_all["equity"])
    balance_date = max((d for d in dates if d >= last_end), default=last_end)
    balance = {n: (t[balance_date]["val"] if balance_date in t else None) for n, t in stock_all.items()}
    balance["debt"] = total_debt(debt_all, balance_date)

    shares, shares_note = _share_count(raw)

    if _gap(date.today().isoformat(), last_end) > 550:
        warnings.append(f"The newest annual figures end {last_end}. They may be badly out of date.")
    for key, label in (("revenue", "revenue"), ("operating_income", "operating income"),
                       ("operating_cash_flow", "operating cash flow"), ("capex", "capital expenditure")):
        if last.get(key) is None:
            warnings.append(f"No {label} found for {last['fiscal_year']}; related figures show n/a.")
    if balance["debt"] is None:
        warnings.append("No debt figure found. Net debt assumes zero borrowings: check the balance sheet.")
    if balance["short_investments"] is None and annual["short_investments"].notna().any():
        warnings.append("Short-term investments were reported before but not in the latest balance sheet "
                        "data, so net debt may be overstated. Check the filing.")
    counts = annual["diluted_shares"].dropna()
    if len(counts) > 1 and (counts.pct_change().abs() > 0.4).any():
        warnings.append("Share count jumps by more than 40% in one year. This may be a stock split that "
                        "older filings have not restated, so per-share history may not be comparable.")

    return Company(ticker=ticker, name=raw.get("entityName", ticker), cik=cik, annual=annual,
                   ttm=ttm, ttm_end=ttm_end, balance=balance, balance_date=balance_date,
                   shares=shares, shares_note=shares_note, sources=sources, warnings=warnings)
