"""PDF (ReportLab), Excel (OpenPyXL) and CSV report generation from computed analytics."""

import csv
from datetime import datetime, timezone
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.graphics.charts.barcharts import VerticalBarChart
from reportlab.graphics.charts.linecharts import HorizontalLineChart
from reportlab.graphics.charts.piecharts import Pie
from reportlab.graphics.shapes import Drawing, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)
from xml.sax.saxutils import escape

from app.utils.formatting import fmt_number

INK = colors.HexColor("#0f172a")
MUTED = colors.HexColor("#64748b")
ACCENT = colors.HexColor("#2563eb")
GRID = colors.HexColor("#e2e8f0")
# Same validated categorical order as the web app (light mode), so report charts match the dashboard.
SERIES = [colors.HexColor(c) for c in ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647")]


def _p(text, style):
    return Paragraph(escape(str(text)), style)


def _styles():
    ss = getSampleStyleSheet()
    return {
        "title": ParagraphStyle("t", parent=ss["Title"], textColor=INK, fontSize=22, alignment=TA_LEFT, spaceAfter=4),
        "sub": ParagraphStyle("s", parent=ss["Normal"], textColor=MUTED, fontSize=9.5),
        "h2": ParagraphStyle("h2", parent=ss["Heading2"], textColor=INK, fontSize=14, spaceBefore=12, spaceAfter=6),
        "h3": ParagraphStyle("h3", parent=ss["Heading3"], textColor=INK, fontSize=11, spaceBefore=6, spaceAfter=3),
        "body": ParagraphStyle("b", parent=ss["Normal"], textColor=INK, fontSize=9.5, leading=13),
        "small": ParagraphStyle("sm", parent=ss["Normal"], textColor=MUTED, fontSize=8, leading=10),
        "cell": ParagraphStyle("c", parent=ss["Normal"], textColor=INK, fontSize=8.5, leading=10.5),
    }


def _table(rows, col_widths, header=True):
    t = Table(rows, colWidths=col_widths, repeatRows=1 if header else 0)
    style = [
        ("FONT", (0, 0), (-1, -1), "Helvetica", 8.5),
        ("TEXTCOLOR", (0, 0), (-1, -1), INK),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, GRID),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    if header:
        style += [("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 8.5), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9"))]
    t.setStyle(TableStyle(style))
    return t


def _short_label(s, n=14):
    s = str(s)
    return s if len(s) <= n else s[: n - 1] + "…"


def _chart_drawing(chart: dict, width=170 * mm, height=70 * mm) -> Drawing | None:
    data = chart.get("data") or []
    if not data:
        return None
    d = Drawing(width, height)
    ctype = chart["type"]
    try:
        if ctype in ("bar", "histogram", "line", "grouped_bar", "stacked_bar", "multi_line"):
            data = data[:24]
            cats = [_short_label(r["x"]) for r in data]
            if chart.get("series"):
                keys = [s["key"] for s in chart["series"]][:6]
            elif ctype == "line" and any(r.get("moving_avg") is not None for r in data):
                keys = ["value", "moving_avg"]
            else:
                keys = ["value"]
            is_line = ctype in ("line", "multi_line")
            # Lines keep gaps (None) for missing points; bars treat missing as 0.
            series = [[(None if r.get(k) is None else float(r[k])) if is_line else float(r.get(k) or 0) for r in data]
                      for k in keys]
            if ctype in ("line", "multi_line"):
                c = HorizontalLineChart()
            else:
                c = VerticalBarChart()
                if ctype == "stacked_bar":
                    c.categoryAxis.style = "stacked"
                c.barSpacing = 1
            c.x, c.y, c.width, c.height = 40, 30, width - 60, height - 45
            c.data = series
            c.categoryAxis.categoryNames = cats
            c.categoryAxis.labels.fontSize = 6.5
            c.categoryAxis.labels.angle = 30 if len(cats) > 6 else 0
            c.categoryAxis.labels.boxAnchor = "ne" if len(cats) > 6 else "n"
            c.valueAxis.labels.fontSize = 7
            c.valueAxis.labelTextFormat = lambda v: fmt_number(v)
            c.valueAxis.gridStrokeColor = GRID
            c.valueAxis.visibleGrid = True
            if all(v >= 0 for ser in series for v in ser if v is not None):
                c.valueAxis.valueMin = 0  # bars/lines of non-negative values start at zero (no truncated axes)
            for i in range(len(series)):
                if ctype in ("line", "multi_line"):
                    c.lines[i].strokeColor = SERIES[i % len(SERIES)]
                    c.lines[i].strokeWidth = 1.6
                    if keys[i] == "moving_avg":
                        c.lines[i].strokeColor = MUTED
                        c.lines[i].strokeDashArray = (3, 2)
                        c.lines[i].strokeWidth = 1
                else:
                    c.bars[i].fillColor = SERIES[i % len(SERIES)]
                    c.bars[i].strokeColor = None
            d.add(c)
        elif ctype in ("pie", "donut"):
            p = Pie()
            p.x, p.y, p.width, p.height = 20, 10, height - 20, height - 20
            p.data = [max(float(r.get("value") or 0), 0) for r in data[:8]]
            p.labels = [f"{_short_label(r['x'], 18)} ({r.get('share_pct') or 0:.0f}%)" for r in data[:8]]
            p.slices.strokeColor = colors.white
            p.simpleLabels = 0
            p.sideLabels = 1
            p.slices.fontSize = 7
            for i in range(len(p.data)):
                p.slices[i].fillColor = SERIES[i % len(SERIES)]
            if ctype == "donut":
                p.innerRadiusFraction = 0.5
            d.add(p)
        elif ctype == "scatter":
            from reportlab.graphics.charts.lineplots import ScatterPlot

            sp = ScatterPlot()
            sp.x, sp.y, sp.width, sp.height = 45, 30, width - 65, height - 45
            sp.data = [[(float(r["x"]), float(r["y"])) for r in data[:400] if r.get("x") is not None and r.get("y") is not None]]
            sp.lines[0].strokeColor = None
            sp.lines[0].symbol.fillColor = ACCENT
            sp.lines[0].symbol.size = 2.5
            sp.xValueAxis.labels.fontSize = 7
            sp.yValueAxis.labels.fontSize = 7
            sp.xLabel, sp.yLabel = "", ""
            d.add(sp)
        else:
            return None
    except Exception:  # never let a single chart break the report
        return None
    if chart.get("series"):
        x = 40
        for i, s in enumerate(chart["series"][:6]):
            d.add(String(x, height - 8, f"■ {_short_label(s['label'], 16)}", fontSize=7, fillColor=SERIES[i % len(SERIES)]))
            x += 85
    return d


def _insights_by_type(insights: list[dict]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for i in insights:
        out.setdefault(i["type"], []).append(i["text"])
    return out


def build_pdf(path: Path, dataset: dict, profile: dict, analytics: dict, insights: list[dict]) -> None:
    st = _styles()
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                            bottomMargin=16 * mm, title=f"InsightFlow report — {dataset['dataset_name']}",
                            author="InsightFlow AI")
    story = []
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    story += [_p(dataset["dataset_name"], st["title"]),
              _p(f"InsightFlow AI analytical report · generated {now}", st["sub"]), Spacer(1, 8)]

    # Dataset details
    story.append(_p("Dataset details", st["h2"]))
    det = [["Field", "Value"],
           ["Original file", dataset["original_filename"]],
           ["Sheet", dataset.get("selected_sheet") or "—"],
           ["Rows × columns", f"{profile['row_count']:,} × {profile['column_count']}"],
           ["Missing cells", f"{profile['missing_pct']}%"],
           ["Duplicate rows", f"{profile['duplicate_rows']:,}"],
           ["Data-quality score", f"{profile['quality_score']}/100"],
           ["Cleaned version", "Yes" if dataset.get("cleaned") else "No"]]
    if analytics.get("filters"):
        det.append(["Filters", "; ".join(f"{f['column']} {f.get('op', 'eq')} {f.get('value')}" for f in analytics["filters"])])
    story.append(_table(det, [55 * mm, 119 * mm]))

    by_type = _insights_by_type(insights)
    story.append(_p("Executive summary", st["h2"]))
    for t in by_type.get("executive_summary", ["No insights have been generated yet."]):
        story.append(_p(t, st["body"]))

    # KPI overview
    kpis = analytics.get("kpis", [])
    if kpis:
        story.append(_p("KPI overview", st["h2"]))
        rows = [["KPI", "Value", "Status", "Formula"]]
        for k in kpis[:20]:
            val = fmt_number(k["value"], k["format"])
            if k.get("comparison") and k["comparison"].get("change_pct") is not None:
                val += f" ({k['comparison']['change_pct']:+.1f}%)"
            rows.append([_p(k["name"], st["cell"]), val, k["status"], _p(k["formula"], st["cell"])])
        story.append(_table(rows, [58 * mm, 32 * mm, 22 * mm, 62 * mm]))
        story.append(_p("Suggested KPIs depend on assumptions that should be confirmed before use.", st["small"]))

    # Charts
    charts = analytics.get("charts", [])[:6]
    if charts:
        story.append(PageBreak())
        story.append(_p("Charts", st["h2"]))
        for c in charts:
            drawing = _chart_drawing(c)
            if drawing is None:
                continue
            story.append(KeepTogether([_p(c["title"], st["h3"]), _p(c.get("description", ""), st["small"]), drawing, Spacer(1, 6)]))

    # Findings / trends / anomalies / recommendations
    sections = [("Key findings", "key_finding"), ("Positive trends", "positive_trend"), ("Negative trends", "negative_trend"),
                ("Anomalies", "anomaly"), ("Recommendations", "recommendation"), ("Caveats", "caveat")]
    story.append(PageBreak())
    for title, key in sections:
        items = by_type.get(key)
        if not items:
            continue
        story.append(_p(title, st["h2"]))
        for t in items:
            story.append(_p(f"• {t}", st["body"]))
    anomalies = analytics.get("anomalies", {}).get("items", [])
    if anomalies:
        story.append(_p("Potential statistical anomalies (detail)", st["h2"]))
        rows = [["Severity", "Column", "Method", "Observed", "Reference"]]
        for a in anomalies[:15]:
            ref = a.get("record_reference") or {}
            ref_s = ref.get("identifier") or ref.get("period") or (f"row {ref['row_number']}" if ref.get("row_number") else "—")
            rows.append([a["severity"], _p(a["column"], st["cell"]), _p(a["method"], st["cell"]),
                         fmt_number(a["observed_value"]), _p(str(ref_s), st["cell"])])
        story.append(_table(rows, [20 * mm, 40 * mm, 50 * mm, 28 * mm, 36 * mm]))
        story.append(_p(analytics["anomalies"].get("disclaimer", ""), st["small"]))

    def _footer(canvas, doc_):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(MUTED)
        canvas.drawString(18 * mm, 9 * mm, "InsightFlow AI · numbers computed deterministically; AI text interprets them.")
        canvas.drawRightString(A4[0] - 18 * mm, 9 * mm, f"Page {doc_.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)


HEADER_FILL = PatternFill("solid", fgColor="E2E8F0")


def _sheet(wb, title, headers, rows):
    ws = wb.create_sheet(title[:31])
    ws.append(headers)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = HEADER_FILL
    for r in rows:
        ws.append([_xl(v) for v in r])
    for i, h in enumerate(headers, start=1):
        width = max([len(str(h))] + [len(str(r[i - 1])) for r in rows[:200] if i - 1 < len(r)] + [8])
        ws.column_dimensions[get_column_letter(i)].width = min(width + 2, 70)
    ws.freeze_panes = "A2"
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(vertical="top", wrap_text=isinstance(c.value, str) and len(c.value) > 60)
    return ws


def _xl(v):
    if isinstance(v, (list, dict)):
        return str(v)
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@"):
        return "'" + v  # neutralise spreadsheet formula injection
    return v


def build_excel(path: Path, dataset: dict, profile: dict, analytics: dict, insights: list[dict]) -> None:
    wb = Workbook()
    wb.remove(wb.active)
    _sheet(wb, "Dataset Summary", ["Field", "Value"], [
        ["Dataset", dataset["dataset_name"]], ["Original file", dataset["original_filename"]],
        ["Sheet", dataset.get("selected_sheet") or ""], ["Rows", profile["row_count"]],
        ["Columns", profile["column_count"]], ["Missing cells %", profile["missing_pct"]],
        ["Duplicate rows", profile["duplicate_rows"]], ["Quality score", profile["quality_score"]],
        ["Generated (UTC)", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")],
        ["Filters", "; ".join(f"{f['column']} {f.get('op', 'eq')} {f.get('value')}" for f in analytics.get("filters", []))],
    ])
    _sheet(wb, "Columns", ["Column", "Detected type", "Missing", "Missing %", "Unique", "Warnings"], [
        [c["name"], c["detected_type"], c["missing_count"], c["missing_pct"], c["unique_count"], "; ".join(c["warnings"])]
        for c in profile["columns"]])
    _sheet(wb, "KPI Summary", ["KPI", "Value", "Format", "Status", "Confidence", "Formula", "Required columns",
                               "Change %", "Assumptions / reason"], [
        [k["name"], k["value"], k["format"], k["status"], k["confidence"], k["formula"], ", ".join(k["required_columns"]),
         (k.get("comparison") or {}).get("change_pct"), "; ".join(k.get("assumptions") or []) or (k.get("reason") or "")]
        for k in analytics.get("kpis", [])])
    stats = analytics.get("statistics", {})
    desc = stats.get("descriptive", [])
    keys = ["column", "count", "mean", "median", "std", "variance", "min", "q1", "q3", "max", "skewness"]
    ws = _sheet(wb, "Statistical Analysis", keys, [[d.get(k) for k in keys] for d in desc])
    r = ws.max_row + 2
    ws.cell(r, 1, "Top correlations").font = Font(bold=True)
    for p in stats.get("correlation", {}).get("top_pairs", []):
        r += 1
        for j, v in enumerate([p["column_a"], p["column_b"], p["r"], p["strength"], p["n"]], start=1):
            ws.cell(r, j, v)
    for g in stats.get("group_aggregations", []):
        r += 2
        ws.cell(r, 1, f"{g['aggregation']} of {g['measure'] or 'records'} by {g['group_column']}").font = Font(bold=True)
        for row in g["rows"]:
            r += 1
            ws.cell(r, 1, _xl(row["group"]))
            ws.cell(r, 2, row["value"])
            ws.cell(r, 3, row["share_pct"])
    for ts in stats.get("time_series", []):
        r += 2
        ws.cell(r, 1, f"{ts.get('aggregation', '')} {ts.get('measure') or 'records'} by {ts['granularity']}").font = Font(bold=True)
        for p in ts["points"]:
            r += 1
            for j, v in enumerate([p["period"], p["value"], p["moving_avg"], p["change_pct"]], start=1):
                ws.cell(r, j, v)
    _sheet(wb, "Insights", ["Type", "Insight", "Evidence"], [[i["type"], i["text"], ", ".join(i.get("evidence", []))] for i in insights])
    _sheet(wb, "Anomalies", ["Severity", "Type", "Column", "Observed value", "Expected range", "Method", "Reference", "Explanation"], [
        [a["severity"], a["type"], a["column"], a["observed_value"], str(a.get("expected_range") or ""), a["method"],
         str(a.get("record_reference") or ""), a["explanation"]] for a in analytics.get("anomalies", {}).get("items", [])])
    for c in analytics.get("charts", [])[:8]:
        keys = list(c["data"][0].keys()) if c["data"] else []
        labels = {s["key"]: s["label"] for s in c.get("series", [])}
        _sheet(wb, f"Chart - {c['title']}"[:31].replace("/", "-").replace(":", "-").replace("?", "").replace("*", "")
               .replace("[", "(").replace("]", ")").replace("\\", "-"),
               [labels.get(k, k) for k in keys], [[row.get(k) for k in keys] for row in c["data"][:1000]])
    wb.save(path)


def build_csv_summary(path: Path, dataset: dict, profile: dict, analytics: dict, insights: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["section", "name", "value", "detail"])
        w.writerow(["dataset", "name", dataset["dataset_name"], dataset["original_filename"]])
        w.writerow(["dataset", "rows", profile["row_count"], ""])
        w.writerow(["dataset", "columns", profile["column_count"], ""])
        w.writerow(["dataset", "quality_score", profile["quality_score"], ""])
        for k in analytics.get("kpis", []):
            w.writerow(["kpi", k["name"], k["value"], f"{k['status']}; {k['formula']}"])
        for c in profile["columns"]:
            w.writerow(["column", c["name"], c["detected_type"], f"missing {c['missing_pct']}%; unique {c['unique_count']}"])
        for a in analytics.get("anomalies", {}).get("items", []):
            w.writerow(["anomaly", a["column"], a["observed_value"], f"{a['severity']}: {a['method']}"])
        for i in insights:
            w.writerow(["insight", i["type"], _xl(i["text"]), ""])


def build_cleaned_csv(path: Path, df) -> None:
    out = df.copy()
    for c in out.columns:
        if out[c].dtype == object or str(out[c].dtype) in ("str", "string"):
            out[c] = out[c].map(_xl)
    out.to_csv(path, index=False, encoding="utf-8-sig")


BUILDERS = {"pdf": build_pdf, "xlsx": build_excel, "csv": build_csv_summary}
