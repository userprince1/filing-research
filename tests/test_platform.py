"""Offline tests. Run with: pytest"""
import io
import shutil
import subprocess
from dataclasses import replace

import openpyxl
import pandas as pd
import pytest

from research import ai, pipeline, report, sample, sec
from research.analysis import flags, multiples, ratios, snapshot
from research.excel import build_workbook
from research.financials import DataError, build_company
from research.model import (Assumptions, ModelError, default_assumptions, implied_growth, project,
                            scenarios, sensitivity, value)


def fact(end, val, start=None, form="10-K", filed="2025-02-01"):
    row = {"end": end, "val": val, "form": form, "filed": filed, "accn": "x"}
    if start:
        row["start"] = start
    return row


def facts(**tags):
    return {"cik": 1, "entityName": "Test Co",
            "facts": {"us-gaap": {t: {"units": {"USD": rows}} for t, rows in tags.items()}}}


BASE = Assumptions(base_revenue=1000, growth_start=0.10, growth_end=0.10, margin_start=0.20,
                   margin_end=0.20, tax=0.25, da_pct=0.05, capex_pct=0.05, nwc_pct=0.0, wacc=0.10,
                   terminal_growth=0.02, net_debt=100, shares=10)


# ---------- extraction ----------
def test_periods_come_from_dates_and_latest_filing_wins():
    # Real shape of SEC data: Apple's revenue, where later 10-Ks repeat earlier years.
    rows = [
        {**fact("2024-09-28", 391_035, "2023-10-01", filed="2024-11-01"), "fy": 2024},
        {**fact("2024-09-28", 391_035, "2023-10-01", filed="2025-10-31"), "fy": 2025},
        {**fact("2025-09-27", 416_161, "2024-09-29", filed="2025-10-31"), "fy": 2025},
        fact("2023-12-30", 119_575, "2023-10-01", filed="2024-11-01"),  # a quarter inside a 10-K
    ]
    company = build_company(facts(RevenueFromContractWithCustomerExcludingAssessedTax=rows), "AAPL")
    assert list(company.annual["revenue"]) == [391_035, 416_161]
    assert list(company.annual["fiscal_year"]) == ["FY2024", "FY2025"]


def test_restatement_and_tag_change_are_handled():
    old = [fact("2023-12-31", 100, "2023-01-01", filed="2024-02-01"),
           fact("2023-12-31", 90, "2023-01-01", filed="2025-02-01")]
    new = [fact("2024-12-31", 120, "2024-01-01")]
    company = build_company(facts(SalesRevenueNet=old, Revenues=new), "T")
    assert list(company.annual["revenue"]) == [90, 120]


def test_trailing_twelve_months():
    revenue = [fact("2024-12-31", 1000, "2024-01-01"),
               fact("2025-06-30", 600, "2025-01-01", "10-Q", "2025-08-01"),
               fact("2025-06-30", 320, "2025-04-01", "10-Q", "2025-08-01"),  # quarter only: ignore
               fact("2024-06-30", 450, "2024-01-01", "10-Q", "2025-08-01")]
    company = build_company(facts(Revenues=revenue), "T")
    assert company.ttm["revenue"] == 1000 + 600 - 450
    assert company.ttm_end == "2025-06-30"
    assert company.ttm["capex"] is None  # never filled in with a guess


@pytest.mark.parametrize("tags, expected", [
    (dict(LongTermDebtNoncurrent=80, LongTermDebtCurrent=10, CommercialPaper=5), 95),
    (dict(LongTermDebtNoncurrent=80, DebtCurrent=15, LongTermDebtCurrent=10, CommercialPaper=5), 95),
    (dict(LongTermDebt=90, LongTermDebtCurrent=10), 90),
    (dict(LongTermDebt=90, ShortTermBorrowings=5, CommercialPaper=5), 95),
    (dict(), None),
])
def test_debt_is_not_double_counted(tags, expected):
    rows = {t: [fact("2024-12-31", v)] for t, v in tags.items()}
    company = build_company(facts(Revenues=[fact("2024-12-31", 100, "2024-01-01")], **rows), "T")
    assert company.balance["debt"] == expected
    if expected is None:
        assert any("No debt figure" in w for w in company.warnings)


def test_unsupported_filers_get_a_clear_error():
    with pytest.raises(DataError, match="IFRS"):
        build_company({"facts": {"ifrs-full": {}}}, "T")
    with pytest.raises(DataError):
        build_company(facts(Assets=[fact("2024-12-31", 1)]), "T")


def test_sparse_company_does_not_crash():
    company = build_company(facts(NetIncomeLoss=[fact("2024-12-31", -5, "2024-01-01")]), "T")
    table = ratios(company.annual)
    flags(company, table)
    snapshot(company, table)
    with pytest.raises(ModelError):
        default_assumptions(company)
    note = report.build_report(company, table, [], model_message="no data")
    assert "No valuation: no data" in note and "nan" not in note.lower().split()
    assert build_workbook(company, table)


def test_year_labels_stay_unique_around_new_year():
    rows = [fact("2022-01-01", 10, "2021-01-03"), fact("2022-12-31", 11, "2022-01-02"),
            fact("2023-12-30", 12, "2023-01-01")]
    company = build_company(facts(Revenues=rows), "T")
    assert list(company.annual["fiscal_year"]) == ["FY2021", "FY2022", "FY2023"]


def test_debt_securities_count_as_short_term_investments():
    company = build_company(facts(Revenues=[fact("2024-12-31", 100, "2024-01-01")],
                                  DebtSecuritiesCurrent=[fact("2024-12-31", 7)]), "T")
    assert company.balance["short_investments"] == 7


def test_year_end_gap_is_filled_from_a_later_quarterly_report():
    company = build_company(facts(Revenues=[fact("2024-12-31", 100, "2024-01-01")],
                                  DebtSecuritiesCurrent=[fact("2024-12-31", 9, form="10-Q")]), "T")
    assert company.annual["short_investments"].iloc[-1] == 9


# ---------- model ----------
def test_valuation_matches_hand_calculation():
    revenue, flows = 1000, []
    for _ in range(5):
        revenue *= 1.10
        flows.append(revenue * 0.20 * 0.75)
    enterprise = sum(f / 1.1 ** i for i, f in enumerate(flows, 1)) + flows[-1] * 1.02 / 0.08 / 1.1 ** 5
    result = value(BASE)
    assert result["enterprise_value"] == pytest.approx(enterprise)
    assert result["per_share"] == pytest.approx((enterprise - 100) / 10)


def test_model_guards_and_helpers():
    with pytest.raises(ModelError):
        value(replace(BASE, wacc=0.02))
    with pytest.raises(ModelError):
        value(replace(BASE, shares=0))
    with pytest.raises(ModelError):
        value(replace(BASE, wacc=-1.0, terminal_growth=-2.0))
    cases = scenarios(BASE)
    assert cases["Bear"]["per_share"] < cases["Base"]["per_share"] < cases["Bull"]["per_share"]
    assert sensitivity(BASE).iloc[2, 2] == pytest.approx(value(BASE)["per_share"])
    assert implied_growth(BASE, value(BASE)["per_share"]) == pytest.approx(0.10, abs=1e-6)
    assert implied_growth(BASE, 1e12) is None
    assert project(replace(BASE, margin_start=-0.1, margin_end=-0.1))["tax"].sum() == 0


# ---------- full demo run ----------
@pytest.mark.parametrize("ticker", list(sample.PROFILES))
def test_demo_end_to_end(ticker):
    company = pipeline.load_demo(ticker)
    table = ratios(company.annual)
    assert len(table) == 6
    last = company.annual.iloc[-1]
    assert last["assets"] == pytest.approx(last["liabilities"] + last["equity"], abs=2)
    assumptions, _ = default_assumptions(company)
    assert value(assumptions)["per_share"] == value(assumptions)["per_share"]
    assert multiples(company, 20.0)["Market value"] == pytest.approx(20 * company.shares)
    note = report.build_report(company, table, flags(company, table), assumptions, 20.0)
    assert "FICTIONAL" in note and "| Bear |" in note
    assert "<table>" in report.to_html(note, ticker)


def test_financial_companies_get_no_cash_flow_model():
    company = pipeline.load_demo("DEMOA")
    company.sic = "6022"
    with pytest.raises(ModelError, match="bank"):
        default_assumptions(company)


@pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice not installed")
@pytest.mark.parametrize("ticker", list(sample.PROFILES))
def test_excel_formulas_agree_with_python(ticker, tmp_path):
    company = pipeline.load_demo(ticker)
    assumptions, _ = default_assumptions(company)
    book = tmp_path / "model.xlsx"
    book.write_bytes(build_workbook(company, ratios(company.annual), assumptions, 25.0))
    subprocess.run(["soffice", "--headless", "--convert-to", "xlsx", "--outdir", str(tmp_path / "calc"),
                    str(book)], check=True, capture_output=True, timeout=180)
    wb = openpyxl.load_workbook(tmp_path / "calc" / "model.xlsx", data_only=True)
    expected = value(assumptions)
    assert wb["Model"]["B22"].value == pytest.approx(expected["per_share"], rel=1e-9)
    assert wb["Model"]["B19"].value * 1e6 == pytest.approx(expected["enterprise_value"], rel=1e-9)
    grid = sensitivity(assumptions)
    for i in range(5):
        for j in range(5):
            assert wb["Sensitivity"].cell(i + 3, j + 2).value == pytest.approx(grid.iloc[i, j], rel=1e-9)
    errors = [c.coordinate for ws in wb for row in ws for c in row
              if isinstance(c.value, str) and c.value.startswith(("#", "Err:"))]
    assert not errors


# ---------- SEC collection ----------
FILING = ("<html><body><div style='display:none'>HIDDEN</div>"
          "<p>Item 1A. Risk Factors</p><p>12</p><p>Item 1B. Unresolved Staff Comments</p>"
          "<p>Item 7. Management's Discussion and Analysis</p><p>30</p><p>Item 8. Statements</p>"
          "<table><tr><td>Item&#160;1A.</td><td>Risk Factors</td></tr></table>"
          + "<p>Supply may be disrupted. See Item 7 for more.</p>" * 30 +
          "<p>Item 1B. Unresolved Staff Comments</p><p>None.</p>"
          "<p>Item 7. Management&#8217;s Discussion and Analysis</p>"
          + "<div><span>Sales ro</span><span>se on volume.</span></div>" * 40 +
          "<p>Item 7A. Market Risk</p></body></html>")


def test_filing_sections_skip_table_of_contents():
    sections = sec.filing_sections(FILING)
    assert sections["Risk factors"].count("Supply may be disrupted") == 30
    assert sections["Management discussion"].count("Sales rose on volume") == 40
    assert "HIDDEN" not in sec.html_to_text(FILING)


class Response:
    def __init__(self, status=200, payload=None, content=b"{}"):
        self.status_code, self.payload, self.content = status, payload, content

    def json(self):
        return self.payload


class Session:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.responses.pop(0)

    post = get


def test_sec_client_identifies_itself_and_explains_refusals():
    with pytest.raises(sec.SecError, match="email"):
        sec.SecClient("nobody")
    session = Session(Response(403))
    with pytest.raises(sec.SecError, match="refused"):
        sec.SecClient("me@example.com", session).tickers()
    assert "me@example.com" in session.calls[0][1]["headers"]["User-Agent"]


def test_live_pipeline_with_stand_in_sec():
    class Client:
        def company_facts(self, cik):
            return sample.sample_facts("DEMOC")

        def submissions(self, cik):
            return {"sic": "3560", "sicDescription": "Machinery", "filings": {"recent": {
                "accessionNumber": ["0000000001-25-000001"], "form": ["10-K"],
                "filingDate": ["2025-02-01"], "reportDate": ["2024-12-31"],
                "primaryDocument": ["a.htm"]}}}

        def document(self, url):
            assert url == "https://www.sec.gov/Archives/edgar/data/42/000000000125000001/a.htm"
            return FILING

    company = pipeline.load_live("brk.b", Client(), {"BRK-B": {"cik": 42, "name": "Stand-in"}})
    assert company.ticker == "BRK-B" and company.sections["Risk factors"] and not company.demo
    with pytest.raises(DataError):
        pipeline.load_live("ZZZ", Client(), {})


# ---------- AI ----------
def reply(text):
    return {"candidates": [{"content": {"parts": [{"text": "thinking", "thought": True}, {"text": text}]},
                            "finishReason": "STOP"}]}


def test_ai_falls_back_to_the_next_model():
    session = Session(Response(404, {"error": {"message": "model not found"}}), Response(200, reply("Done")))
    assert ai.generate("key", "p", ["old", "new"], session) == ("Done", "new")
    assert "key" not in session.calls[0][0]  # sent in a header, never in the address


def test_ai_stops_on_bad_key_and_reports_exhausted_quota():
    with pytest.raises(ai.AIError, match="rejected"):
        ai.generate("bad", "p", ["a", "b"], Session(Response(400, {"error": {"message": "API key not valid"}})))
    with pytest.raises(ai.AIError, match="quota"):
        ai.generate("k", "p", ["a"], Session(Response(429, {"error": {"message": "limit"}})))


def test_unverified_figures():
    source = "Revenue $416.2B, margin 31.97%, leverage 2.4x, fell -3.0%"
    good = "Revenue was $416 billion with a 32% margin, 2.4x leverage and a 3% decline."
    assert ai.unverified_figures(good, source) == []
    assert ai.unverified_figures("Revenue was $512B and margin 45%.", source) == ["$512B", "45%"]


def test_ai_text_and_html_are_made_safe():
    dirty = "# Big\n![x](http://evil/?q=1) [click](javascript:alert(1)) <img src=x onerror=alert(1)>"
    clean = report.clean_ai_text(dirty)
    assert "evil" not in clean and "javascript" not in clean and "<img" not in clean
    assert clean.startswith("### Big")
    assert "evil" not in report.clean_ai_text("see http://evil.example/x")
    assert "<script>" not in report.to_html("<script>alert(1)</script>", "<t>")
