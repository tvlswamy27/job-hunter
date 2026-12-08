"""Command line:

  python -m jobhunter run                  full daily run (collect, match, Excel, email)
  python -m jobhunter run --no-email       same, without sending the email
  python -m jobhunter run --dry-run        build the email but save it as a .eml file instead
  python -m jobhunter run --only workday,lever
  python -m jobhunter track 3f9a1c2e applied --notes "referral from Ravi"
  python -m jobhunter test-source workday  fetch one source and show what it finds
  python -m jobhunter discover             find the ATS behind companies in `to_discover`
  python -m jobhunter stats                recent runs and database counts
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys

from jobhunter import config
from jobhunter.storage import APPLICATION_STATUSES, Store


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def cmd_run(args, settings) -> int:
    from jobhunter.run import IST, run  # noqa: PLC0415 - keeps `track` fast
    if args.skip_if_done_today:
        store = Store(settings.db_path)
        done = store.succeeded_today(IST)
        store.close()
        if done:
            print("Today's run already finished; nothing to do (backup schedule slot).")
            return 0
    only = [s.strip() for s in args.only.split(",")] if args.only else None
    summary = run(settings, only=only, send=not args.no_email, dry_run=args.dry_run)
    print(f"\nScanned {summary['scanned']} | unique {summary['unique']} | new {summary['new_jobs']} | "
          f"new matches {summary['new_matches']} | open matches {summary['open_matches']}")
    for name, s in sorted(summary["sources"].items()):
        print(f"  {name:<16} {s['status']:<8} {s['count']:>5}  {s.get('note', '')[:90]}")
    print(f"Report: {summary['report']}\nEmail: {summary['email']}")
    return 1 if summary["status"] == "failed" else 0


def cmd_track(args, settings) -> int:
    store = Store(settings.db_path)
    hit = store.find_by_short_id(args.job_id)
    if not hit:
        print(f"No job with ID starting '{args.job_id}'.")
        return 1
    if "ambiguous" in hit:
        print("Several jobs match that ID, use more characters:")
        for r in hit["ambiguous"]:
            print(f"  {r['key'][:12]}  {r['title']} - {r['company']}")
        return 1
    store.set_application(hit["key"], args.status, args.notes or "", args.follow_up or "")
    store.close()
    if os.environ.get("GITHUB_ACTIONS"):      # public repo logs: don't reveal where you applied
        print(f"Updated job {args.job_id[:8]} -> {args.status}.")
    else:
        print(f"Marked '{hit['title']}' at {hit['company']} as {args.status}.")
    return 0


def cmd_test_source(args, settings) -> int:
    from jobhunter.pipeline.matcher import Matcher  # noqa: PLC0415
    from jobhunter.pipeline.normalize import normalize  # noqa: PLC0415
    from jobhunter.sources import ALL_SOURCES  # noqa: PLC0415
    if args.name not in ALL_SOURCES:
        print("Sources:", ", ".join(ALL_SOURCES))
        return 1
    matcher = Matcher(settings.profile)
    if args.company:
        key = args.name
        settings.companies[key] = [c for c in settings.companies.get(key, [])
                                   if c.get("name", "").lower() == args.company.lower()]
    src = ALL_SOURCES[args.name](settings, title_filter=matcher.title_ok)
    jobs = [normalize(j) for j in src.fetch()]
    for j in jobs[: args.limit]:
        verdict = matcher.hard_filter(j) or "KEEP"
        print(f"- {j.title[:60]:<60} | {j.company[:20]:<20} | {(j.city or j.location)[:22]:<22} | "
              f"{j.experience_label:<10} | {verdict}")
    print(f"\n{len(jobs)} jobs, {len(src.errors)} errors")
    for e in src.errors[:10]:
        print("  error:", e)
    return 0


def cmd_discover(args, settings) -> int:
    from jobhunter.sources.base import make_session  # noqa: PLC0415
    from jobhunter.sources.discover import discover, report_text  # noqa: PLC0415
    todo = settings.companies.get("to_discover") or []
    results = discover(todo[: args.limit] if args.limit else todo, make_session(settings))
    text = report_text(results)
    print(text)
    if args.email:
        from email.message import EmailMessage  # noqa: PLC0415

        from jobhunter.report.emailer import send  # noqa: PLC0415
        user, pw = settings.secret("GMAIL_ADDRESS"), settings.secret("GMAIL_APP_PASSWORD")
        if not (user and pw):
            print("Gmail secrets not set; not emailing.")
            return 1
        msg = EmailMessage()
        msg["From"], msg["To"] = f"Job Hunter <{user}>", settings.secret("EMAIL_TO") or user
        found = sum("yaml" in r for r in results)
        msg["Subject"] = f"Job Hunter - company discovery: {found} of {len(results)} boards found"
        msg.set_content("Paste the lines below into config/companies.yaml and remove those companies "
                        "from to_discover.\n\n" + text)
        send(msg, user, pw)
        print("Emailed the result.")
    return 0


def cmd_stats(args, settings) -> int:
    store = Store(settings.db_path)
    q = lambda sql: store.db.execute(sql).fetchone()[0]  # noqa: E731
    open_sql = ("SELECT COUNT(*) FROM jobs WHERE is_open=1 AND category IN ('Excellent','Good','Possible') "
                "AND (excluded='' OR excluded IS NULL)")
    print(f"Jobs stored: {q('SELECT COUNT(*) FROM jobs')} | open matches: {q(open_sql)} | "
          f"tracked applications: {q('SELECT COUNT(*) FROM applications')}")
    for r in store.last_runs(args.limit):
        stats = json.loads(r["source_stats"] or "{}")
        bad = [k for k, v in stats.items() if v["status"] == "failed"]
        print(f"#{r['run_id']} {r['started_at'][:16]} {r['status']:<8} scanned={r['scanned']} "
              f"new={r['new_jobs']} matches={r['new_matches']} {'failed: ' + ','.join(bad) if bad else ''}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="jobhunter", description="Personal Job Hunter")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="full daily run")
    r.add_argument("--no-email", action="store_true")
    r.add_argument("--dry-run", action="store_true", help="save the email as .eml instead of sending")
    r.add_argument("--only", help="comma separated source names")
    r.add_argument("--skip-if-done-today", action="store_true",
                   help="exit quietly if a run already succeeded today (used by the backup schedule slots)")
    r.set_defaults(fn=cmd_run)

    t = sub.add_parser("track", help="update your application tracker")
    t.add_argument("job_id", help="ID from the Excel/email (first 8 characters are enough)")
    t.add_argument("status", choices=APPLICATION_STATUSES)
    t.add_argument("--notes")
    t.add_argument("--follow-up", help="YYYY-MM-DD")
    t.set_defaults(fn=cmd_track)

    s = sub.add_parser("test-source", help="try one source")
    s.add_argument("name")
    s.add_argument("--company", help="only this company (by name)")
    s.add_argument("--limit", type=int, default=40)
    s.set_defaults(fn=cmd_test_source)

    d = sub.add_parser("discover", help="find the ATS behind career pages")
    d.add_argument("--limit", type=int, default=0)
    d.add_argument("--email", action="store_true", help="email the result to yourself")
    d.set_defaults(fn=cmd_discover)

    st = sub.add_parser("stats", help="recent runs")
    st.add_argument("--limit", type=int, default=10)
    st.set_defaults(fn=cmd_stats)

    args = p.parse_args(argv)
    _setup_logging(args.verbose)
    return args.fn(args, config.load())


if __name__ == "__main__":
    sys.exit(main())
