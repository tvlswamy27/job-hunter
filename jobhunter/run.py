"""One daily run: collect -> clean -> dedupe -> filter -> AI read -> score -> save -> Excel -> email."""
from __future__ import annotations

import logging
from collections import Counter
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from jobhunter.config import Settings
from jobhunter.models import Job
from jobhunter.pipeline.dedupe import dedupe
from jobhunter.pipeline.llm import LLMExtractor
from jobhunter.pipeline.matcher import Matcher
from jobhunter.pipeline.normalize import normalize
from jobhunter.pipeline.semantic import SemanticScorer
from jobhunter.report import emailer
from jobhunter.report.excel import build_workbook
from jobhunter.sources import ALL_SOURCES
from jobhunter.sources.base import SourceSkipped, make_session
from jobhunter.storage import Store, now_iso

log = logging.getLogger("jobhunter.run")
IST = ZoneInfo("Asia/Kolkata")
MATCH_CATEGORIES = ("Excellent", "Good", "Possible")
# Jobs dropped for these reasons are not stored (thousands of unrelated roles a day).
NOT_STORED = {"Title not relevant", "Seniority/function in title"}


def collect(settings: Settings, matcher: Matcher, only: list[str] | None = None,
            instances: dict | None = None) -> tuple[list[Job], dict]:
    session = make_session(settings)
    jobs, stats = [], {}
    for name, cls in ALL_SOURCES.items():
        if only and name not in only:
            continue
        if not settings.source_enabled(name):
            stats[name] = {"status": "skipped", "count": 0, "note": "disabled in settings.yaml"}
            continue
        src = (instances or {}).get(name) or cls(settings, session=session, title_filter=matcher.title_ok)
        try:
            got = list(src.fetch())
        except SourceSkipped as e:
            stats[name] = {"status": "skipped", "count": 0, "note": str(e)}
            continue
        except Exception as e:  # noqa: BLE001 - one source never breaks the run
            stats[name] = {"status": "failed", "count": 0, "note": f"{type(e).__name__}: {str(e)[:150]}"}
            log.error("Source %s failed: %s", name, e)
            continue
        nf = getattr(src, "not_found", [])
        other = [e for e in src.errors if "board not found" not in e]
        status = "ok" if not src.errors else ("partial" if got else "failed")
        note = "; ".join(other[:4]) + (f" (+{len(other) - 4} more)" if len(other) > 4 else "")
        if nf:
            note = (note + " | " if note else "") + f"{len(nf)} boards not found: {', '.join(nf)}"
        stats[name] = {"status": status, "count": len(got), "note": note}
        log.info("%-16s %5d jobs  %s", name, len(got), status)
        jobs.extend(got)
    return jobs, stats


def run(settings: Settings, only: list[str] | None = None, send: bool = True, dry_run: bool = False,
        instances: dict | None = None, semantic: SemanticScorer | None = None) -> dict:
    store = Store(settings.db_path)
    run_id = store.start_run()
    seen_at = now_iso()
    matcher = Matcher(settings.profile)
    existing = store.existing_keys()
    llm_known = {r["key"]: r for r in store.db.execute(
        "SELECT key, exp_min, exp_max FROM jobs WHERE exp_source = 'llm'")}

    raw, source_stats = collect(settings, matcher, only, instances)

    # 1. clean + dedupe ------------------------------------------------------
    cleaned = []
    for j in raw:
        try:
            cleaned.append(normalize(j))
        except Exception as e:  # noqa: BLE001
            log.warning("Could not normalise %s/%s: %s", j.source, j.source_id, e)
    jobs = dedupe(cleaned)

    # 2. hard filters (reuse earlier AI reads so we never pay twice) ---------
    for j in jobs:
        if j.key in llm_known and j.exp_source != "text":
            k = llm_known[j.key]
            j.exp_min, j.exp_max, j.exp_source = k["exp_min"], k["exp_max"], "llm"
        j.excluded = matcher.hard_filter(j)

    # 3. optional Gemini read of new jobs whose experience is unknown --------
    llm_cfg = settings.settings.get("matching", {}).get("llm", {})
    llm_calls = 0
    api_key = settings.secret("GEMINI_API_KEY")
    if llm_cfg.get("enabled", True) and api_key:
        todo = [j for j in jobs if not j.excluded and j.exp_min is None and j.key not in existing
                and len(j.description) > 300]
        todo.sort(key=lambda j: -matcher.title_match(j.title)[1])
        extractor = LLMExtractor(api_key, llm_cfg.get("model", "gemini-flash-latest"),
                                 float(llm_cfg.get("seconds_between_calls", 5)))
        for j in todo[: int(llm_cfg.get("max_jobs_per_run", 40))]:
            if extractor.apply(j):
                j.excluded = matcher.hard_filter(j)
        llm_calls = extractor.calls

    # 4. semantic resume match + score --------------------------------------
    kept = [j for j in jobs if not j.excluded]
    m_cfg = settings.settings.get("matching", {})
    scorer = semantic or SemanticScorer(settings.profile.get("resume_summary", ""),
                                        m_cfg.get("semantic_engine", "auto"), m_cfg.get("embedding_model", ""))
    with_text = [j for j in kept if len(j.description) >= 200]
    sims = dict(zip((j.key for j in with_text),
                    scorer.similarities([f"{j.title}. {j.description[:3000]}" for j in with_text])))
    for j in kept:
        matcher.score(j, scorer.to_points(sims[j.key]) if j.key in sims else None)

    # 5. save ---------------------------------------------------------------
    dropped = Counter(_reason_group(j.excluded) for j in jobs if j.excluded)
    new_keys = []
    for j in jobs:
        if j.excluded in NOT_STORED:
            if j.key in existing:        # was stored earlier, rules changed: take it out of the matches
                store.db.execute("UPDATE jobs SET excluded = ?, category = '', last_seen = ? WHERE key = ?",
                                 (j.excluded, seen_at, j.key))
            continue
        if store.upsert(j, seen_at) and not j.excluded and j.category in MATCH_CATEGORIES:
            new_keys.append(j.key)
    new_jobs = sum(1 for j in jobs if j.key not in existing and j.excluded not in NOT_STORED)
    store.close_stale(int(settings.settings.get("storage", {}).get("close_after_days_unseen", 7)))
    store.db.commit()

    # 6. report -------------------------------------------------------------
    cats = ",".join(f"'{c}'" for c in MATCH_CATEGORIES)
    new_rows = store.jobs(f"j.key IN ({','.join('?' * len(new_keys))})", tuple(new_keys)) if new_keys else []
    open_rows = store.jobs(f"j.is_open = 1 AND (j.excluded = '' OR j.excluded IS NULL) AND j.category IN ({cats})")
    tracked = store.jobs("a.status IS NOT NULL")
    failed = [n for n, s in source_stats.items() if s["status"] == "failed"]
    ran = [n for n, s in source_stats.items() if s["status"] != "skipped"]
    status = "failed" if ran and len(failed) == len(ran) else ("partial" if failed else "ok")
    now_ist = datetime.now(IST)
    summary = {
        "run_time": now_ist.strftime("%d %b %Y, %I:%M %p"), "status": status,
        "scanned": len(raw), "unique": len(jobs), "new_jobs": new_jobs,
        "new_matches": len(new_rows), "new_excellent": sum(r["category"] == "Excellent" for r in new_rows),
        "open_matches": len(open_rows), "sources": source_stats,
        "sources_ok": sum(s["status"] in ("ok", "partial") for s in source_stats.values()),
        "dropped": dict(dropped), "engine": scorer.engine, "llm_calls": llm_calls,
    }
    report_path = settings.output_dir / f"Job_Matches_{now_ist:%Y-%m-%d}.xlsx"
    build_workbook(report_path, new_rows, open_rows, tracked, summary)
    _prune_reports(settings.output_dir, keep=7)
    summary["report"] = str(report_path)

    # 7. email --------------------------------------------------------------
    summary["email"] = _deliver(settings, summary, new_rows, report_path, now_ist, send, dry_run)
    store.finish_run(run_id, status, scanned=len(raw), unique_jobs=len(jobs), new_jobs=new_jobs,
                     new_matches=len(new_rows), source_stats=source_stats)
    store.close()
    return summary


def _deliver(settings: Settings, summary: dict, new_rows: list[dict], report: Path,
             now_ist: datetime, send: bool, dry_run: bool) -> str:
    e_cfg = settings.settings.get("email", {})
    if not send:
        return "not requested"
    if not new_rows and not e_cfg.get("send_when_no_new_matches", True):
        return "skipped (no new matches)"
    order = ["Excellent", "Good", "Possible"]
    min_cat = e_cfg.get("min_category_for_email", "Good")
    allowed = set(order[: order.index(min_cat) + 1]) if min_cat in order else set(order)
    top = [r for r in new_rows if r["category"] in allowed][: int(e_cfg.get("top_in_body", 10))]
    date_label = now_ist.strftime("%d %b %Y")
    sender = settings.secret("GMAIL_ADDRESS") or "you@example.com"
    to = settings.secret("EMAIL_TO") or sender
    msg = emailer.build_message(sender, to, emailer.subject_line(summary, date_label),
                                emailer.build_html(summary, top, date_label), report)
    if dry_run or not settings.secret("GMAIL_APP_PASSWORD") or not settings.secret("GMAIL_ADDRESS"):
        eml = report.with_suffix(".eml")
        eml.write_bytes(bytes(msg))
        return f"saved to {eml.name} ({'dry run' if dry_run else 'Gmail secrets not set'})"
    emailer.send(msg, sender, settings.secret("GMAIL_APP_PASSWORD"))
    return "sent"


def _reason_group(reason: str) -> str:
    if reason.startswith("Needs"):
        return "Asks for too much experience"
    if reason.startswith("Posted"):
        return "Posting too old"
    return reason


def _prune_reports(folder: Path, keep: int) -> None:
    for pattern in ("Job_Matches_*.xlsx", "Job_Matches_*.eml"):
        files = sorted(folder.glob(pattern))
        for f in files[:-keep]:
            f.unlink(missing_ok=True)
