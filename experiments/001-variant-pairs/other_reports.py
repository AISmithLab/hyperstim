"""Full pair reports for step 3 (PLAN.md, Step 3): a detached, resumable job.

    systemd-run --user --scope -p MemoryMax=10G --unit=exp001-other-reports \
        uv run python 001-variant-pairs/other_reports.py

For each kind of reuse (other.KINDS: re-skin; captions and new intros), the families of pairs
confirmed frame by frame (downloaded on the user's laptop, at least half of each video the same
animation) get n - 1 reports: each version against the family's earliest where they were labelled,
else along the links (report_selection.spanning_pairs), as in part 2. Each report is part 2's
prepare -> score -> report (run_reports.run_pair), named Oth-<a>-<b>, one at a time and only while
MIN_FREE_GB of memory is free; logged to results/other/reports.tsv. A step that stops on the
day's API budget waits for the next Pacific day and runs again. Never downloads: a pair waits
until both videos are in the cache. Every PASS_S it looks for newly confirmed pairs.
"""

from __future__ import annotations

import sqlite3
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(HERE))

import other  # noqa: E402
import report_selection  # noqa: E402
import run_reports  # noqa: E402

import yt  # noqa: E402

LOG = other.OUT / "reports.tsv"
PREFIX = "Oth"          # report names: Oth-<a>-<b> (3 characters, as part 2's AxA/AxB/BxB)
MIN_FREE_GB = 6.0
PASS_S = 300


def name_of(a: str, b: str) -> str:
    return run_reports.name_of(a, b, PREFIX)


def select(rows: list[tuple], published: dict[str, str]) -> list[dict]:
    """Report pairs from counting pairs: rows (a, b, channel, kind, status) with status "confirmed"
    only. Per kind and family, the spanning pairs from the earliest version; each as
    {"a", "b", "kind", "name"}, A the pair's earlier version."""
    out = []
    for kind in other.KINDS:
        conf = [(a, b) for a, b, _, k, st in rows if k == kind and st == "confirmed"]
        edges = {frozenset(e) for e in conf}
        for fam in other.families(conf):
            for x, y in report_selection.spanning_pairs(set(fam), edges, published):
                a, b = (x, y) if (published[x], x) <= (published[y], y) else (y, x)
                out.append({"a": a, "b": b, "kind": kind, "name": name_of(a, b)})
    return out


def counting_rows(con: sqlite3.Connection) -> tuple[list[tuple], dict[str, str]]:
    """(a, b, channel, kind, status) for every counting pair, and the videos' publish times."""
    rows = []
    for kind, labels in other.KINDS.items():
        rows += [(r[0], r[1], r[2], kind, r[7]) for r in other.reskin_rows(con, labels)]
    vids = {v for r in rows for v in r[:2]}
    published = {}
    for v in vids:
        r = con.execute("SELECT published FROM videos WHERE id = ?", (v,)).fetchone()
        published[v] = (r[0] if r else "") or ""
    return rows, published


def stopped_on_budget(name: str) -> bool:
    """Whether the report's last failed step stopped on the day's API budget."""
    for step in run_reports.STEPS:
        p = ROOT / "cache" / "report" / f"{name}.{step}.log"
        if p.exists() and "API budget" in p.read_text():
            return True
    return False


def run() -> None:
    con = sqlite3.connect(f"file:{other.DB}?mode=ro", uri=True, timeout=120)
    k = 0
    while True:
        rows, published = counting_rows(con)
        sel = select(rows, published)
        done = run_reports.done_names(("ok", "failed"), LOG)
        todo = [p for p in sel if p["name"] not in done
                and yt.video_path(p["a"]).exists() and yt.video_path(p["b"]).exists()]
        for p in todo:
            while run_reports.mem_free_gb() < MIN_FREE_GB:
                time.sleep(60)
            state = run_reports.run_pair(p["a"], p["b"], PREFIX, k, log=LOG)
            k += 1
            if state == "failed" and stopped_on_budget(p["name"]):
                wait = max(60.0, other.next_pacific_day() - time.time())
                other.log_event(f"report {p['name']} waits {wait / 3600:.1f} h for the next day's API units")
                time.sleep(wait)
                run_reports.write_log(p["name"], "retry", False, {}, "API budget", log=LOG)
                break  # take the list up again: it runs this pair first
        else:
            time.sleep(PASS_S)


if __name__ == "__main__":
    try:
        run()
    except Exception:
        other.log_event("reports crashed: " + traceback.format_exc())
        raise
