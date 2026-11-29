# Filing Research

Enter US stock tickers. The app collects SEC filings, analyses them, builds a five-year
cash-flow model, compares the companies and writes a research note.

## Put it online for free

You need three free things: a GitHub account, a Streamlit Community Cloud account and
(only for AI commentary) a Gemini API key.

1. **GitHub.** Create a new repository. Choose "uploading an existing file", then drag in
   everything inside this folder (keep the `research` folder as a folder). Commit.
2. **Gemini key (optional).** At https://aistudio.google.com/apikey create a key in a project
   **without billing**. A billed project can charge you.
3. **Deploy.** At https://share.streamlit.io press **Create app**, pick your repository and set
   the main file to `app.py`. Under **Advanced settings** choose Python 3.12 or 3.13 and paste
   into **Secrets**:

       SEC_CONTACT = "you@example.com"
       GEMINI_API_KEY = "your-key"

   Save and deploy.

**If other people can open your app**, they use your Gemini quota and your SEC contact address.
Make the app private, or leave both secrets out and type them into the sidebar each time.

## Run it on your own computer

    pip install -r requirements.txt
    streamlit run app.py

## Using it

1. Pick **Demo** to try it with invented companies, or **Live SEC filings** for real tickers.
2. **Model & valuation**: type today's share price and change any assumption.
3. **Compare**: needs two or more tickers. Prices entered on the model tab flow through.
4. **Research report**: press **Write AI analysis**, then download the report or Excel model.

## What to check before relying on it

* Figures come from XBRL tags that companies choose. Check anything important against the
  filing; the Excel "Sources" sheet gives the tag and accession number for each annual figure.
* 9% discount rate and 2.5% terminal growth are placeholders. The valuation is only as good
  as the assumptions.
* Net debt leaves out leases, long-term investments and minority interests.
* Stock splits may not be restated in older years.
* No cash-flow valuation for banks, insurers and other financial companies.
* US-GAAP filers only. IFRS filers are not supported.
* Some 10-K layouts hide the risk or management discussion sections; the app says when.
* AI text can be wrong. The figure check only finds numbers absent from the source material,
  not real numbers attached to the wrong thing.
* This is research software, not financial advice.

## Costs and limits

| Part | Cost | Limit |
|---|---|---|
| SEC data | Free, no key | 10 requests per second; contact email required |
| Streamlit Community Cloud | Free | Limited memory; sleeps after 12 hours without visitors |
| Gemini free tier | Free | Daily quota; Google may use the content to improve its products |
| Share prices | Typed in by you | |

Free tiers and model names change. If AI requests fail, update the list in `research/ai.py`
or set `GEMINI_MODEL` in secrets.

## Tests

    pip install -r requirements-dev.txt
    pytest

The Excel test also needs LibreOffice and is skipped without it.
