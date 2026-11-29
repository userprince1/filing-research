"""Collects public data from SEC EDGAR.

No API key is needed. The SEC asks automated users to identify themselves with a
contact address and to stay under 10 requests per second.
"""
import re
import threading
import time

import warnings

import requests
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

# Inline XBRL filings are XHTML; the HTML parser reads them correctly.
warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}"

MAX_BYTES = 40_000_000  # free hosting has limited memory
LISTED_FORMS = ("10-K", "10-Q", "8-K", "10-K/A", "10-Q/A", "20-F", "40-F")


class SecError(Exception):
    """A problem collecting data, worded for the person using the app."""


def valid_contact(contact: str) -> bool:
    return bool(re.search(r"[^@\s]+@[^@\s]+\.[^@\s]+", contact or ""))


class SecClient:
    min_interval = 0.15  # seconds between requests, shared by every visitor
    _lock = threading.Lock()
    _last_request = 0.0

    def __init__(self, contact: str, session=None):
        if not valid_contact(contact):
            raise SecError("The SEC requires a contact email address. Add yours in the sidebar.")
        self.session = session or requests.Session()
        safe = contact.strip().encode("ascii", "ignore").decode()
        self.headers = {"User-Agent": f"FilingResearch {safe}", "Accept-Encoding": "gzip, deflate"}

    def _wait(self):
        with SecClient._lock:
            delay = self.min_interval - (time.monotonic() - SecClient._last_request)
            if delay > 0:
                time.sleep(delay)
            SecClient._last_request = time.monotonic()

    def _get(self, url: str):
        problem = "no response"
        for attempt in range(3):
            self._wait()
            try:
                response = self.session.get(url, headers=self.headers, timeout=60)
            except requests.RequestException as exc:
                problem = type(exc).__name__
            else:
                if response.status_code == 200:
                    if len(response.content) > MAX_BYTES:
                        raise SecError("That SEC file is too large to process on free hosting.")
                    return response
                if response.status_code == 404:
                    raise SecError("The SEC has no data at this address for this company.")
                if response.status_code == 403:
                    raise SecError(
                        "The SEC refused the request (403). Check your contact email. Shared cloud "
                        "servers are sometimes blocked; if so, use 'Upload SEC data file' or run the app "
                        "on your own computer."
                    )
                problem = f"HTTP {response.status_code}"
            if attempt < 2:
                time.sleep(2 ** attempt)
        raise SecError(f"Could not reach the SEC ({problem}). Try again in a few minutes.")

    def _json(self, url: str):
        try:
            return self._get(url).json()
        except ValueError as exc:
            raise SecError("The SEC returned an unreadable response. Try again shortly.") from exc

    def tickers(self) -> dict:
        return parse_tickers(self._json(TICKERS_URL))

    def company_facts(self, cik: int) -> dict:
        return self._json(FACTS_URL.format(cik=cik))

    def submissions(self, cik: int) -> dict:
        return self._json(SUBMISSIONS_URL.format(cik=cik))

    def document(self, url: str) -> bytes:
        return self._get(url).content


def parse_tickers(raw: dict) -> dict:
    return {
        row["ticker"].upper(): {"cik": int(row["cik_str"]), "name": row["title"]}
        for row in raw.values()
    }


def normalise_ticker(ticker: str) -> str:
    return ticker.strip().upper().replace(".", "-")


def recent_filings(submissions: dict, cik: int, limit: int = 40) -> list:
    recent = submissions.get("filings", {}).get("recent", {})
    keys = ("accessionNumber", "form", "filingDate", "reportDate", "primaryDocument")
    out = []
    for accession, form, filed, period, document in zip(*(recent.get(k, []) for k in keys)):
        if form not in LISTED_FORMS or not document:
            continue
        out.append({
            "form": form,
            "filed": filed,
            "period": period,
            "url": ARCHIVE_URL.format(cik=cik, accession=accession.replace("-", ""), document=document),
        })
        if len(out) >= limit:
            break
    return out


BLOCK_TAGS = ("p", "div", "tr", "li", "br", "table", "h1", "h2", "h3", "h4", "h5", "h6")


def html_to_text(html) -> str:
    soup = BeautifulSoup(html, "lxml")
    hidden = soup.find_all(style=re.compile(r"display\s*:\s*none", re.I))
    for tag in soup(["script", "style", "ix:header"]) + hidden:
        if not tag.decomposed:
            tag.decompose()
    for tag in soup.find_all(BLOCK_TAGS):
        tag.insert_before("\n")
        tag.append("\n")
    for tag in soup.find_all(["td", "th"]):
        tag.append(" ")
    text = soup.get_text("").replace("\xa0", " ")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return re.sub(r"\s*\n\s*", "\n", text).strip()


def extract_section(text: str, start: str, end: str, max_chars: int = 60_000) -> str:
    """Return the longest span between a heading and the next one.

    The table of contents repeats every heading, so the longest match is the real section.
    """
    flags = re.I | re.M
    end_re = re.compile(end, flags)
    best = ""
    for match in re.finditer(start, text, flags):
        stop = end_re.search(text, match.end())
        chunk = text[match.start(): stop.start() if stop else match.start() + max_chars]
        if len(chunk) > len(best):
            best = chunk
    return best[:max_chars].strip() if len(best) > 500 else ""


def filing_sections(html) -> dict:
    text = html_to_text(html)
    sep = r"[\s.:\-–—|]*"
    return {
        "Risk factors": extract_section(
            text, rf"^\s*item\s*1a{sep}risk\s+factors", r"^\s*item\s*(1b|1c|2)\b"),
        "Management discussion": extract_section(
            text, rf"^\s*item\s*7{sep}management", r"^\s*item\s*(7a|8)\b"),
    }
