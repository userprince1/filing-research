"""One call from ticker to a fully collected company."""
from . import sample, sec
from .financials import DataError, build_company


def load_demo(ticker: str):
    ticker = sec.normalise_ticker(ticker)
    if ticker not in sample.PROFILES:
        raise DataError(f"Demo mode only knows {', '.join(sample.PROFILES)}.")
    company = build_company(sample.sample_facts(ticker), ticker)
    profile = sample.PROFILES[ticker]
    company.sic, company.sic_description, company.demo = profile["sic"], profile["industry"], True
    company.sections, company.sections_source = sample.sample_sections(ticker), "invented demo text"
    return company


def load_live(ticker: str, client: sec.SecClient, directory: dict):
    ticker = sec.normalise_ticker(ticker)
    if ticker not in directory:
        raise DataError(f"'{ticker}' is not in the SEC's ticker list.")
    cik = directory[ticker]["cik"]
    company = build_company(client.company_facts(cik), ticker)
    company.cik, company.name = cik, directory[ticker]["name"]
    # Filing list and text are useful but optional: figures still work without them.
    try:
        submissions = client.submissions(cik)
    except sec.SecError as exc:
        company.warnings.append(f"Filing list unavailable: {exc}")
        return company
    company.sic = str(submissions.get("sic") or "")
    company.sic_description = submissions.get("sicDescription") or ""
    company.filings = sec.recent_filings(submissions, cik)
    annual = next((f for f in company.filings if f["form"] == "10-K"), None)
    if annual is None:
        company.warnings.append("No recent 10-K found, so there is no filing text to analyse.")
        return company
    try:
        company.sections = sec.filing_sections(client.document(annual["url"]))
        company.sections_source = annual["url"]
    except sec.SecError as exc:
        company.warnings.append(f"10-K text unavailable: {exc}")
        return company
    for name, text in company.sections.items():
        if not text:
            company.warnings.append(f"Could not locate the '{name}' section in the latest 10-K.")
    return company
