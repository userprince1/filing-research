"""Exports the model to Excel with live formulas, so changing an input recalculates everything."""
import io

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .analysis import RATIO_LABELS
from .model import YEARS

BLUE = Font(color="0000FF")
BOLD = Font(bold=True)
HEAD = Font(bold=True, color="FFFFFF")
HEAD_FILL = PatternFill("solid", fgColor="1F3A5F")
INPUT_FILL = PatternFill("solid", fgColor="FFF7D6")
MONEY = '#,##0;(#,##0)'
PERCENT = '0.0%'

INPUTS = [  # key, label, format, divide-by-million
    ("base_revenue", "Starting revenue ($m)", MONEY, True),
    ("growth_start", "Revenue growth, year 1", PERCENT, False),
    ("growth_end", "Revenue growth, year 5", PERCENT, False),
    ("margin_start", "Operating margin, year 1", PERCENT, False),
    ("margin_end", "Operating margin, year 5", PERCENT, False),
    ("tax", "Tax rate", PERCENT, False),
    ("da_pct", "D&A (% of revenue)", PERCENT, False),
    ("capex_pct", "Capital spending (% of revenue)", PERCENT, False),
    ("nwc_pct", "Working capital (% of extra revenue)", PERCENT, False),
    ("wacc", "Discount rate", PERCENT, False),
    ("terminal_growth", "Terminal growth", PERCENT, False),
    ("net_debt", "Net debt ($m, negative = net cash)", MONEY, True),
    ("shares", "Shares (millions)", '#,##0.0', True),
    ("price", "Share price ($, optional)", '#,##0.00', False),
]


def _text(value):
    """Stop text from outside sources being run as a spreadsheet formula."""
    value = str(value)
    return "'" + value if value[:1] in ("=", "+", "-", "@") else value


def _header(ws, row, values):
    for i, v in enumerate(values, 1):
        cell = ws.cell(row, i, v)
        cell.font, cell.fill = HEAD, HEAD_FILL
        cell.alignment = Alignment(horizontal="left" if i == 1 else "center")


def build_workbook(company, ratio_table, assumptions=None, share_price=None) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    if assumptions is not None:
        _model_sheets(wb, company, assumptions, share_price)
    _history(wb, company, ratio_table)
    _sources(wb, company)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _model_sheets(wb, company, a, share_price):
    ins = wb.create_sheet("Inputs")
    ins["A1"] = _text(f"{company.name} ({company.ticker}) - model inputs")
    ins["A1"].font = Font(bold=True, size=14)
    ins["A2"] = "Yellow cells with blue text are inputs. Change them and the model recalculates."
    if company.demo:
        ins["A3"] = "FICTIONAL DEMO DATA - not a real company."
        ins["A3"].font = Font(bold=True, color="C00000")
    _header(ins, 4, ["Input", "Value"])
    ref = {}
    values = a.as_dict() | {"price": share_price or None}
    for row, (key, label, fmt, millions) in enumerate(INPUTS, 5):
        ins.cell(row, 1, label)
        v = values[key]
        cell = ins.cell(row, 2, v / 1e6 if millions and v is not None else v)
        cell.font, cell.fill, cell.number_format = BLUE, INPUT_FILL, fmt
        ref[key] = f"Inputs!$B${row}"
    ins.column_dimensions["A"].width = 42
    ins.column_dimensions["B"].width = 18

    m = wb.create_sheet("Model", 0)
    _header(m, 1, ["$ millions"] + [f"Year {y}" for y in range(1, YEARS + 1)])
    labels = ["Year number", "Revenue growth", "Revenue", "Operating margin", "Operating income", "Tax",
              "After-tax operating income", "D&A", "Capital spending", "Extra working capital",
              "Free cash flow", "Discount factor", "Present value"]
    for r, label in enumerate(labels, 2):
        m.cell(r, 1, label)
    for y in range(1, YEARS + 1):
        c = get_column_letter(y + 1)
        prev = ref["base_revenue"] if y == 1 else f"{get_column_letter(y)}4"
        step = f"({c}2-1)/{YEARS - 1}"
        formulas = {
            2: y,
            3: f"={ref['growth_start']}+({ref['growth_end']}-{ref['growth_start']})*{step}",
            4: f"={prev}*(1+{c}3)",
            5: f"={ref['margin_start']}+({ref['margin_end']}-{ref['margin_start']})*{step}",
            6: f"={c}4*{c}5",
            7: f"=MAX({c}6,0)*{ref['tax']}",
            8: f"={c}6-{c}7",
            9: f"={c}4*{ref['da_pct']}",
            10: f"={c}4*{ref['capex_pct']}",
            11: f"=({c}4-{prev})*{ref['nwc_pct']}",
            12: f"={c}8+{c}9-{c}10-{c}11",
            13: f"=(1+{ref['wacc']})^-{c}2",
            14: f"={c}12*{c}13",
        }
        for r, f in formulas.items():
            cell = m.cell(r, y + 1, f)
            cell.number_format = {2: "0", 3: PERCENT, 5: PERCENT, 13: "0.0000"}.get(r, MONEY)
    for r in (4, 12):
        for cell in m[r]:
            cell.font = BOLD

    guard = f"{ref['wacc']}<{ref['terminal_growth']}+0.005-0.000000000001"
    summary = [
        (16, "Present value of years 1-5", "=SUM(B14:F14)", MONEY),
        (17, "Terminal value at year 5",
         f'=IF({guard},NA(),F12*(1+{ref["terminal_growth"]})/({ref["wacc"]}-{ref["terminal_growth"]}))', MONEY),
        (18, "Present value of terminal value", "=B17*F13", MONEY),
        (19, "Enterprise value", "=B16+B18", MONEY),
        (20, "Less: net debt", f"={ref['net_debt']}", MONEY),
        (21, "Equity value", "=B19-B20", MONEY),
        (22, "Value per share ($)", f'=IF({ref["shares"]}>0,B21/{ref["shares"]},NA())', '#,##0.00;(#,##0.00)'),
        (23, "Difference from share price",
         f'=IF(N({ref["price"]})>0,B22/{ref["price"]}-1,"enter a price")', PERCENT),
    ]
    for r, label, formula, fmt in summary:
        m.cell(r, 1, label)
        m.cell(r, 2, formula).number_format = fmt
    m["A22"].font = m["B22"].font = BOLD
    m.column_dimensions["A"].width = 34
    for y in range(2, YEARS + 2):
        m.column_dimensions[get_column_letter(y)].width = 15
    m.freeze_panes = "B2"

    s = wb.create_sheet("Sensitivity", 1)
    s["A1"] = "Value per share ($): discount rate down the side, terminal growth across the top"
    s["A1"].font = BOLD
    s["A2"] = "Rate \\ growth"
    offsets_g = (-0.01, -0.005, 0, 0.005, 0.01)
    offsets_w = (-0.02, -0.01, 0, 0.01, 0.02)
    for j, d in enumerate(offsets_g, 2):
        cell = s.cell(2, j, f"={ref['terminal_growth']}+({d})")
        cell.number_format, cell.font = PERCENT, BOLD
    for i, d in enumerate(offsets_w, 3):
        cell = s.cell(i, 1, f"={ref['wacc']}+({d})")
        cell.number_format, cell.font = PERCENT, BOLD
        for j in range(2, 2 + len(offsets_g)):
            col = get_column_letter(j)
            w, g = f"$A{i}", f"{col}$2"
            formula = (f'=IF({w}<{g}+0.005-0.000000000001,"n/a",'
                       f"(SUMPRODUCT(Model!$B$12:$F$12,1/(1+{w})^Model!$B$2:$F$2)"
                       f"+Model!$F$12*(1+{g})/({w}-{g})/(1+{w})^{YEARS}"
                       f"-{ref['net_debt']})/{ref['shares']})")
            s.cell(i, j, formula).number_format = '#,##0.00;(#,##0.00)'
    s.column_dimensions["A"].width = 16
    for j in range(2, 7):
        s.column_dimensions[get_column_letter(j)].width = 13


def _history(wb, company, ratio_table):
    ws = wb.create_sheet("History")
    years = list(company.annual["fiscal_year"])
    _header(ws, 1, ["Filed figures ($ millions; EPS in $; shares in millions)"] + years)
    ws.append(["Period end"] + list(company.annual.index))
    for column in company.annual.columns.drop("fiscal_year"):
        scale = 1 if column == "eps_diluted" else 1e6
        values = [None if pd.isna(v) else v / scale for v in company.annual[column]]
        ws.append([column.replace("_", " ").capitalize()] + values)
        for cell in ws[ws.max_row][1:]:
            cell.number_format = '0.00' if column == "eps_diluted" else MONEY
    ws.append([])
    ws.append(["Ratios"] + years)
    _header(ws, ws.max_row, ["Ratios"] + years)
    for key, (label, fmt) in RATIO_LABELS.items():
        is_money = key in ("fcf", "net_debt")
        values = [None if pd.isna(v) else (v / 1e6 if is_money else v) for v in ratio_table[key]]
        ws.append([label + (" ($m)" if is_money else "")] + values)
        for cell in ws[ws.max_row][1:]:
            cell.number_format = MONEY if is_money else (PERCENT if fmt.__name__ == "pct" else '0.00"x"')
    ws.column_dimensions["A"].width = 52
    for i in range(2, len(years) + 2):
        ws.column_dimensions[get_column_letter(i)].width = 14
    ws.freeze_panes = "B2"


def _sources(wb, company):
    ws = wb.create_sheet("Sources")
    heads = ["Metric", "Period end", "Value as filed", "XBRL tag", "Form", "Filed", "Accession number"]
    _header(ws, 1, heads)
    for s in company.sources:
        ws.append([s["metric"], s["period_end"], s["value"], _text(s["tag"]), s["form"], s["filed"],
                   s["accession"]])
        ws.cell(ws.max_row, 3).number_format = '#,##0.##'
    for i, width in enumerate((24, 13, 20, 60, 8, 12, 24), 1):
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
