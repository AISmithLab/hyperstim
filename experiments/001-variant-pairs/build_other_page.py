"""Step 3's page (PLAN.md, Step 3): re-skin families found in other studios' channels.

    uv run python 001-variant-pairs/build_other_page.py   # -> cache/other/site/index.html

Reads cache/other.db (fresh each time, while the run goes on). Views and likes are left out: the
families are the hold-out set of the views test (PLAN.md, Views and stimulation).
"""

from __future__ import annotations

import math
import sqlite3
import string
import sys
from collections import Counter, defaultdict
from html import escape
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(HERE))

import other  # noqa: E402

TEMPLATE = HERE / "other_report.html"
PART2_WITHIN = 164 / 184  # re-skin pairs inside one channel, part 2


def fmt(n) -> str:
    return f"{int(n or 0):,}"


def image_uri(v: str, kind: str) -> str:
    import learn

    try:
        return learn.thumb_uri(v, kind, 200)
    except Exception:  # an image that never came
        return ""


def mmss(s) -> str:
    s = int(s or 0)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def version_card(v: dict) -> str:
    imgs = "".join(
        f'<img alt="{alt}" src="{image_uri(v["id"], k)}">' if image_uri(v["id"], k) else ""
        for k, alt in (("thumb", "Thumbnail"), ("hq2", "Frame at the middle"))
    )
    return (
        f'<div class="ver"><div class="imgs">{imgs}</div>'
        f'<span class="t"><a href="https://www.youtube.com/watch?v={escape(v["id"])}">{escape(v["title"])}</a></span>'
        f'<span class="d">{escape((v["published"] or "")[:10])} · {mmss(v["duration"])}</span></div>'
    )


# Each kind of reuse has its own page (human decision, 2026-11-18): re-skins, and the same animation
# with only captions or a new intro added.
PAGES = {
    "re-skin": {
        "dir": "site",
        "title": "Re-skins Elsewhere",
        "h1": "Do other studios re-skin?",
        "noun": "re-skin",
        "nouns": "re-skins",
        "what": "with a new look",
    },
    "overlay": {
        "dir": "site-overlay",
        "title": "Captions and Intros",
        "h1": "Same animation, new captions or intro",
        "noun": "caption or intro version",
        "nouns": "caption and intro versions",
        "what": "with only on-screen text (lyrics, captions) or a new intro added",
    },
}


def build(kind: str = "re-skin") -> Path:
    page = PAGES[kind]
    con = sqlite3.connect(f"file:{other.DB}?mode=ro", uri=True, timeout=60)
    ch = {
        r[0]: {
            "title": r[1],
            "grp": r[2],
            "listed": r[3],
            "m_videos": r[4],
            "i_pairs": r[5],
            "agent": r[6],
            "batch": r[7],
            "images_done": r[8],
            "eligible": r[9],
        }
        for r in con.execute(
            "SELECT id, title, grp, listed, m_videos, i_pairs, agent, batch, images_done, eligible "
            "FROM channels"
        )
    }
    conf = other.reskin_rows(con, other.KINDS[kind])  # (a, b, channel, note, fs, fl, l, status, label)
    vids = {}
    for v in {x for r in conf for x in r[:2]}:
        t, pub, dur = con.execute(
            "SELECT title, published, duration FROM videos WHERE id = ?", (v,)
        ).fetchone()
        vids[v] = {"id": v, "title": t, "published": pub, "duration": dur}
    by_ch: dict[str, list] = defaultdict(list)
    for r in conf:
        by_ch[r[2]].append(r)
    chan_html = []
    n_fam = 0
    for cid in sorted(by_ch, key=lambda c: -len(other.families([(a, b) for a, b, *_ in by_ch[c]]))):
        rows = by_ch[cid]
        fams = other.families([(a, b) for a, b, *_ in rows])
        n_fam += len(fams)
        cards = []
        for g in fams:
            gs = set(g)
            prs = [r for r in rows if r[0] in gs]
            notes = "; ".join(dict.fromkeys(escape(r[3] or "") for r in prs if r[3]))
            checked = [r for r in prs if r[7] == "confirmed"]
            if checked:
                best = max(checked, key=lambda r: r[4])
                chk = (
                    f'<span class="chip same">Downloaded: the same animation over {100 * best[4]:.0f}% '
                    f"of the shorter and {100 * best[5]:.0f}% of the longer video, frame by frame</span>"
                )
            else:
                chk = '<span class="chip med">From the images; not downloaded yet</span>'
            if kind != "re-skin":
                kinds = ", ".join(sorted({r[8].replace("-", " ") for r in prs}))
                chk = f'<span class="chip same">{escape(kinds)}</span>' + chk

            ordered = sorted(g, key=lambda v: vids[v]["published"] or "")
            cards.append(
                f'<div class="fam"><div class="vers">{"".join(version_card(vids[v]) for v in ordered)}</div>'
                f'{chk}<span class="note">{notes}</span></div>'
            )
        c = ch[cid]
        chan_html.append(
            f'<div class="chan"><h3>{escape(c["title"])} <span>{len(fams)} families, '
            f"{fmt(c['listed'])} videos listed · owner group {escape(c['grp'] or '')}</span></h3>"
            f"{''.join(cards)}</div>"
        )
    labelled = Counter(r[0] for r in con.execute("SELECT channel FROM pairs WHERE state = 'labelled'"))
    reskins = Counter(r[2] for r in conf)
    searched = sorted(
        (c for c in ch.values() if c["images_done"]), key=lambda c: (c["batch"], -(c["i_pairs"] or 0))
    )
    ids_of = {id(c): k for k, c in ch.items()}
    searched_rows = "".join(
        f"<tr><td>{c['batch']}</td><td>{escape(c['title'])}</td><td>{fmt(c['listed'])}</td><td>{fmt(c['i_pairs'])}</td>"
        f"<td>{fmt(labelled[ids_of[id(c)]])}</td><td>{fmt(reskins[ids_of[id(c)]])}</td>"
        f"<td>{escape(c['agent'] or '')}</td></tr>"
        for c in searched
    )
    labs = Counter(
        r[0]
        for r in con.execute(
            "SELECT label FROM pairs WHERE state = 'labelled' AND confidence >= ?", (other.CONFIDENT,)
        )
    )
    label_rows = "".join(f"<tr><td>{escape(k)}</td><td>{fmt(v)}</td></tr>" for k, v in labs.most_common())
    batch_rows = "".join(
        f"<tr><td>{n}</td><td>{nch}</td><td>{fmt(nv)}</td><td>{cr}</td>"
        f"<td>{imd or '–'}</td><td>{ad or '–'}</td></tr>"
        for n, nch, nv, cr, imd, ad in con.execute(
            "SELECT n, channels, videos, created, images_done, agent_done FROM batches ORDER BY n"
        )
    )
    n_listed_ch = sum(1 for c in ch.values() if c["listed"])
    v_listed = con.execute("SELECT COUNT(*) FROM videos").fetchone()[0]
    v_el = sum(c["eligible"] or 0 for c in ch.values())
    m_pairs = con.execute("SELECT COUNT(*) FROM pairs").fetchone()[0]
    i_pairs = con.execute(
        "SELECT COUNT(*) FROM pairs WHERE state IN ('queued', 'sent', 'labelled')"
    ).fetchone()[0]
    n_lab = sum(labelled.values())
    stages = [
        ("Channels listed", n_listed_ch, f"of {len(ch)} non-dub dataset channels outside USP"),
        ("Videos listed", v_listed, "their whole upload history"),
        ("Videos compared", v_el, "with a title neighbour, made for kids, not live or compilations"),
        ("Metadata screen", m_pairs, "pairs kept"),
        ("Thumbnail screen", i_pairs, "pairs kept, of channels whose thumbnails are in"),
        ("Labelled by the agent", n_lab, "pairs, best first per channel"),
        (
            page["nouns"].capitalize(),
            len(conf),
            "pairs: confident from the images, or confirmed by the frames",
        ),
    ]
    lmax = math.log10(max(v for _, v, _ in stages) or 10)
    funnel = "".join(
        f'<div class="frow"><div class="flabel"><b>{escape(n)}</b><span>{escape(d)}</span></div>'
        f'<div class="ftrack"><div class="fbar" '
        f'style="width:{max(1.5, 100 * math.log10(max(v, 1)) / lmax):.1f}%">'
        f'</div></div><div class="fnum">{fmt(v)}</div></div>'
        for n, v, d in stages
    )
    n_searched = len(searched)
    n_re_ch = len(by_ch)
    dl = con.execute(
        "SELECT COUNT(*), SUM(frame_short >= 0.5 AND frame_long >= 0.5) FROM pairs WHERE frame_short >= 0"
    ).fetchone()
    facts = "".join(
        f'<div class="fact"><b>{b}</b><span>{escape(s)}</span></div>'
        for b, s in (
            (fmt(n_searched), "channels searched (thumbnails in, pairs ranked)"),
            (fmt(n_re_ch), f"channels with at least one {page['noun']}"),
            (fmt(n_fam), "families (videos linked by these pairs)"),
            (
                f"{fmt(dl[1])} of {fmt(dl[0])}",
                "downloaded pairs with at least half of each video the same animation, frame by frame",
            ),
        )
    )
    if n_re_ch:
        lede = (
            f"So far in {n_re_ch} of {n_searched} channels searched: {n_fam} families of the same animation "
            f"{page['what']}."
        )
    elif n_searched:
        lede = f"No {page['nouns']} yet in the {n_searched} channels searched so far."
    else:
        lede = "The search has started; no channel has been searched in full yet."
    fam_intro = (
        (
            "Each card is one family, earliest version first: thumbnail and the frame YouTube takes at the "
            "middle of the video, title, date and length. The note is the agent's."
        )
        if n_re_ch
        else "None yet."
    )
    html = string.Template(TEMPLATE.read_text()).substitute(
        lede=escape(lede),
        pct_within=f"{100 * PART2_WITHIN:.0f}%",
        at=other.now(),
        funnel=funnel,
        facts=facts,
        fam_intro=escape(fam_intro),
        channels="".join(chan_html),
        searched_rows=searched_rows,
        label_rows=label_rows,
        batch_rows=batch_rows,
        first_look=other.FIRST_LOOK,
        stop_misses=other.STOP_MISSES,
        cap=other.PAIRS_PER_CHANNEL,
        batch_videos=fmt(other.BATCH_VIDEOS),
    )
    html = html.replace("<title>Re-skins Elsewhere</title>", f"<title>{page['title']}</title>", 1)
    html = html.replace("<h1>Do other studios re-skin?</h1>", f"<h1>{escape(page['h1'])}</h1>", 1)
    html = html.replace("<h2>Re-skin families by channel</h2>", "<h2>Families by channel</h2>", 1)
    html = html.replace("<th>Re-skins</th>", f"<th>{escape(page['nouns'].capitalize())}</th>", 1)
    if kind != "re-skin":
        html = html.replace("A pair counts as a re-skin when", "A pair counts here when", 1)
    site = other.CACHE / page["dir"]
    site.mkdir(parents=True, exist_ok=True)
    out = site / "index.html"
    out.write_text(html)
    return out


if __name__ == "__main__":
    for k in PAGES:
        print(build(k))
