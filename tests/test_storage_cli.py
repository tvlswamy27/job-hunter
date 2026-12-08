from datetime import datetime, timedelta, timezone

import pytest

from jobhunter.__main__ import main
from jobhunter.models import Job
from jobhunter.pipeline.normalize import normalize
from jobhunter.storage import Store


def stored_job(store, title="Data Analyst", company="Acme", seen=None):
    j = normalize(Job(source="lever", source_id="1", title=title, company=company, location="Pune",
                      apply_url="https://x/1"))
    j.category, j.score = "Good", 66
    return j, store.upsert(j, seen or datetime.now(timezone.utc).isoformat(timespec="seconds"))


def test_upsert_merges_links_and_keeps_first_seen(tmp_path):
    store = Store(tmp_path / "jobs.db")
    j, new = stored_job(store, seen="2026-12-01T00:00:00+00:00")
    assert new
    j.links = [{"source": "adzuna", "url": "https://adz/1"}]
    assert not store.upsert(j, "2026-12-02T00:00:00+00:00")
    row = store.jobs()[0]
    assert row["first_seen"].startswith("2026-12-01") and row["last_seen"].startswith("2026-12-02")
    assert {l["source"] for l in row["links"]} == {"lever", "adzuna"}


def test_close_stale(tmp_path):
    store = Store(tmp_path / "jobs.db")
    old = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat(timespec="seconds")
    stored_job(store, seen=old)
    assert store.close_stale(7) == 1


def test_application_status_validation(tmp_path):
    store = Store(tmp_path / "jobs.db")
    j, _ = stored_job(store)
    with pytest.raises(ValueError):
        store.set_application(j.key, "maybe")
    store.set_application(j.key, "applied")
    store.set_application(j.key, "interview", notes="HR round Friday")
    row = store.jobs()[0]
    assert row["app_status"] == "interview" and row["applied_on"] and row["app_notes"] == "HR round Friday"


def test_cli_track(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("JOBHUNTER_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)   # CI hides company names in its output
    store = Store(tmp_path / "jobs.db")
    j, _ = stored_job(store)
    store.close()
    assert main(["track", j.short_id, "applied", "--notes", "referral"]) == 0
    assert "Marked 'Data Analyst' at Acme as applied" in capsys.readouterr().out
    assert main(["track", "zzzzzzzz", "applied"]) == 1
    assert main(["stats"]) == 0


def test_skip_if_done_today(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("JOBHUNTER_DATA_DIR", str(tmp_path))
    store = Store(tmp_path / "jobs.db")
    rid = store.start_run()
    store.finish_run(rid, "ok", scanned=1)
    store.close()
    assert main(["run", "--skip-if-done-today"]) == 0
    assert "already finished" in capsys.readouterr().out


def test_failed_run_does_not_count_as_done(tmp_path):
    from jobhunter.run import IST
    store = Store(tmp_path / "jobs.db")
    store.finish_run(store.start_run(), "failed")
    assert not store.succeeded_today(IST)
    store.finish_run(store.start_run(), "partial")
    assert store.succeeded_today(IST)
