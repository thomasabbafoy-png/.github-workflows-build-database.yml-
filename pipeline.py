#!/usr/bin/env python3
"""Scrollodex import pipeline. Python 3.9+, standard library only.

  python3 pipeline.py all --limit 200     small sample
  python3 pipeline.py all                 everything (resumable: run again to continue)
"""
import argparse, json, sys, time
from pathlib import Path
import wikidata, database

def write_progress(data, cache, complete=False, extra=None):
    """Always write a report.json so the workflow can upload it."""
    stats = {
        "complete": complete,
        "discovered": len(cache.titles()) if hasattr(cache, "titles") else 0,
        "cached_entities": cache.db.execute("SELECT COUNT(*) FROM entities").fetchone()[0],
        "timestamp": time.time(),
    }
    if extra:
        stats.update(extra)
    # If we have a real DB, enrich with its report
    db_path = data / "scrollodex.sqlite"
    if complete and db_path.exists():
        try:
            import sqlite3
            con = sqlite3.connect(db_path)
            stats.update(database.report(con))
            con.close()
        except Exception as e:
            stats["db_error"] = str(e)
    (data / "report.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    print(json.dumps(stats, indent=2), flush=True)

def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("stage", choices=["discover", "fetch", "build", "report", "export", "all"])
    p.add_argument("--limit", type=int, default=0, help="sample: at most N films and N TV series")
    p.add_argument("--max-minutes", type=float, default=0, help="stop downloading after this long")
    p.add_argument("--refresh-days", type=float, help="re-download records older than this")
    p.add_argument("--data", default="data")
    a = p.parse_args()
    data = Path(a.data)
    data.mkdir(exist_ok=True)
    cache = wikidata.Cache(data / "cache.sqlite")
    deadline = time.time() + a.max_minutes * 60 if a.max_minutes else None
    run = lambda name: a.stage in (name, "all")

    if run("discover") and (a.stage == "discover" or a.refresh_days is not None or not cache.discovered_with(a.limit)):
        print("Finding film and TV IDs...", flush=True)
        wikidata.discover(cache, a.limit)

    kinds = [k for _, k in cache.titles()]
    print(f"{len(kinds)} titles discovered: {kinds.count('film')} films, {kinds.count('tv')} TV series", flush=True)

    if run("fetch"):
        ok = wikidata.fetch_all(cache, deadline, a.refresh_days)
        if not ok:
            print("Stopped early (time limit or Wikidata busy). Progress is saved; run again to continue. Database not rebuilt.", flush=True)
            write_progress(data, cache, complete=False, extra={"status": "interrupted", "message": "fetch incomplete"})
            return 0
    if a.stage in ("fetch", "discover"):
        write_progress(data, cache, complete=False, extra={"status": a.stage})
        return 0

    # Full build only when fetch finished
    builder = database.Builder(data / "scrollodex.sqlite", cache)
    if run("build"):
        builder.build()
    if run("export"):
        database.export(builder.db, data / "export")
    write_progress(data, cache, complete=True)
    return 0

if __name__ == "__main__":
    sys.exit(main())
