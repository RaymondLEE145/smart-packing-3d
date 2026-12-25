"""Shared openpyxl styling helpers (bright navy / copper palette, freeze header, filters)."""
from __future__ import annotations

from typing import Any, Iterable

from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

NAVY = "122A44"
COPPER = "A46B2A"
CREAM = "FBF7EF"
STONE = "F1EBDD"
GREEN_FILL = "E3F1E7"
YELLOW_FILL = "FFF3CD"
RED_FILL = "FADBD8"
BLUE_SOFT = "EAF1F8"
WHITE = "FFFFFF"
TEXT = "1F2A37"
MUTED = "6B7280"

HEADER_FILL = PatternFill("solid", fgColor=NAVY)
HEADER_FONT = Font(name="微软雅黑", bold=True, color=WHITE, size=10)
BODY_FONT = Font(name="微软雅黑", color=TEXT, size=10)
BOLD_FONT = Font(name="微软雅黑", bold=True, color=TEXT, size=10)
TITLE_FONT = Font(name="微软雅黑", bold=True, color=NAVY, size=14)
SMALL_FONT = Font(name="微软雅黑", color=MUTED, size=9)
THIN = Side(style="thin", color="D8D2C4")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP_TOP = Alignment(wrap_text=True, vertical="top")
WRAP_CENTER = Alignment(wrap_text=True, vertical="center", horizontal="center")
LEFT_CENTER = Alignment(wrap_text=True, vertical="center", horizontal="left")


def setup_header(ws: Worksheet, headers: list[str], widths: list[float] | None = None,
                 header_row: int = 1, auto_filter: bool = True) -> None:
    for col, value in enumerate(headers, start=1):
        cell = ws.cell(row=header_row, column=col, value=value)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = WRAP_CENTER
        cell.border = BORDER
    ws.row_dimensions[header_row].height = 30
    if auto_filter:
        last_col = get_column_letter(max(1, len(headers)))
        ws.auto_filter.ref = f"A{header_row}:{last_col}{max(header_row, ws.max_row)}"
    if widths:
        for i, w in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(i)].width = max(6, min(70, float(w)))
    ws.freeze_panes = f"A{header_row + 1}"


def style_body(ws: Worksheet, first_row: int = 2, last_row: int | None = None, last_col: int | None = None,
               wrap: bool = True, font: Font | None = None) -> None:
    last_row = last_row if last_row is not None else ws.max_row
    last_col = last_col if last_col is not None else ws.max_column
    for r in range(first_row, last_row + 1):
        for c in range(1, last_col + 1):
            cell = ws.cell(row=r, column=c)
            if cell.font is None or cell.font.name != "微软雅黑":
                cell.font = font or BODY_FONT
            cell.border = BORDER
            if wrap:
                cell.alignment = WRAP_TOP
            else:
                cell.alignment = LEFT_CENTER


def write_table(ws: Worksheet, headers: list[str], rows: Iterable[Iterable[Any]], widths: list[float] | None = None,
                header_row: int = 1) -> int:
    setup_header(ws, headers, widths, header_row)
    r = header_row
    for row in rows:
        r += 1
        for c, value in enumerate(row, start=1):
            cell = ws.cell(row=r, column=c, value=value)
            cell.font = BODY_FONT
            cell.border = BORDER
            cell.alignment = WRAP_TOP
    if r >= header_row:
        ws.auto_filter.ref = f"A{header_row}:{get_column_letter(len(headers))}{r}"
    return r


def set_row_fill(ws: Worksheet, row: int, last_col: int, color: str) -> None:
    fill = PatternFill("solid", fgColor=color)
    for c in range(1, last_col + 1):
        ws.cell(row=row, column=c).fill = fill


def add_notes_sheet(ws: Worksheet, title: str, lines: list[str]) -> None:
    ws.title = title
    setup_header(ws, ["说明项", "内容"], [28, 110])
    for i, line in enumerate(lines, start=2):
        ws.cell(row=i, column=1, value="说明").font = BOLD_FONT
        ws.cell(row=i, column=2, value=line).font = BODY_FONT
        for c in (1, 2):
            ws.cell(row=i, column=c).border = BORDER
            ws.cell(row=i, column=c).alignment = WRAP_TOP
    ws.auto_filter.ref = f"A1:B{max(1, ws.max_row)}"


def safe_sheet_title(name: str, used: set[str]) -> str:
    cleaned = "".join(ch for ch in name if ch not in '[]:*?/\\').strip()[:24] or "Sheet"
    candidate = cleaned
    n = 2
    while candidate in used:
        suffix = f"_{n}"
        candidate = (cleaned[: 31 - len(suffix)] + suffix)
        n += 1
    used.add(candidate)
    return candidate
