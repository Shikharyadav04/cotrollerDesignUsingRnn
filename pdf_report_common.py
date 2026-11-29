"""Shared data loader, typography styles, canvas header/footer, and Platypus helpers
for the four BT_RNN technical PDF reports.
"""
from __future__ import annotations

import csv
import io
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from reportlab.graphics.shapes import Drawing, Line, Polygon, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.pdfgen import canvas
from reportlab.platypus import Image, Paragraph, Spacer, Table, TableStyle

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"
SHOWCASE = RESULTS / "showcase"
TABLES = RESULTS / "tables"

# Unified color palette
NAVY = colors.HexColor("#0f172a")
BLUE = colors.HexColor("#0284c7")
TEAL = colors.HexColor("#0f766e")
GREEN = colors.HexColor("#059669")
RED = colors.HexColor("#dc2626")
AMBER = colors.HexColor("#d97706")
SLATE = colors.HexColor("#334155")
MUTED = colors.HexColor("#64748b")
BG_LIGHT = colors.HexColor("#f8fafc")
BG_CODE = colors.HexColor("#f1f5f9")
BG_GREEN = colors.HexColor("#f0fdf4")
BG_GREEN_HI = colors.HexColor("#dcfce7")
BG_RED = colors.HexColor("#fef2f2")
BG_RED_HI = colors.HexColor("#fee2e2")
BG_BLUE = colors.HexColor("#eff6ff")
BORDER = colors.HexColor("#cbd5e1")


def load_project_data() -> Dict[str, Any]:
    """Load live JSON and CSV artifacts from results/ so PDFs never show stale values."""
    summary = json.loads((RESULTS / "summary.json").read_text(encoding="utf-8"))
    tf_json = (
        json.loads((RESULTS / "transfer_functions.json").read_text(encoding="utf-8"))
        if (RESULTS / "transfer_functions.json").exists()
        else summary.get("transfer_functions", {})
    )
    showcase = (
        json.loads((SHOWCASE / "showcase_numbers.json").read_text(encoding="utf-8"))
        if (SHOWCASE / "showcase_numbers.json").exists()
        else {}
    )

    def _read_csv(path: Path) -> List[Dict[str, str]]:
        if not path.exists():
            return []
        with path.open("r", encoding="utf-8") as f:
            return list(csv.DictReader(f))

    order_rows = _read_csv(RESULTS / "order_selection.csv")
    repro_rows = _read_csv(RESULTS / "reproducibility.csv")
    stress_rows = _read_csv(RESULTS / "realworld_stress_tests.csv")
    cl_by_method = {row["method"]: row for row in summary["closed_loop_table"]}

    return {
        "summary": summary,
        "tf": tf_json,
        "showcase": showcase,
        "order_rows": order_rows,
        "repro_rows": repro_rows,
        "stress_rows": stress_rows,
        "cl_by_method": cl_by_method,
    }


def make_canvas_class(header_left: str, header_right: str, footer_left: str, accent_hex: str = "#0284c7"):
    """Build a two-pass numbered ReportLab canvas class for a given report title."""

    class _ReportCanvas(canvas.Canvas):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._saved_page_states = []

        def showPage(self):
            self._saved_page_states.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            num_pages = len(self._saved_page_states)
            for state in self._saved_page_states:
                self.__dict__.update(state)
                self._draw_chrome(num_pages)
                super().showPage()
            super().save()

        def _draw_chrome(self, page_count: int):
            self.saveState()
            if self._pageNumber == 1:
                self.setFillColor(NAVY)
                self.rect(0, 11 * 72 - 16, 8.5 * 72, 16, fill=1, stroke=0)
                self.setFillColor(colors.HexColor(accent_hex))
                self.rect(0, 11 * 72 - 22, 8.5 * 72, 6, fill=1, stroke=0)
                self.restoreState()
                return

            self.setFont("Helvetica-Bold", 7.8)
            self.setFillColor(colors.HexColor("#475569"))
            self.drawString(50, 11 * 72 - 34, header_left)
            self.setFont("Helvetica", 7.8)
            self.setFillColor(MUTED)
            self.drawRightString(8.5 * 72 - 50, 11 * 72 - 34, header_right)

            self.setStrokeColor(BORDER)
            self.setLineWidth(0.75)
            self.line(50, 11 * 72 - 40, 8.5 * 72 - 50, 11 * 72 - 40)
            self.line(50, 44, 8.5 * 72 - 50, 44)
            self.drawString(50, 32, footer_left)
            self.drawRightString(8.5 * 72 - 50, 32, f"Page {self._pageNumber} of {page_count}")
            self.restoreState()

    return _ReportCanvas


def get_styles() -> Dict[str, ParagraphStyle]:
    """Return consistent paragraph styles across all four reports."""
    base = getSampleStyleSheet()["Normal"]
    body = ParagraphStyle(
        "Body", parent=base, fontName="Helvetica", fontSize=8.7, leading=12.6, textColor=SLATE, spaceAfter=5
    )
    return {
        "title": ParagraphStyle(
            "DocTitle", parent=base, fontName="Helvetica-Bold", fontSize=19.5, leading=23.5, textColor=NAVY, spaceAfter=7
        ),
        "subtitle": ParagraphStyle(
            "DocSubtitle", parent=base, fontName="Helvetica-Bold", fontSize=10.8, leading=14.8, textColor=BLUE, spaceAfter=10
        ),
        "h1": ParagraphStyle(
            "H1", parent=base, fontName="Helvetica-Bold", fontSize=13, leading=17, textColor=NAVY,
            spaceBefore=12, spaceAfter=6, keepWithNext=True
        ),
        "h2": ParagraphStyle(
            "H2", parent=base, fontName="Helvetica-Bold", fontSize=10.3, leading=14, textColor=TEAL,
            spaceBefore=8, spaceAfter=4, keepWithNext=True
        ),
        "body": body,
        "body_bold": ParagraphStyle("BodyBold", parent=body, fontName="Helvetica-Bold"),
        "callout": ParagraphStyle("Callout", parent=base, fontName="Helvetica", fontSize=8.5, leading=12.4, textColor=NAVY),
        "code": ParagraphStyle(
            "CodeBlock", parent=base, fontName="Courier", fontSize=7.1, leading=9.9, textColor=NAVY
        ),
        "tbl_hdr": ParagraphStyle(
            "TblHdr", parent=base, fontName="Helvetica-Bold", fontSize=7.5, leading=9.6, textColor=colors.white, alignment=1
        ),
        "tbl_cell": ParagraphStyle(
            "TblCell", parent=base, fontName="Helvetica", fontSize=7.4, leading=9.6, textColor=SLATE, alignment=1
        ),
        "tbl_left": ParagraphStyle(
            "TblLeft", parent=base, fontName="Helvetica", fontSize=7.4, leading=9.6, textColor=SLATE, alignment=0
        ),
        "tbl_bold": ParagraphStyle(
            "TblBold", parent=base, fontName="Helvetica-Bold", fontSize=7.4, leading=9.6, textColor=GREEN, alignment=1
        ),
        "tbl_bold_left": ParagraphStyle(
            "TblBoldLeft", parent=base, fontName="Helvetica-Bold", fontSize=7.4, leading=9.6, textColor=GREEN, alignment=0
        ),
        "tbl_warn": ParagraphStyle(
            "TblWarn", parent=base, fontName="Helvetica-Bold", fontSize=7.4, leading=9.6, textColor=RED, alignment=1
        ),
        "caption": ParagraphStyle(
            "Cap", parent=base, fontName="Helvetica-Oblique", fontSize=7.4, leading=9.6, alignment=1, textColor=MUTED
        ),
        "q": ParagraphStyle(
            "VQ", parent=body, fontName="Helvetica-Bold", textColor=RED, spaceBefore=4, spaceAfter=2
        ),
    }


def make_callout(text: str, st: Dict[str, ParagraphStyle], bg=BG_GREEN, border=GREEN, width: float = 512) -> Table:
    tbl = Table([[Paragraph(text, st["callout"])]], colWidths=[width])
    tbl.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), bg),
            ("BOX", (0, 0), (-1, -1), 1.4, border),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("LEFTPADDING", (0, 0), (-1, -1), 9),
            ("RIGHTPADDING", (0, 0), (-1, -1), 9),
        ])
    )
    return tbl


def make_code_box(code: str, st: Dict[str, ParagraphStyle], width: float = 512) -> Table:
    html = code.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    html = html.replace("\n", "<br/>").replace(" ", "&nbsp;")
    tbl = Table([[Paragraph(html, st["code"])]], colWidths=[width])
    tbl.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), BG_CODE),
            ("BOX", (0, 0), (-1, -1), 0.9, BORDER),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ])
    )
    return tbl


def make_grid_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[Paragraph]],
    col_widths: Sequence[float],
    st: Dict[str, ParagraphStyle],
    *,
    highlight_rows: Optional[Dict[int, colors.Color]] = None,
    repeat_rows: int = 1,
    pad_v: float = 3.0,
    pad_h: float = 3.5,
) -> Table:
    """Create a zebra-striped headered table with optional per-row background highlights."""
    hdr_cells = [Paragraph(f"<b>{h}</b>", st["tbl_hdr"]) for h in headers]
    data = [hdr_cells] + [list(r) for r in rows]
    tbl = Table(data, colWidths=list(col_widths), repeatRows=repeat_rows)
    cmds = [
        ("BACKGROUND", (0, 0), (-1, 0), NAVY),
        ("BOX", (0, 0), (-1, -1), 1.0, BORDER),
        ("INNERGRID", (0, 0), (-1, -1), 0.5, BORDER),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), pad_v),
        ("BOTTOMPADDING", (0, 0), (-1, -1), pad_v),
        ("LEFTPADDING", (0, 0), (-1, -1), pad_h),
        ("RIGHTPADDING", (0, 0), (-1, -1), pad_h),
    ]
    for r_idx in range(1, len(data)):
        bg = highlight_rows.get(r_idx) if highlight_rows else None
        if bg is None:
            bg = BG_LIGHT if r_idx % 2 == 0 else colors.white
        cmds.append(("BACKGROUND", (0, r_idx), (-1, r_idx), bg))
    tbl.setStyle(TableStyle(cmds))
    return tbl


def add_figure(
    story: list,
    img_path: Path,
    caption_text: str,
    st: Dict[str, ParagraphStyle],
    *,
    width: float = 504,
    max_height: float = 320,
    space_after: float = 7,
) -> None:
    """Embed an image preserving its native aspect ratio inside (width, max_height)."""
    if not img_path.exists():
        raise FileNotFoundError(f"Expected PDF figure not found: {img_path}")
    from PIL import Image as PILImage

    with PILImage.open(img_path) as im:
        iw, ih = im.size
    aspect = ih / max(iw, 1)
    h = width * aspect
    w = width
    if h > max_height:
        h = max_height
        w = h / max(aspect, 1e-6)
    story.append(Image(str(img_path), width=w, height=h))
    story.append(Spacer(1, 2))
    story.append(Paragraph(f"<i>{caption_text}</i>", st["caption"]))
    story.append(Spacer(1, space_after))


def _draw_box(
    d: Drawing,
    x: float,
    y: float,
    w: float,
    h: float,
    fill,
    stroke,
    line1: str,
    line2: str = "",
    txt_color=colors.white,
    fs1: float = 7.4,
    fs2: float = 6.4,
) -> None:
    d.add(Rect(x, y, w, h, rx=4, ry=4, fillColor=fill, strokeColor=stroke, strokeWidth=1.0))
    if line2:
        d.add(String(x + w / 2.0, y + h * 0.56, line1, textAnchor="middle", fontName="Helvetica-Bold", fontSize=fs1, fillColor=txt_color))
        d.add(String(x + w / 2.0, y + h * 0.24, line2, textAnchor="middle", fontName="Helvetica", fontSize=fs2, fillColor=txt_color))
    else:
        d.add(String(x + w / 2.0, y + h * 0.42, line1, textAnchor="middle", fontName="Helvetica-Bold", fontSize=fs1, fillColor=txt_color))


def _draw_arrow(d: Drawing, x1: float, y1: float, x2: float, y2: float, col=SLATE) -> None:
    d.add(Line(x1, y1, x2, y2, strokeColor=col, strokeWidth=1.2))
    if abs(x2 - x1) >= abs(y2 - y1):
        s = 1 if x2 >= x1 else -1
        pts = [x2, y2, x2 - 4.5 * s, y2 + 2.5, x2 - 4.5 * s, y2 - 2.5]
    else:
        s = 1 if y2 >= y1 else -1
        pts = [x2, y2, x2 - 2.5, y2 - 4.5 * s, x2 + 2.5, y2 - 4.5 * s]
    d.add(Polygon(pts, fillColor=col, strokeColor=col))


def draw_lcl_topology_diagram(i_ref: float, width: float = 512, height: float = 92) -> Drawing:
    """Vector schematic of the 23-state LCL + 6-section cable + delay + sensor plant."""
    d = Drawing(width, height)
    d.add(Rect(0, 0, width, height, rx=5, ry=5, fillColor=BG_LIGHT, strokeColor=BORDER, strokeWidth=0.9))

    y_top, bh = 46, 34
    _draw_box(d, 8, y_top, 82, bh, NAVY, NAVY, "VSI + Pade(4)", "Td = 150 us (4 st.)")
    _draw_arrow(d, 90, 63, 104, 63)
    _draw_box(d, 105, y_top, 64, bh, BLUE, BLUE, "L1, R1", "2.0 mH (1 st.)")
    _draw_arrow(d, 169, 63, 183, 63)
    _draw_box(d, 184, y_top, 64, bh, TEAL, TEAL, "Cf, Rc shunt", "5.0 uF (1 st.)")
    _draw_arrow(d, 248, 63, 262, 63)
    _draw_box(d, 263, y_top, 62, bh, BLUE, BLUE, "L2, R2", "1.0 mH (1 st.)")
    _draw_arrow(d, 325, 63, 339, 63)
    _draw_box(d, 340, y_top, 82, bh, SLATE, SLATE, "6-Pi MV Cable", "0.9mH/4.8uF (12 st.)")
    _draw_arrow(d, 422, 63, 436, 63)
    _draw_box(d, 437, y_top, 67, bh, RED, RED, "Lg, Rg -> v_g", "0.2-10mH (2 st.)")

    # Sensor & closed-loop path below
    _draw_box(d, 175, 8, 165, 26, BG_GREEN_HI, GREEN, "4 kHz Butterworth ADC Filter (2 st.)", "Outputs i_gd(t) -> PI Loop (I_ref = %g A)" % i_ref, txt_color=NAVY, fs1=7.0, fs2=6.1)
    d.add(Line(470, y_top, 470, 21, strokeColor=GREEN, strokeWidth=1.1))
    _draw_arrow(d, 470, 21, 341, 21, col=GREEN)
    d.add(Line(175, 21, 49, 21, strokeColor=GREEN, strokeWidth=1.1))
    _draw_arrow(d, 49, 21, 49, y_top, col=GREEN)

    d.add(String(60, 29, "f_s = 10 kHz ZOH", fontName="Helvetica-Bold", fontSize=6.4, fillColor=SLATE))
    d.add(String(348, 29, "Total States n = 4 + 3 + 12 + 2 + 2 = 23", fontName="Helvetica-Bold", fontSize=6.5, fillColor=NAVY))
    return d


def draw_pipeline_flowchart(i_ref: float, width: float = 512, height: float = 96) -> Drawing:
    """Vector architecture flowchart from physical modeling through MATLAB/Simulink scripts."""
    d = Drawing(width, height)
    d.add(Rect(0, 0, width, height, rx=5, ry=5, fillColor=BG_LIGHT, strokeColor=BORDER, strokeWidth=0.9))

    _draw_box(d, 8, 50, 110, 36, NAVY, NAVY, "1. lcl_plant.py", "23-state SS + B_dist")
    _draw_arrow(d, 118, 68, 134, 68)
    _draw_box(d, 135, 50, 118, 36, BLUE, BLUE, "2. bt_rnn_core.py", "Glover r=5 + Adam Readout")
    _draw_arrow(d, 253, 68, 269, 68)
    _draw_box(d, 270, 50, 116, 36, GREEN, GREEN, "3. controller_design.py", f"PI (250Hz/60deg), Iref={i_ref:g}A")
    _draw_arrow(d, 386, 68, 402, 68)
    _draw_box(d, 403, 50, 101, 36, TEAL, TEAL, "4. run_all.py", "6 ROMs + Sweeps + HIL")

    _draw_box(d, 36, 9, 140, 28, BG_BLUE, BLUE, "get_transfer_functions.py", "Exact 23rd vs 5th TFs (Table 6)", txt_color=NAVY, fs1=7.0, fs2=6.1)
    _draw_box(d, 194, 9, 138, 28, BG_GREEN, GREEN, "analysis_report.py", "Tables 1-6 + LaTeX + .md", txt_color=NAVY, fs1=7.0, fs2=6.1)
    _draw_box(d, 350, 9, 154, 28, BG_RED, RED, "verify_in_matlab.m / Simulink", f"Loads spec_I_ref_A={i_ref:g}A .mat", txt_color=NAVY, fs1=6.9, fs2=6.1)

    _draw_arrow(d, 194, 50, 106, 38, col=BLUE)
    _draw_arrow(d, 453, 50, 263, 38, col=TEAL)
    _draw_arrow(d, 453, 50, 427, 38, col=RED)
    return d


def make_weak_grid_step_figure(
    summary: Dict[str, object],
    i_ref: float,
    st: Dict[str, ParagraphStyle],
    *,
    width: float = 504,
    max_height: float = 162,
) -> list:
    """Render live closed-loop step responses across 4 grid inductances to an in-memory PNG."""
    py_dir = str(ROOT / "python")
    if py_dir not in sys.path:
        sys.path.insert(0, py_dir)

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from PIL import Image as PILImage
    from lcl_plant import LCLParams, build_plant
    from controller_design import simulate_step

    cl_map = {r["method"]: r for r in summary["closed_loop_table"]}
    cases = [
        (0.2e-3, "Strong Grid (Lg=0.2 mH, SCR=51)"),
        (1.0e-3, "Nominal Grid (Lg=1.0 mH, SCR=10.2)"),
        (5.0e-3, "Weak Grid (Lg=5.0 mH, SCR=2.0)"),
        (10.0e-3, "Very Weak Grid (Lg=10.0 mH, SCR=1.02)"),
    ]
    styles = [
        ("Full-order (oracle)", "#0f172a", "-", 2.1),
        ("Proposed BT-RNN", "#dc2626", "--", 2.0),
        ("Balanced Truncation (BT)", "#d97706", ":", 1.6),
        ("Routh stability method", "#0f766e", "-.", 1.3),
    ]

    fig, axes = plt.subplots(2, 2, figsize=(10.2, 4.35), sharex=True, sharey=True)
    for idx, (ax, (lg, label)) in enumerate(zip(axes.flat, cases)):
        sysp = build_plant(LCLParams(Lg=lg))
        t_ms = None
        for mname, col, ls, lw in styles:
            kp, ki = float(cl_map[mname]["Kp"]), float(cl_map[mname]["Ki"])
            t, y, _ = simulate_step(sysp, kp, ki, T=0.025, dt=5e-6, amp=i_ref)
            t_ms = t * 1e3
            ax.plot(t_ms, y, color=col, linestyle=ls, linewidth=lw, label=mname if idx == 0 else None)
        ax.axhline(i_ref, color="#64748b", lw=0.8, ls="--")
        ax.set_title(label, fontsize=9.2, fontweight="bold")
        ax.grid(True, alpha=0.25)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.set_ylim(-1.0, i_ref * 1.42)
        if idx >= 2:
            ax.set_xlabel("Time [ms]", fontsize=8.5)
        if idx % 2 == 0:
            ax.set_ylabel("Grid Current i_gd [A]", fontsize=8.5)

    handles, labels = axes.flat[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=4, frameon=False, fontsize=8.2, bbox_to_anchor=(0.5, 1.02))
    fig.tight_layout(rect=[0, 0, 1, 0.93])

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=180)
    plt.close(fig)
    buf.seek(0)
    with PILImage.open(buf) as im:
        iw, ih = im.size
    buf.seek(0)

    aspect = ih / max(iw, 1)
    h = width * aspect
    w = width
    if h > max_height:
        h = max_height
        w = h / max(aspect, 1e-6)
    caption = (
        f"Figure 2.2: Closed-loop {i_ref:g} A step responses on the true 23-state plant across Strong (0.2 mH), "
        "Nominal (1.0 mH), Weak (5.0 mH), and Very Weak (10.0 mH) feeders with zero retuning."
    )
    return [Image(buf, width=w, height=h), Spacer(1, 2), Paragraph(f"<i>{caption}</i>", st["caption"]), Spacer(1, 6)]


def build_tf_comparison_table(tf_data: Dict[str, object], st: Dict[str, ParagraphStyle], width: float = 512) -> Table:
    """Render the Original (23rd-Order) vs. Reduced BT-RNN (5th-Order) TF comparison table."""
    tbl_raw = tf_data.get("comparison_table", {})
    headers = tbl_raw.get("headers", ["Property", "Original Plant TF (n=23)", "Reduced BT-RNN TF (r=5)"])
    raw_rows = tbl_raw.get("rows", [])
    rows = []
    hi_rows: Dict[int, colors.Color] = {}
    for idx, rw in enumerate(raw_rows, start=1):
        prop_txt = str(rw[0]).replace("\n", "<br/>")
        orig_txt = str(rw[1]).replace("\n", "<br/>")
        rom_txt = str(rw[2]).replace("\n", "<br/>")
        is_hi = any(k in prop_txt for k in ("DC Gain", "Scaled-Time", "Physical-Time"))
        if is_hi:
            hi_rows[idx] = BG_GREEN if "DC Gain" in prop_txt else BG_BLUE
        rows.append([
            Paragraph(f"<b>{prop_txt}</b>" if is_hi else prop_txt, st["tbl_left"]),
            Paragraph(orig_txt, st["tbl_left"] if len(orig_txt) > 55 else st["tbl_cell"]),
            Paragraph(f"<b>{rom_txt}</b>" if "DC Gain" in prop_txt else rom_txt, st["tbl_left"] if len(rom_txt) > 55 else st["tbl_cell"]),
        ])
    return make_grid_table(
        headers,
        rows,
        [width * 0.23, width * 0.41, width * 0.36],
        st,
        highlight_rows=hi_rows,
        pad_v=3.2,
    )

