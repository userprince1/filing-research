"""Builds the research note. Numbers come from code; the AI section is clearly separated."""
import html
import re
from datetime import date

import markdown

from .analysis import MULTIPLE_FORMATS, RATIO_LABELS, multiples, snapshot
from .formats import count, money, pct, price
from .model import ModelError, implied_growth, scenarios, value

DEMO_WARNING = "**FICTIONAL DEMO DATA. This is not a real company and these are not real filings.**"
DISCLAIMER = ("This note is automated research for information only. It is not financial advice or a "
              "recommendation to buy or sell. Check figures against the original filings.")


def table(header, rows) -> str:
    def line(cells):
        return "| " + " | ".join(str(c).replace("|", "/") for c in cells) + " |"
    return "\n".join([line(header), line(["---"] * len(header))] + [line(r) for r in rows])


def history_table(company, ratio_table) -> str:
    years = list(company.annual["fiscal_year"])
    rows = [["Revenue"] + [money(v) for v in company.annual["revenue"]],
            ["Operating income"] + [money(v) for v in company.annual["operating_income"]],
            ["Net income"] + [money(v) for v in company.annual["net_income"]]]
    rows += [[label] + [fmt(v) for v in ratio_table[key]] for key, (label, fmt) in RATIO_LABELS.items()]
    return table(["Measure"] + years, rows)


def valuation_section(a, share_price) -> str:
    result = value(a)
    cases = scenarios(a)
    lines = [
        "These values are the output of the assumptions below, not a price target.",
        table(["Scenario", "Growth Y1 to Y5", "Year 5 operating margin", "Value per share"],
              [[n, f"{pct(c['assumptions'].growth_start)} to {pct(c['assumptions'].growth_end)}",
                pct(c["assumptions"].margin_end), price(c["per_share"])] for n, c in cases.items()]),
        table(["Assumption", "Value"], [
            ["Starting revenue", money(a.base_revenue)],
            ["Year 1 operating margin", pct(a.margin_start)],
            ["Tax rate", pct(a.tax)],
            ["D&A / revenue", pct(a.da_pct)],
            ["Capital spending / revenue", pct(a.capex_pct)],
            ["Discount rate", pct(a.wacc)],
            ["Terminal growth", pct(a.terminal_growth)],
            ["Net debt", money(a.net_debt)],
            ["Shares", count(a.shares)],
        ]),
        f"Base case enterprise value: {money(result['enterprise_value'])}. "
        f"Equity value: {money(result['equity_value'])}.",
    ]
    if share_price:
        growth = implied_growth(a, share_price)
        gap = result["per_share"] / share_price - 1
        lines.append(f"At a share price of {price(share_price)}, the base case is {pct(gap)} "
                     "relative to the price. " + (
                         f"The price matches the model if revenue grows {pct(growth)} a year for five years."
                         if growth is not None else
                         "No five-year growth rate between -50% and 100% reproduces that price."))
    lines += [f"- Caution: {w}" for w in result["warnings"]]
    return "\n\n".join(lines)


def build_report(company, ratio_table, found_flags, assumptions=None, share_price=None,
                 model_message="", ai_text="", ai_model="", unverified=None) -> str:
    parts = [f"# {company.name} ({company.ticker}): research note",
             f"Prepared {date.today():%d %B %Y}. Trailing figures to {company.ttm_end}; "
             f"balance sheet at {company.balance_date}."]
    if company.demo:
        parts.append(DEMO_WARNING)
    if company.sic_description:
        parts.append(f"Industry: {company.sic_description}.")
    parts += ["## Snapshot", table(["Measure", "Value"], [[k, v] for k, v in snapshot(company, ratio_table).items()])]
    if share_price:
        m = multiples(company, share_price,
                      shares=assumptions.shares if assumptions else None,
                      debt_less_cash=assumptions.net_debt if assumptions else None)
        if m:
            parts += [f"### Valuation multiples at {price(share_price)}",
                      table(["Multiple", "Value"], [[k, MULTIPLE_FORMATS[k](v)] for k, v in m.items()])]
    parts.append("## Rule-based findings")
    for level, heading in (("strength", "Strengths"), ("watch", "Things to check")):
        items = [f"- **{t}.** {d}" for lv, t, d in found_flags if lv == level]
        parts += [f"### {heading}", "\n".join(items) or "- None triggered by the rules."]
    if ai_text:
        parts += ["## AI analysis",
                  f"*Written by {ai_model} from the figures and filing excerpts. It can be wrong.*",
                  ai_text]
        if unverified:
            parts.append("**Check these figures:** they appear in the AI text but were not found in the "
                         "source material: " + ", ".join(unverified) + ".")
    parts += ["## Financial history", history_table(company, ratio_table), "## Valuation model"]
    if assumptions is not None:
        try:
            parts.append(valuation_section(assumptions, share_price))
        except ModelError as exc:
            parts.append(f"No valuation: {exc}")
    else:
        parts.append(f"No valuation: {model_message}")
    if company.warnings:
        parts += ["## Data limitations", "\n".join(f"- {w}" for w in company.warnings)]
    parts.append("## Sources")
    if company.demo:
        parts.append("Invented sample data generated by the app.")
    else:
        links = [f"- [{f['form']} filed {f['filed']}]({f['url']})" for f in company.filings
                 if f["form"] in ("10-K", "10-Q", "10-K/A", "10-Q/A")][:5]
        links.append(f"- [SEC XBRL company facts](https://data.sec.gov/api/xbrl/companyfacts/"
                     f"CIK{company.cik:010d}.json)")
        parts.append("\n".join(links))
    parts += ["---", DISCLAIMER]
    return "\n\n".join(parts) + "\n"


def clean_ai_text(text: str) -> str:
    """Remove links, images and raw HTML from model output (filing text could try to inject them)."""
    text = re.sub(r"!\[[^\]]*\](\([^)]*\)|\[[^\]]*\])?", "", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"^\s*\[[^\]]+\]:\s*\S+.*$", "", text, flags=re.M)
    text = re.sub(r"(https?://|www\.)\S+", "[link removed]", text)
    text = text.replace("<", "&lt;")
    # keep AI headings below the report's own section heading
    return re.sub(r"^#{1,6}[ \t]+", "### ", text, flags=re.M).strip()


STYLE = """body{font:15px/1.55 system-ui,sans-serif;max-width:900px;margin:32px auto;padding:0 16px;color:#191919;background:#fff}
h1{font-size:26px}h2{margin-top:32px;border-bottom:2px solid #1f3a5f;padding-bottom:4px}
table{border-collapse:collapse;width:100%;font-size:13px;display:block;overflow-x:auto}
th,td{border:1px solid #ddd;padding:5px 8px;text-align:right}th:first-child,td:first-child{text-align:left}
th{background:#f3f5f8}"""


def to_html(report: str, title: str) -> str:
    # Company names and filing text are outside data: neutralise any raw HTML before converting.
    body = markdown.markdown(re.sub(r"<(?!\s)", "&lt;", report), extensions=["tables"])
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>{html.escape(title)}</title><style>{STYLE}</style></head><body>{body}</body></html>")
