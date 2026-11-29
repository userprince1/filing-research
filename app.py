"""Filing Research web app. Run with: streamlit run app.py"""
import json
import re
from dataclasses import replace

import pandas as pd
import streamlit as st

from research import ai, pipeline, report, sample, sec
from research.analysis import MULTIPLE_FORMATS, RATIO_LABELS, flags, multiples, ratios, snapshot
from research.excel import build_workbook
from research.financials import DataError, build_company
from research.formats import money, pct, price
from research.model import ModelError, default_assumptions, implied_growth, scenarios, sensitivity, value

MAX_COMPANIES = 6
COLOURS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17"]
LIVE, DEMO, UPLOAD = "Live SEC filings", "Demo (fictional companies)", "Upload SEC data file"

st.set_page_config(page_title="Filing Research", page_icon="📊", layout="wide")


def secret(name: str) -> str:
    try:
        return str(st.secrets.get(name, ""))
    except Exception:  # no secrets file at all
        return ""


def safe(text: str) -> str:
    """Streamlit reads $...$ as maths, so escape dollar signs."""
    return str(text).replace("$", "\\$")


@st.cache_data(ttl=24 * 3600, show_spinner=False)
def ticker_directory(contact):
    return sec.SecClient(contact).tickers()


@st.cache_data(ttl=6 * 3600, max_entries=24, show_spinner=False)
def live_company(ticker, contact):
    return pipeline.load_live(ticker, sec.SecClient(contact), ticker_directory(contact))


# ---------- sidebar ----------
with st.sidebar:
    st.header("Research setup")
    has_contact = bool(secret("SEC_CONTACT"))
    source = st.radio("Data source", [LIVE, DEMO, UPLOAD], index=0 if has_contact else 1)
    contact, upload, tickers_text = secret("SEC_CONTACT"), None, ""
    if source == LIVE:
        if not has_contact:
            contact = st.text_input("Your email (the SEC requires it)", placeholder="name@example.com")
        tickers_text = st.text_input("US tickers, up to 6", "AAPL, MSFT")
    elif source == DEMO:
        tickers_text = st.text_input("Demo tickers", ", ".join(sample.PROFILES))
    else:
        st.caption("Open `https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json` in your browser "
                   "(10-digit company number), save the page, and upload it here.")
        upload = st.file_uploader("Company facts JSON", type="json", accept_multiple_files=True)
    run = st.button("Run research", type="primary", width="stretch")

    st.divider()
    stored_key = secret("GEMINI_API_KEY")
    if stored_key:
        st.caption("AI: using the Gemini key saved in the app's secrets.")
        api_key = stored_key
    else:
        api_key = st.text_input("Gemini API key (optional, for AI analysis)", type="password",
                                help="Free from aistudio.google.com. Use a project without billing.")
    st.caption("Without a key everything works except the AI-written commentary.")

# ---------- collect ----------
if run:
    companies, errors = {}, []
    if source == UPLOAD:
        for file in (upload or [])[:MAX_COMPANIES]:
            try:
                raw = json.load(file)
                name = re.sub(r"[^A-Za-z0-9]+", " ", str(raw.get("entityName", file.name))).strip()
                label = stem = (name.split() or ["UPLOAD"])[0].upper()
                copy = 2
                while label in companies:
                    label, copy = f"{stem}{copy}", copy + 1
                company = build_company(raw, label)
                company.name = str(raw.get("entityName", label))
                company.warnings.append("Uploaded data: industry and filing text are not loaded, so check "
                                        "the cash-flow model suits this business.")
                companies[label] = company
            except (ValueError, KeyError, TypeError, AttributeError, DataError) as exc:
                errors.append(f"{file.name}: could not be read ({exc})")
        if not upload:
            errors.append("Choose at least one file first.")
    else:
        wanted = list(dict.fromkeys(sec.normalise_ticker(t) for t in re.split(r"[,\s]+", tickers_text) if t))
        if len(wanted) > MAX_COMPANIES:
            errors.append(f"Only the first {MAX_COMPANIES} tickers were used.")
        for ticker in wanted[:MAX_COMPANIES]:
            with st.spinner(f"Collecting filings for {ticker}..."):
                try:
                    companies[ticker] = (pipeline.load_demo(ticker) if source == DEMO
                                         else live_company(ticker, contact))
                except (sec.SecError, DataError) as exc:
                    errors.append(f"{ticker}: {exc}")
        if not wanted:
            errors.append("Enter at least one ticker.")
    # a new run replaces old results, assumptions and AI text
    for key in list(st.session_state):
        if key.startswith("w_"):
            del st.session_state[key]
    st.session_state.update(companies=companies, errors=errors, inputs={}, notes={}, prices={}, ai={})
    st.session_state.pop("comparison_ai", None)

st.title("Filing Research")
st.caption("Company filings → analysis → financial model → comparison → research note")
for message in st.session_state.get("errors", []):
    st.error(safe(message))

companies = st.session_state.get("companies", {})
if not companies:
    st.info("Choose a data source in the sidebar and press **Run research**. "
            "The demo works immediately with no setup.")
    st.stop()
if any(c.demo for c in companies.values()):
    st.warning("Demo mode: these companies and all their figures are invented.")

inputs = st.session_state.setdefault("inputs", {})
notes = st.session_state.setdefault("notes", {})
ai_store = st.session_state.setdefault("ai", {})
prices = st.session_state.setdefault("prices", {})  # widgets forget values for hidden companies
tables = {t: ratios(c.annual) for t, c in companies.items()}
found = {t: flags(c, tables[t]) for t, c in companies.items()}


def model_for(ticker):
    """Current assumptions for a company (user's edits if any), or (None, reason)."""
    if ticker not in inputs:
        try:
            inputs[ticker], notes[ticker] = default_assumptions(companies[ticker])
        except ModelError as exc:
            return None, str(exc)
    return inputs[ticker], ""


def number(label, key, current, step=0.5, **kwargs):
    if key not in st.session_state:
        st.session_state[key] = float(current)
    return st.number_input(label, step=float(step), key=key, **kwargs)


ticker = st.selectbox("Company", list(companies), format_func=lambda t: f"{t} · {companies[t].name}")
company, table = companies[ticker], tables[ticker]
overview, financials, modelling, compare, research = st.tabs(
    ["Overview", "Financials", "Model & valuation", "Compare", "Research report"])

# ---------- overview ----------
with overview:
    for warning in company.warnings:
        st.warning(safe(warning))
    t = company.ttm
    cols = st.columns(4)
    revenue = t.get("revenue")
    cols[0].metric("Revenue, trailing 12m", money(revenue))
    cols[1].metric("Operating income", money(t.get("operating_income")))
    cols[2].metric("Net income", money(t.get("net_income")))
    fcf = (None if None in (t.get("operating_cash_flow"), t.get("capex"))
           else t["operating_cash_flow"] - t["capex"])
    cols[3].metric("Free cash flow", money(fcf))
    st.caption(f"Trailing figures to {company.ttm_end}. Balance sheet at {company.balance_date}.")
    left, right = st.columns(2)
    for column, level, title in ((left, "strength", "Strengths"), (right, "watch", "Things to check")):
        with column:
            st.subheader(title)
            items = [(h, d) for lv, h, d in found[ticker] if lv == level]
            for heading, detail in items:
                st.markdown(safe(f"**{heading}.** {detail}"))
            if not items:
                st.write("None triggered by the rules.")
    if company.filings:
        st.subheader("Recent filings")
        st.dataframe(pd.DataFrame(company.filings), hide_index=True, width="stretch",
                     column_config={"url": st.column_config.LinkColumn("Document", display_text="Open")})
    for name, text in company.sections.items():
        if text:
            with st.expander(f"Filing text: {name}"):
                st.text(text[:20_000])

# ---------- financials ----------
with financials:
    years = list(company.annual["fiscal_year"])
    c1, c2 = st.columns(2)
    with c1:
        st.subheader("Revenue and profit ($ billions)")
        chart = pd.DataFrame({"Revenue": company.annual["revenue"].values / 1e9,
                              "Operating income": company.annual["operating_income"].values / 1e9},
                             index=years)
        st.bar_chart(chart, color=COLOURS[:2], stack=False)
    with c2:
        st.subheader("Margins (%)")
        chart = pd.DataFrame({"Gross": table["gross_margin"].values * 100,
                              "Operating": table["operating_margin"].values * 100,
                              "Free cash flow": table["fcf_margin"].values * 100}, index=years)
        st.line_chart(chart, color=COLOURS[:3])
    st.subheader("Ratios")
    st.dataframe(pd.DataFrame({y: [fmt(table[k].iloc[i]) for k, (_, fmt) in RATIO_LABELS.items()]
                               for i, y in enumerate(years)},
                              index=[label for label, _ in RATIO_LABELS.values()]), width="stretch")
    st.subheader("Filed figures")
    filed = company.annual.drop(columns="fiscal_year")
    st.dataframe(pd.DataFrame(
        {y: [("n/a" if pd.isna(v) else f"{v:,.2f}") if k == "eps_diluted"
             else ("n/a" if pd.isna(v) else f"{v / 1e6:,.0f}") for k, v in filed.iloc[i].items()]
         for i, y in enumerate(years)},
        index=[c.replace("_", " ").capitalize() for c in filed.columns]), width="stretch")
    st.caption("Millions, except earnings per share in dollars. The Excel export lists the tag and filing "
               "behind each figure.")

# ---------- model ----------
with modelling:
    assumptions, reason = model_for(ticker)
    key = f"w_{ticker}_"
    share_price = prices[ticker] = number(
        "Share price today ($). Optional; enter it yourself", key + "price", prices.get(ticker, 0.0),
        step=1.0, min_value=0.0, format="%.2f")
    if assumptions is None:
        st.info(safe(reason))
        if share_price:
            m = multiples(company, share_price)
            st.dataframe(pd.DataFrame({"Value": [MULTIPLE_FORMATS[k](v) for k, v in m.items()]}, index=list(m)))
    else:
        with st.expander("How the starting assumptions were set", expanded=False):
            for note in notes[ticker]:
                st.markdown(safe(f"- {note}"))
        cols = st.columns(3)
        percent_fields = [
            ("growth_start", "Growth, year 1 (%)"), ("growth_end", "Growth, year 5 (%)"),
            ("wacc", "Discount rate (%)"), ("margin_start", "Operating margin, year 1 (%)"),
            ("margin_end", "Operating margin, year 5 (%)"), ("terminal_growth", "Terminal growth (%)"),
            ("tax", "Tax rate (%)"), ("da_pct", "D&A (% of revenue)"),
            ("capex_pct", "Capital spending (% of revenue)"), ("nwc_pct", "Working capital (% of new revenue)"),
        ]
        changes = {}
        for i, (name, label) in enumerate(percent_fields):
            with cols[i % 3]:
                current = round(getattr(assumptions, name) * 100, 2)
                entered = number(label, key + name, current)
                if abs(entered - current) > 1e-9:  # keep full precision unless edited
                    changes[name] = entered / 100
        for i, (name, label) in enumerate((("net_debt", "Net debt ($ millions)"), ("shares", "Shares (millions)")), 1):
            with cols[i % 3]:
                current = round(getattr(assumptions, name) / 1e6, 2)
                entered = number(label, key + name, current, step=10.0)
                if abs(entered - current) > 1e-9:
                    changes[name] = entered * 1e6
        assumptions = inputs[ticker] = replace(assumptions, **changes)
        st.caption(safe(f"Share count basis: {company.shares_note}."))
        try:
            result = value(assumptions)
        except ModelError as exc:
            st.error(safe(str(exc)))
        else:
            for warning in result["warnings"]:
                st.warning(safe(warning))
            cols = st.columns(4)
            cols[0].metric("Value per share (base)", price(result["per_share"]))
            cols[1].metric("Enterprise value", money(result["enterprise_value"]))
            cols[2].metric("Equity value", money(result["equity_value"]))
            if share_price:
                cols[3].metric("Model vs price", pct(result["per_share"] / share_price - 1))
                growth = implied_growth(assumptions, share_price)
                st.markdown(safe(
                    f"**Reverse view:** {price(share_price)} matches the model at {pct(growth)} revenue growth "
                    "a year for five years." if growth is not None else
                    "**Reverse view:** no growth rate between -50% and 100% reproduces that price."))
                m = multiples(company, share_price, assumptions.shares, assumptions.net_debt)
                st.dataframe(pd.DataFrame({"At this price": [MULTIPLE_FORMATS[k](v) for k, v in m.items()]},
                                          index=list(m)))
            st.subheader("Scenarios")
            st.dataframe(pd.DataFrame([
                {"Scenario": n, "Growth Y1": pct(c["assumptions"].growth_start),
                 "Growth Y5": pct(c["assumptions"].growth_end),
                 "Margin Y5": pct(c["assumptions"].margin_end), "Value per share": price(c["per_share"])}
                for n, c in scenarios(assumptions).items()]), hide_index=True, width="stretch")
            st.subheader("Forecast ($ millions)")
            forecast = result["table"]
            shown = {}
            for year, row in forecast.iterrows():
                shown[f"Year {year}"] = [pct(row["growth"]), f"{row['revenue'] / 1e6:,.0f}",
                                         pct(row["operating_margin"])] + [
                    f"{row[c] / 1e6:,.0f}" for c in ("operating_income", "tax", "da", "capex",
                                                     "working_capital", "fcf", "present_value")]
            st.dataframe(pd.DataFrame(shown, index=[
                "Revenue growth", "Revenue", "Operating margin", "Operating income", "Tax", "D&A",
                "Capital spending", "Extra working capital", "Free cash flow", "Present value"]), width="stretch")
            st.subheader("Sensitivity: value per share")
            grid = sensitivity(assumptions)
            grid.index = [f"Rate {pct(w)}" for w in grid.index]
            grid.columns = [f"Growth {pct(g)}" for g in grid.columns]
            st.dataframe(grid.apply(lambda col: col.map(price)), width="stretch")


def price_of(t):
    return prices.get(t, 0.0)


def note_for(t, with_ai=True):
    a, why = model_for(t)
    saved = ai_store.get(t) if with_ai else None
    # AI text is only attached while the inputs it was written from are unchanged
    current = report.build_report(companies[t], tables[t], found[t], a, price_of(t) or None, why)
    if saved and saved["basis"] == current:
        return report.build_report(companies[t], tables[t], found[t], a, price_of(t) or None, why,
                                   saved["text"], saved["model"], saved["unverified"]), current, False
    return current, current, bool(saved)


def models_to_try():
    chosen = secret("GEMINI_MODEL")
    return [chosen] + ai.MODELS if chosen else ai.MODELS


# ---------- compare ----------
with compare:
    if len(companies) < 2:
        st.info("Run research on two or more tickers to compare them.")
    else:
        rows = {}
        for t, c in companies.items():
            data = snapshot(c, tables[t])
            a, _ = model_for(t)
            p = price_of(t)
            m = multiples(c, p, a.shares if a else None, a.net_debt if a else None)
            for k, fmt in MULTIPLE_FORMATS.items():
                data[k] = fmt(m.get(k))
            data["Share price entered"] = price(p) if p else "n/a"
            try:
                data["Model value per share"] = price(value(a)["per_share"]) if a else "n/a"
            except ModelError:
                data["Model value per share"] = "n/a"
            rows[t] = data
        comparison = pd.DataFrame(rows)
        st.dataframe(comparison, width="stretch", height=36 * (len(comparison) + 1) + 4)
        st.caption("Enter each company's share price on the Model tab to fill in valuation multiples. "
                   "Fiscal years and period ends differ between companies.")
        names = list(companies)
        for column, (key_name, title) in zip(st.columns(2), (("operating_margin", "Operating margin (%)"),
                                                             ("revenue_growth", "Revenue growth (%)"))):
            with column:
                st.subheader(title)
                chart = pd.concat({t: pd.Series(tables[t][key_name].values * 100,
                                                index=list(companies[t].annual["fiscal_year"]))
                                   for t in names}, axis=1).sort_index()
                st.line_chart(chart[names], color=COLOURS[:len(names)])
        st.download_button("Download comparison (CSV)", comparison.to_csv().encode(), "comparison.csv", "text/csv")
        source_text = report.table(["Measure"] + names,
                                   [[i] + list(r) for i, r in comparison.iterrows()])
        if st.button("Write AI comparison", disabled=not api_key):
            prompt = f"{ai.COMPARE_TASK}\n<figures>\n{source_text}\n</figures>"
            with st.spinner("Writing..."):
                try:
                    text, used = ai.generate(api_key, prompt, models_to_try())
                    text = report.clean_ai_text(text)
                    st.session_state["comparison_ai"] = (source_text, text, used,
                                                         ai.unverified_figures(text, prompt))
                except ai.AIError as exc:
                    st.error(safe(str(exc)))
        saved = st.session_state.get("comparison_ai")
        if saved and saved[0] == source_text:
            st.markdown(safe(saved[1]))
            st.caption(f"Written by {saved[2]}. It can be wrong.")
            if saved[3]:
                st.warning(safe("Not found in the source figures, so check: " + ", ".join(saved[3])))

# ---------- research report ----------
with research:
    cols = st.columns([1, 3])
    write = cols[0].button("Write AI analysis", type="primary", disabled=not api_key)
    cols[1].caption("Sends public figures, filing excerpts and your assumptions to Google. Free-tier content "
                    "may be used to improve Google's products." if api_key else
                    "Add a Gemini key in the sidebar to include AI-written analysis.")
    if write:
        _, basis, _ = note_for(ticker, with_ai=False)
        prompt = ai.company_prompt(company, basis)
        with st.spinner("Reading the filing and writing..."):
            try:
                text, used = ai.generate(api_key, prompt, models_to_try())
                text = report.clean_ai_text(text)
                ai_store[ticker] = {"text": text, "model": used, "basis": basis,
                                    "unverified": ai.unverified_figures(text, prompt)}
            except ai.AIError as exc:
                st.error(safe(str(exc)))
    note, _, stale = note_for(ticker)
    if stale:
        st.info("Assumptions or price changed since the AI analysis was written. Write it again to include it.")
    a, _ = model_for(ticker)
    d1, d2, d3 = st.columns(3)
    d1.download_button("Report (web page)", report.to_html(note, f"{ticker} research note").encode(),
                       f"{ticker}_research.html", "text/html", width="stretch")
    d2.download_button("Report (Markdown)", note.encode(), f"{ticker}_research.md", "text/markdown",
                       width="stretch")
    d3.download_button("Excel model", build_workbook(company, table, a, price_of(ticker) or None),
                       f"{ticker}_model.xlsx",
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", width="stretch")
    st.markdown(safe(note))
