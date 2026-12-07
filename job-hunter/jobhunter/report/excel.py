"""Builds the daily Excel attachment."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

NAVY = "1F3A5F"
CATEGORY_FILL = {"Excellent": "C6EFCE", "Good": "DDEBF7", "Possible": "FFF2CC", "Low": "F2F2F2"}
STATUS_FILL = {"applied": "DDEBF7", "interview": "C6EFCE", "offer": "A9D08E",
               "rejected": "F8CBAD", "shortlisted": "FFF2CC", "skipped": "EDEDED"}
THIN = Side(style="thin", color="D9D9D9")

JOB_COLUMNS = [
    # (header, width, getter)
    ("ID", 10, lambda j: j["key"][:8]),
    ("Score", 7, lambda j: j["score"]),
    ("Match", 10, lambda j: j["category"]),
    ("Job title", 38, lambda j: j["title"]),
    ("Company", 24, lambda j: j["company"]),
    ("Location", 22, lambda j: j["city"] or j["location"]),
    ("Mode", 9, lambda j: (j["work_mode"] or "").title()),
    ("Experience", 12, lambda j: _exp(j)),
    ("Salary", 14, lambda j: _salary(j)),
    ("Why it matched", 55, lambda j: " | ".join(j["reasons"])),
    ("Posted", 11, lambda j: (j["posted_at"] or "")[:10]),
    ("First seen", 11, lambda j: j["first_seen"][:10]),
    ("Found on", 18, lambda j: j["sources"].replace(",", ", ")),
    ("My status", 12, lambda j: (j.get("app_status") or "").title()),
    ("Apply link", 14, lambda j: j["apply_url"] or (j["links"][0]["url"] if j["links"] else "")),
]


def _exp(j: dict) -> str:
    if j["exp_min"] is None:
        return "Not stated"
    lo = f"{j['exp_min']:g}"
    return f"{lo}-{j['exp_max']:g} yrs" if j["exp_max"] is not None else f"{lo}+ yrs"


def _salary(j: dict) -> str:
    lo, hi = j["salary_min_lpa"], j["salary_max_lpa"]
    if lo and hi and hi != lo:
        return f"{lo:g}-{hi:g} LPA"
    if lo:
        return f"{lo:g} LPA"
    return (j["salary_text"] or "")[:30]


def _header(ws, headers: list[tuple[str, int]]) -> None:
    for i, (h, w) in enumerate(headers, 1):
        c = ws.cell(row=1, column=i, value=h)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=NAVY)
        c.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.row_dimensions[1].height = 22
    ws.freeze_panes = "E2" if len(headers) > 5 else "A2"


def _job_sheet(wb: Workbook, name: str, jobs: list[dict], empty_note: str) -> None:
    ws = wb.create_sheet(name)
    _header(ws, [(h, w) for h, w, _ in JOB_COLUMNS])
    if not jobs:
        ws.cell(row=2, column=1, value=empty_note).font = Font(italic=True, color="7F7F7F")
        return
    link_col = len(JOB_COLUMNS)
    for r, j in enumerate(jobs, 2):
        for c, (_h, _w, get) in enumerate(JOB_COLUMNS, 1):
            cell = ws.cell(row=r, column=c, value=get(j))
            cell.border = Border(bottom=THIN)
            cell.alignment = Alignment(vertical="top", wrap_text=c in (4, 10))
        url = ws.cell(row=r, column=link_col).value
        if url:
            cell = ws.cell(row=r, column=link_col, value="Apply")
            cell.hyperlink = url
            cell.font = Font(color="0563C1", underline="single")
        fill = CATEGORY_FILL.get(j["category"])
        if fill:
            for c in (2, 3):
                ws.cell(row=r, column=c).fill = PatternFill("solid", fgColor=fill)
        st = (j.get("app_status") or "").lower()
        if st in STATUS_FILL:
            ws.cell(row=r, column=link_col - 1).fill = PatternFill("solid", fgColor=STATUS_FILL[st])
    ws.auto_filter.ref = f"A1:{get_column_letter(len(JOB_COLUMNS))}{len(jobs) + 1}"


def _tracker_sheet(wb: Workbook, jobs: list[dict]) -> None:
    ws = wb.create_sheet("My Applications")
    cols = [("ID", 10), ("Status", 12), ("Applied on", 12), ("Follow up", 12), ("Job title", 36),
            ("Company", 24), ("Location", 18), ("Score", 7), ("Notes", 40), ("Apply link", 12)]
    _header(ws, cols)
    if not jobs:
        ws.cell(row=2, column=1, value="Nothing tracked yet. Use the 'Track application' workflow "
                                       "on GitHub with the job ID.").font = Font(italic=True, color="7F7F7F")
        return
    order = {"offer": 0, "interview": 1, "applied": 2, "shortlisted": 3, "rejected": 4, "skipped": 5}
    for r, j in enumerate(sorted(jobs, key=lambda x: (order.get(x["app_status"], 9), x["applied_on"] or "")), 2):
        row = [j["key"][:8], j["app_status"].title(), j["applied_on"], j["follow_up"], j["title"],
               j["company"], j["city"] or j["location"], j["score"], j["app_notes"], j["apply_url"]]
        for c, v in enumerate(row, 1):
            ws.cell(row=r, column=c, value=v).border = Border(bottom=THIN)
        ws.cell(row=r, column=2).fill = PatternFill("solid", fgColor=STATUS_FILL.get(j["app_status"], "FFFFFF"))
        if j["apply_url"]:
            cell = ws.cell(row=r, column=10, value="Open")
            cell.hyperlink = j["apply_url"]
            cell.font = Font(color="0563C1", underline="single")
    ws.auto_filter.ref = f"A1:J{len(jobs) + 1}"


def _summary_sheet(wb: Workbook, summary: dict) -> None:
    ws = wb.create_sheet("Run Summary")
    ws.column_dimensions["A"].width = 28
    ws.column_dimensions["B"].width = 16
    ws.column_dimensions["C"].width = 16
    ws.column_dimensions["D"].width = 60
    ws["A1"] = "Personal Job Hunter - run summary"
    ws["A1"].font = Font(bold=True, size=14, color=NAVY)
    rows = [("Run time (IST)", summary["run_time"]), ("Jobs scanned", summary["scanned"]),
            ("Unique jobs after dedupe", summary["unique"]), ("New jobs today", summary["new_jobs"]),
            ("New matches today", summary["new_matches"]), ("Open matches in total", summary["open_matches"]),
            ("Resume matching engine", summary.get("engine", "")),
            ("AI (Gemini) reads this run", summary.get("llm_calls", 0))]
    for i, (k, v) in enumerate(rows, 3):
        ws.cell(row=i, column=1, value=k).font = Font(bold=True)
        ws.cell(row=i, column=2, value=v)
    r = len(rows) + 5
    for c, h in enumerate(["Source", "Status", "Jobs fetched", "Notes"], 1):
        cell = ws.cell(row=r, column=c, value=h)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=NAVY)
    for i, (name, st) in enumerate(sorted(summary["sources"].items()), r + 1):
        ws.cell(row=i, column=1, value=name)
        cell = ws.cell(row=i, column=2, value=st["status"])
        cell.fill = PatternFill("solid", fgColor={"ok": "C6EFCE", "partial": "FFF2CC",
                                                   "skipped": "EDEDED"}.get(st["status"], "F8CBAD"))
        ws.cell(row=i, column=3, value=st["count"])
        ws.cell(row=i, column=4, value=st.get("note", "")).alignment = Alignment(wrap_text=True)
    r = i + 2 if summary["sources"] else r + 2
    ws.cell(row=r, column=1, value="Dropped jobs by reason").font = Font(bold=True)
    for k, (reason, n) in enumerate(sorted(summary.get("dropped", {}).items(), key=lambda x: -x[1]), r + 1):
        ws.cell(row=k, column=1, value=reason)
        ws.cell(row=k, column=2, value=n)


def build_workbook(path: Path, new_matches: list[dict], open_matches: list[dict],
                   tracked: list[dict], summary: dict) -> Path:
    wb = Workbook()
    wb.remove(wb.active)
    _job_sheet(wb, "New Today", new_matches, "No new matching jobs today.")
    _job_sheet(wb, "All Open Matches", open_matches, "No open matches yet.")
    _job_sheet(wb, "Excellent Matches", [j for j in open_matches if j["category"] == "Excellent"],
               "No excellent matches open right now.")
    _tracker_sheet(wb, tracked)
    _summary_sheet(wb, summary)
    wb.properties.title = f"Job matches {datetime.now():%Y-%m-%d}"
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path
