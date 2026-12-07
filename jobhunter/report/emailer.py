"""Builds and sends the daily email (Gmail SMTP + App Password)."""
from __future__ import annotations

import html
import smtplib
from email.message import EmailMessage
from pathlib import Path

CAT_COLOR = {"Excellent": "#1e7b34", "Good": "#1f5fa8", "Possible": "#9c6500"}


def subject_line(summary: dict, date_label: str) -> str:
    n, exc = summary["new_matches"], summary.get("new_excellent", 0)
    if n == 0:
        return f"Job Hunter - no new matches ({summary['scanned']:,} scanned) - {date_label}"
    extra = f" ({exc} excellent)" if exc else ""
    return f"Job Hunter - {n} new match{'es' if n != 1 else ''}{extra} - {date_label}"


def _row(j: dict) -> str:
    e = html.escape
    color = CAT_COLOR.get(j["category"], "#555")
    url = j["apply_url"] or (j["links"][0]["url"] if j["links"] else "")
    where = j["city"] or j["location"] or ""
    skills = [r for r in j["reasons"] if r.startswith("Skills:")]
    exp = "Not stated" if j["exp_min"] is None else (
        f"{j['exp_min']:g}-{j['exp_max']:g} yrs" if j["exp_max"] is not None else f"{j['exp_min']:g}+ yrs")
    return f"""<tr>
<td style="padding:8px;border-bottom:1px solid #eee;"><b style="color:{color}">{j['score']:.0f}</b><br>
<span style="font-size:11px;color:{color}">{e(j['category'])}</span></td>
<td style="padding:8px;border-bottom:1px solid #eee;"><b>{e(j['title'])}</b><br>{e(j['company'])} · {e(where)}<br>
<span style="font-size:12px;color:#666">{e(' · '.join([exp] + skills))}</span></td>
<td style="padding:8px;border-bottom:1px solid #eee;white-space:nowrap;">
<a href="{e(url)}" style="display:inline-block;background:#1F3A5F;color:#fff;padding:6px 12px;border-radius:4px;text-decoration:none;">Apply</a>
<div style="font-size:11px;color:#999;margin-top:6px;">ID {j['key'][:8]}</div></td></tr>"""


def build_html(summary: dict, top: list[dict], date_label: str) -> str:
    stats = (f"Scanned <b>{summary['scanned']:,}</b> postings from {summary['sources_ok']} sources · "
             f"<b>{summary['new_jobs']}</b> new jobs · <b>{summary['new_matches']}</b> new matches · "
             f"{summary['open_matches']} open matches in total")
    failed = [n for n, s in summary["sources"].items() if s["status"] == "failed"]
    warn = (f'<p style="color:#b00020">Sources with errors: {html.escape(", ".join(failed))} '
            f"(see Run Summary sheet)</p>") if failed else ""
    if top:
        table = ('<table style="border-collapse:collapse;width:100%;max-width:720px;font-size:14px">'
                 + "".join(_row(j) for j in top) + "</table>")
    else:
        table = "<p>No new jobs passed your filters today. The full list is in the attachment.</p>"
    return f"""<html><body style="font-family:Segoe UI,Arial,sans-serif;color:#222;">
<h2 style="color:#1F3A5F;margin-bottom:4px;">Your job matches - {html.escape(date_label)}</h2>
<p style="color:#555;margin-top:0;">{stats}</p>{warn}
{table}
<p style="font-size:12px;color:#777;margin-top:18px;">The attached Excel has every open match, your application
tracker and the run summary. To mark a job as applied, run the <i>Track application</i> workflow on GitHub with
the job ID.</p></body></html>"""


def build_message(sender: str, to: str, subject: str, html_body: str, attachment: Path) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = f"Job Hunter <{sender}>"
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content("Your daily job matches are in the attached Excel file. "
                    "Open this email in an HTML-capable client for the summary.")
    msg.add_alternative(html_body, subtype="html")
    msg.add_attachment(attachment.read_bytes(), maintype="application",
                       subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       filename=attachment.name)
    return msg


def send(msg: EmailMessage, user: str, app_password: str) -> None:
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as s:
        s.login(user, app_password)
        s.send_message(msg)
