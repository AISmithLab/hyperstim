"""Step 3's pages (PLAN.md, Step 3) in part 2's groups-page format: one page per kind of reuse
(re-skin; captions and new intros), each its own private artifact.

    uv run python 001-variant-pairs/build_other_site.py [--kind re-skin|overlay|re-edit]

Writes cache/other/site-groups/<kind>/ with build_search_site.py's parts: one card per group (videos
of one channel linked by counting pairs: confirmed frame by frame, or confident from the images),
its versions as strips (thumbnail, frames at 1/4, 1/2, 3/4) in a sortable table, its pairs, a star
and a note, and its full reports (other_reports.py), opened in the side panel, with the all-versions
report (group.html, synced players). Videos come from the artifact's asset store
(cache/other/site-groups/<kind>.assets.json: video ID -> URL, filled after uploading the files listed
in <kind>.upload.json, viewer copies in cache/other/viewer/). Views and likes are left out
everywhere: these families are the views test's hold-out set.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(HERE))

import build_report  # noqa: E402
import build_search_report as base  # noqa: E402
import build_search_site as site  # noqa: E402
import other  # noqa: E402
import other_reports  # noqa: E402
import search_story as story  # noqa: E402

import yt  # noqa: E402

OUT = other.CACHE / "site-groups"
VIEWER = other.CACHE / "viewer"
MAX_ASSET = 14_500_000  # bytes: a longer video is re-encoded to fit the asset store
ASSET_LIMIT = 20_000_000  # bytes: the asset store takes no larger file
PAGES = {
    "re-skin": {
        "title": "Re-skins Elsewhere",
        "lead": "The same animation, re-skinned, inside other studios' "
        "channels: a new look (colors, backgrounds, characters) over at least half of each video. "
        "Each group is one channel's versions.",
        "short": "Re-skins",
    },
    "overlay": {
        "title": "Captions and Intros",
        "lead": "The same animation published again with only on-screen "
        "text (lyrics, captions) or a new intro or ending added, inside other studios' channels. Each "
        "group is one channel's versions.",
        "short": "Captions and new intros",
    },
    "re-edit": {
        "title": "Re-edits Elsewhere",
        "lead": "The same footage cut again, inside other studios' channels: shots swapped, reordered or "
        "left out, with the look unchanged, over at least half of each video. Each group is one "
        "channel's versions.",
        "short": "Re-edits",
    },
}
STATUS_TEXT = {"confirmed": "Confirmed frame by frame", "images": "From the images, not downloaded yet"}


def viewer_copy(v: str) -> Path | None:
    """The video as the page plays it: the download itself, or re-encoded under MAX_ASSET bytes."""
    src = yt.video_path(v)
    if not src.exists():
        return None
    dst = VIEWER / f"{v}.mp4"
    if dst.exists():
        return dst if dst.stat().st_size <= ASSET_LIMIT else None
    VIEWER.mkdir(parents=True, exist_ok=True)
    if src.stat().st_size <= MAX_ASSET:
        shutil.copyfile(src, dst)
        return dst
    import media

    dur = media.probe(src)["duration"] or 1.0
    kbps = max(150, int(MAX_ASSET * 8 / 1000 / dur * 0.9) - 64)
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            str(src),
            "-c:v",
            "libx264",
            "-b:v",
            f"{kbps}k",
            "-maxrate",
            f"{kbps}k",
            "-bufsize",
            f"{2 * kbps}k",
            "-c:a",
            "aac",
            "-b:a",
            "64k",
            "-movflags",
            "+faststart",
            str(dst),
        ],
        check=True,
    )
    if dst.stat().st_size > ASSET_LIMIT:  # too long to fit even at the lowest rate: stills only
        dst.unlink()
        return None
    return dst


def groups_of(rows: list[dict], published: dict[str, str]) -> list[dict]:
    """Groups from counting pairs (dicts with a, b, channel, status, confidence, share, source): per
    channel, the videos the pairs connect, earliest first; groups with a confirmed pair first, then
    by size."""
    by_ch: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_ch[r["channel"]].append(r)
    out = []
    for ch, prs in by_ch.items():
        for fam in other.families([(r["a"], r["b"]) for r in prs]):
            fs = set(fam)
            gp = [r for r in prs if r["a"] in fs]
            out.append(
                {
                    "channel": ch,
                    "videos": sorted(fam, key=lambda v: (published.get(v, ""), v)),
                    "pairs": [
                        {
                            "a": r["a"],
                            "b": r["b"],
                            "type": STATUS_TEXT.get(r["status"], r["status"]),
                            "confidence": r["confidence"],
                            "share": r["share"],
                            "source": r["source"],
                        }
                        for r in gp
                    ],
                    "confirmed": sum(r["status"] == "confirmed" for r in gp),
                }
            )
    return sorted(
        out, key=lambda g: (g["confirmed"] == 0, -len(g["videos"]), published.get(g["videos"][0], ""))
    )


def load(con: sqlite3.Connection, kind: str) -> tuple[list[dict], dict, dict, dict]:
    """Counting pairs of this kind, the videos, the channels' titles and the agent's notes."""
    labels = other.KINDS[kind]
    q = (
        "SELECT a, b, channel, label, confidence, note, frame_short, frame_long, lag, ident_a, ident_b "
        f"FROM pairs WHERE label IN ({','.join('?' * len(other.REUSE))}) AND state = 'labelled'"
    )
    rows, notes, lags = [], {}, {}
    for a, b, ch, lab, conf, note, fs, fl, lag, ia, ib in con.execute(q, other.REUSE):
        lab = other.measured_label(lab, ia, ib)  # the pixels decide re-skin, re-edit or re-upload
        if lab not in labels:
            continue
        st = other.reskin_status(lab, conf or 0, fs, fl)
        if st not in ("confirmed", "images"):
            continue
        rows.append(
            {
                "a": a,
                "b": b,
                "channel": ch,
                "status": st,
                "confidence": conf or 0,
                "label": lab,
                "share": fs if st == "confirmed" else None,
                "source": "frames" if st == "confirmed" else "",
            }
        )
        notes[(a, b)] = note or ""
        if lag is not None and st == "confirmed":
            lags[(a, b)] = lag
    ids = {v for r in rows for v in (r["a"], r["b"])}
    vids = {}
    for v in ids:
        t, pub, dur, ch = con.execute(
            "SELECT title, published, duration, channel FROM videos WHERE id = ?", (v,)
        ).fetchone()
        vids[v] = {"side": ch, "title": t, "published": pub, "duration": dur, "views": None, "likes": None}
    names = dict(con.execute("SELECT id, title FROM channels"))
    return rows, vids, names, {"notes": notes, "lags": lags}


def parts_of(kind: str) -> list[str]:
    """A kind's pages, in order: one artifact each, since an artifact holds at most 1 GB of videos
    (human decision, 2026-11-19: a second page when one is full). Listed in parts.json."""
    p = OUT / "parts.json"
    return (json.loads(p.read_text()) if p.exists() else {}).get(kind, [kind])


def read_assets(part: str) -> dict[str, str]:
    p = OUT / f"{part}.assets.json"
    return json.loads(p.read_text()) if p.exists() else {}


def assign(groups: list[dict], parts: list[str], assets: dict[str, dict[str, str]]) -> dict[str, list[int]]:
    """Which page shows each group (by index): the first earlier page that already holds all its
    videos, else the last page, which takes the new groups."""
    out: dict[str, list[int]] = {p: [] for p in parts}
    for i, g in enumerate(groups):
        home = next(
            (p for p in parts[:-1] if g["confirmed"] and all(v in assets[p] for v in g["videos"])),
            parts[-1],
        )
        out[home].append(i)
    return out


def build(kind: str, urls: dict[str, str]) -> None:
    con = sqlite3.connect(f"file:{other.DB}?mode=ro", uri=True, timeout=60)
    rows, vids, names, extra = load(con, kind)
    published = {v: (r["published"] or "") for v, r in vids.items()}
    groups = groups_of(rows, published)
    all_rows, pub_all = other_reports.counting_rows(con)
    sel = [p for p in other_reports.select(all_rows, pub_all) if p["kind"] == kind]
    ok = {
        n
        for n in site.ok_reports(other_reports.LOG)
        if (HERE / "results" / f"{n}.json").exists() and (site.REPORTS / n).exists()
    }
    reports = [
        [p["name"] for p in sel if p["a"] in g["videos"] and p["b"] in g["videos"] and p["name"] in ok]
        for g in groups
    ]
    parts = parts_of(kind)
    assets_by = {p: read_assets(p) for p in parts}
    for part, idx in assign(groups, parts, assets_by).items():
        build_part(
            kind,
            part,
            parts,
            [(k + 1, groups[k], reports[k]) for k in idx],
            assets_by[part],
            urls,
            (rows, vids, names, extra, sel),
        )


def build_part(
    kind: str,
    part: str,
    parts: list[str],
    chosen: list[tuple[int, dict, list[str]]],
    assets: dict[str, str],
    urls: dict[str, str],
    loaded: tuple,
) -> Path:
    """One page of a kind: its groups (numbered as on the whole kind), their reports and videos."""
    rows, vids, names, extra, sel = loaded
    page = PAGES[kind]
    dest = OUT / part
    dest.mkdir(parents=True, exist_ok=True)
    groups = [g for _, g, _ in chosen]
    reports = [r for _, _, r in chosen]
    nums = [k for k, _, _ in chosen]
    names_built = [n for g in reports for n in g]
    videos = site.asset_videos(names_built, assets)
    (dest / "videos.json").write_text(json.dumps(videos, indent=1))
    titles = {}
    for n in names_built:
        data = build_report.public_data(HERE / "results" / f"{n}.json", holdout=True)
        titles[n] = site.short_title(data)
        build_report.write_pair(
            n,
            data,
            dest / "pairs" / n,
            site=True,
            quality=site.QUALITY,
            scale=site.SCALE,
            stills_from=site.REPORTS / n,
            frames=not videos[n]["a"],
        )
        for k in ("a", "b"):  # videos come from the asset store, never copied in
            (dest / "pairs" / n / f"{k}.mp4").unlink(missing_ok=True)
    for d in (dest / "pairs").glob("*") if (dest / "pairs").exists() else []:
        if d.name not in names_built:
            shutil.rmtree(d)
    sources = site.saturation_sources()
    inten = {
        key: (
            site.saturation_by_video(sources, key),
            sorted(site.read_saturation(site.REFERENCE, key).values()),
        )
        for key, _, _ in site.LEVELS
    }
    strips = base.Strips(dest, make=base.video_strip)
    strips.slots, strips.written = {}, {}
    sections = []
    for j, (k, g) in enumerate(zip(nums, groups, strict=True)):
        n_conf = g["confirmed"]
        where = f"{names.get(g['channel'], g['channel'])} · " + (
            f"{n_conf} of {len(g['pairs'])} pairs confirmed frame by frame"
            if n_conf
            else "from the images only; not downloaded yet"
        )
        sections.append(
            site.group_section(
                k,
                g,
                kind,
                vids,
                strips,
                extra["notes"],
                reports[j],
                titles,
                inten,
                audience=False,
                channel_names=names,
                where=where,
                overlap=True,
                group_report=bool(n_conf),
            )
        )
    feats = site.features_by_video(sources)
    data = [
        site.group_data(
            k,
            g,
            story.family_name([vids[v]["title"] for v in g["videos"]]),
            reports[j],
            vids,
            assets,
            feats,
            inten,
            extra["lags"],
            dest,
            audience=False,
            channel_names=names,
        )
        for j, (k, g) in enumerate(zip(nums, groups, strict=True))
    ]
    (dest / "group-data.json").write_text(json.dumps(data))
    head, style = site.split_style((HERE / "search_overview.html").read_text())
    (dest / "group.html").write_text(site.group_page(head, style, audience=False))
    n_v = sum(len(g["videos"]) for g in groups)
    n_conf = sum(g["confirmed"] for g in groups)
    n_rep = sum(map(len, reports))
    facts = "".join(
        f"<div class='fact'><span class='eyebrow'>{site.esc(a)}</span><b>{b}</b>"
        f"<span>{site.esc(c)}</span></div>"
        for a, b, c in (
            (
                "Groups",
                base.fmt(len(groups)),
                f"{base.fmt(n_v)} videos in {base.fmt(len({g['channel'] for g in groups}))} channels",
            ),
            (
                "Confirmed",
                base.fmt(n_conf),
                "pairs with at least half of each video the same animation, frame by frame",
            ),
            (
                "From images",
                base.fmt(sum(len(g["pairs"]) for g in groups) - n_conf),
                "pairs labelled confidently, not downloaded yet",
            ),
            (
                "Full reports",
                base.fmt(n_rep),
                f"of {base.fmt(len(sel))} for the confirmed pairs (n − 1 a family)",
            ),
        )
    )
    links = []
    for n, p in enumerate(parts, 1):
        if p != part:
            u = urls.get(p, "")
            label = f"{page['short']}, part {n}"
            links.append(
                f"<a href='{site.esc(u)}'>{site.esc(label)}</a>"
                if u
                else f"{site.esc(label)}: <span class='muted'>page not published yet</span>"
            )
    for k, pg in PAGES.items():
        if k == kind:
            continue
        u = urls.get(k, "")
        links.append(
            f"<a href='{site.esc(u)}'>{site.esc(pg['short'])}</a>"
            if u
            else f"{site.esc(pg['short'])}: <span class='muted'>page not published yet</span>"
        )
    back = " · ".join(links)
    body = "".join(sections) or "<p class='muted'>No groups yet.</p>"
    updated = other.now().replace("T", " ").rstrip("Z") + " UTC"
    title = page["title"] + (f", part {parts.index(part) + 1}" if len(parts) > 1 else "")
    html = site.label_page("re-skin", body, facts, {}, updated, title=title, lead=page["lead"], back=back)
    html = html.replace("Experiment 001 · Variant pairs", "Experiment 001 · Step 3: other channels", 1)
    (dest / "index.html").write_text(html)
    strips.save()
    site.manifest(dest)
    want = sorted({v for g in groups if g["confirmed"] for v in g["videos"]})
    upload = [str(p) for v in want if v not in assets and (p := viewer_copy(v))]
    (OUT / f"{part}.upload.json").write_text(json.dumps(upload, indent=1))
    print(
        f"{part}: {len(groups)} groups, {n_rep} reports, {len(upload)} videos to upload; "
        f"{len(site.files(dest))} files, {site.size(dest) / 1e6:.1f} MB"
    )
    return dest


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--kind", choices=list(PAGES), action="append")
    args = ap.parse_args()
    links_p = OUT / "links.json"
    urls = json.loads(links_p.read_text()) if links_p.exists() else {}
    for kind in args.kind or list(PAGES):
        build(kind, urls)


if __name__ == "__main__":
    main()
