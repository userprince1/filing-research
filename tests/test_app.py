"""Drives the web app itself, with no network and a stand-in for the AI."""
from pathlib import Path

from streamlit.testing.v1 import AppTest

from research import ai, sample, sec

APP = str(Path(__file__).resolve().parents[1] / "app.py")


def start():
    app = AppTest.from_file(APP, default_timeout=60).run()
    app.sidebar.button[0].click().run()
    assert not app.exception, app.exception
    return app


def metric(app, label):
    return next(m.value for m in app.metric if m.label == label)


def test_demo_runs_and_assumption_edits_persist_between_companies():
    app = start()
    assert not app.error
    before = metric(app, "Value per share (base)")
    app.number_input(key="w_DEMOA_wacc").set_value(12.0).run()
    app.number_input(key="w_DEMOA_price").set_value(30.0).run()
    after = metric(app, "Value per share (base)")
    assert after != before and metric(app, "Model vs price")
    app.selectbox[0].set_value("DEMOB").run()
    assert not app.exception
    app.selectbox[0].set_value("DEMOA").run()
    assert not app.exception
    assert metric(app, "Value per share (base)") == after
    assert app.number_input(key="w_DEMOA_price").value == 30.0


def test_impossible_assumptions_show_a_message():
    app = start()
    app.number_input(key="w_DEMOA_wacc").set_value(2.0).run()
    assert not app.exception
    assert any("discount rate" in e.value for e in app.error)


def test_ai_analysis_appears_then_goes_stale(monkeypatch):
    monkeypatch.setattr(ai, "generate", lambda *a, **k: ("### Summary\nMargin was 99.9%.", "stand-in"))
    app = start()
    app.sidebar.text_input[-1].set_value("fake-key").run()
    next(b for b in app.button if b.label == "Write AI analysis").click().run()
    assert not app.exception
    page = " ".join(m.value for m in app.markdown)
    assert "Written by stand-in" in page and "Check these figures" in page
    next(b for b in app.button if b.label == "Write AI comparison").click().run()
    assert not app.exception
    app.number_input(key="w_DEMOA_wacc").set_value(11.0).run()
    assert any("Write it again" in i.value for i in app.info)
    assert "Written by stand-in from" not in " ".join(m.value for m in app.markdown)


def test_new_run_resets_inputs():
    app = start()
    original = app.number_input(key="w_DEMOA_wacc").value
    app.number_input(key="w_DEMOA_wacc").set_value(13.0).run()
    app.sidebar.button[0].click().run()
    assert not app.exception
    assert app.number_input(key="w_DEMOA_wacc").value == original


def test_live_mode_with_stand_in_sec(monkeypatch):
    monkeypatch.setattr(sec.SecClient, "tickers",
                        lambda self: {"AAA": {"cik": 7, "name": "Stand-in A"}})
    monkeypatch.setattr(sec.SecClient, "company_facts", lambda self, cik: sample.sample_facts("DEMOC"))

    def no_filings(self, cik):
        raise sec.SecError("filing list is down")

    monkeypatch.setattr(sec.SecClient, "submissions", no_filings)
    app = AppTest.from_file(APP, default_timeout=60).run()
    app.sidebar.radio[0].set_value("Live SEC filings").run()
    app.sidebar.text_input[0].set_value("me@example.com").run()
    app.sidebar.text_input[1].set_value("AAA, NOPE").run()
    app.sidebar.button[0].click().run()
    assert not app.exception, app.exception
    assert any("NOPE" in e.value for e in app.error)
    assert any("filing list is down" in w.value for w in app.warning)
    assert metric(app, "Value per share (base)")
