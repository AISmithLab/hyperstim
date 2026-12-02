"""Step 3 of "Search: other channels" (PLAN.md): re-skins inside other studios' channels.

    uv run python 001-variant-pairs/other.py fit            # deployable screens from part 2's labels
    uv run python 001-variant-pairs/other.py run            # the chain (detached, resumable)
    uv run python 001-variant-pairs/other.py next [--n 10]  # next agent sheet: jpg + json
    uv run python 001-variant-pairs/other.py check FILE     # validate a labels file
    uv run python 001-variant-pairs/other.py status         # print results/other/status.txt

Within a channel only. Channels are searched whole, in batches of about BATCH_VIDEOS videos, best
expected yield first; batches.tsv records each batch's channels, so a stopped run knows where to
start again (the run itself resumes from cache/other.db; every request is cached).

Chain per channel: list uploads (playlistItems) -> title block (shared title words) -> videos.list
for the videos with a title neighbour -> metadata screen (M) -> thumbnails -> thumbnail screen (I)
-> look-alike order (L) -> agent sheets (auto-frames fetched for the pairs going on a sheet) ->
downloads of confident re-skins -> overlap (part 2's filter 6b).

Env vars: those of tools/yt.py; for this run EXP_IMAGE_GAP=0.25-0.75, EXP_IMAGE_LEDGER, EXP_TORCH_THREADS.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import pickle
import queue
import sqlite3
import sys
import threading
import time
import traceback
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from scipy import sparse

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
REPO = ROOT.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(HERE))

import metadata as md  # noqa: E402
import yt  # noqa: E402

EXP = "001"
DB = ROOT / "cache" / "other.db"
CACHE = ROOT / "cache" / "other"
FEAT = CACHE / "feat"
SHEETS = CACHE / "sheets"
OUT = HERE / "results" / "other"
LABELS_DIR = OUT / "labels"
CHANNELS_TSV = HERE / "results" / "channels" / "channels.tsv"
DATASETS = [REPO / "backend" / "data" / "videos.tsv", REPO / "backend" / "data" / "collected" / "2026.tsv"]
USP_GROUP = "G001"
IN_DATASET = ("reference", "collected", "both")
RATE_LIMITS = Path.home() / ".claude" / "rate-limits.json"

TITLE_JACCARD = 0.25  # title block; part 2's re-skins all share >= 0.267 of their title words
STOP_SHARE = 0.25  # a word in this share of a channel's titles is the channel's boilerplate
MIN_VIDEOS = 20  # smaller channels are left out
BATCH_VIDEOS = 20_000  # videos per batch of channels
M_RECALL, I_RECALL = 0.98, 0.97
CONFIDENT = 0.7
FIRST_LOOK = 10  # pairs labelled per channel before deciding whether to go on
FIRST_PASS = 100  # pairs per channel in the first pass; beyond it only with confirmed reuse
DOWNLOAD_PRIORITY = (("re-skin",), ("captions", "new-intro"), ("re-edit",))  # borderline download order
NO_SECOND_PASS = {  # channels kept to the first pass, and their borderline pairs not downloaded
    "UCrqawNy0d2fnCHAUdNljYhQ": "Bright Kids: stock-photo slideshows reordered, not animation (2026-11-19)",
}
# a channel stops after this many labelled pairs in a row with no candidate (20 until 2026-11-20)
STOP_MISSES = 15
# confirmed reuse that opens the second pass (a confirmed re-edit alone does not)
SECOND_PASS = ("re-skin", "captions", "new-intro")
PAIRS_PER_CHANNEL = int(
    os.environ.get("EXP_PAIRS_CAP", "100")
)  # pairs per channel: 100 in the first pass, raised for a second pass (EXP_PAIRS_CAP=300)
FRAMES_AHEAD = 10  # pairs per active channel whose auto-frames are fetched ahead of the sheet
MEDLEY_RATIO = 2.0
META_W = ["title_sim", "title_words", "desc", "tags", "dur_logratio", "dur_fit", "dur_min", "days_log"]
THUMB = ["thumb_emb", "thumb_outline"]
LABELS = (
    "re-upload",
    "re-skin",
    "re-edit",
    "dub",
    "captions",
    "new-intro",
    "same-song",
    "same-template",
    "shared-segments",
    "unrelated",
)


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


EVENTS = OUT / "events.log"


def log_event(msg: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    line = f"{now()}  {msg}"
    print(line, flush=True)
    with EVENTS.open("a") as f:
        f.write(line + "\n")


# --- Pure helpers (tested) ----------------------------------------------------------------


def title_words(title: str) -> list[str]:
    import search

    return search.title_text(title).split()


def channel_stopwords(titles: list[str], share: float = STOP_SHARE) -> set[str]:
    """Words in at least `share` of a channel's titles: its own boilerplate (name, series, "nursery")."""
    if len(titles) < MIN_VIDEOS:
        return set()
    c = Counter(w for t in titles for w in set(title_words(t)))
    return {w for w, n in c.items() if n >= share * len(titles)}


def clean_title(title: str, stop: set[str]) -> str:
    return " ".join(w for w in title_words(title) if w not in stop)


def word_matrix(sets: list[set[str]]) -> sparse.csr_matrix:
    vocab: dict[str, int] = {}
    rows, cols = [], []
    for r, s in enumerate(sets):
        for x in s:
            rows.append(r)
            cols.append(vocab.setdefault(x, len(vocab)))
    return sparse.csr_matrix(
        (np.ones(len(rows), np.float32), (rows, cols)), shape=(len(sets), max(1, len(vocab)))
    )


def title_pairs(
    sets: list[set[str]], thr: float = TITLE_JACCARD, chunk: int = 2000
) -> tuple[np.ndarray, np.ndarray]:
    """Pairs (i < j) whose word sets have Jaccard >= thr, without listing every pair."""
    b = word_matrix(sets)
    size = np.asarray(b.sum(axis=1)).ravel()
    bt = b.T.tocsc()
    out_i, out_j = [], []
    for s in range(0, b.shape[0], chunk):
        inter = (b[s : s + chunk] @ bt).tocoo()
        r, c, v = inter.row + s, inter.col, inter.data
        keep = c > r
        r, c, v = r[keep], c[keep], v[keep]
        jac = v / (size[r] + size[c] - v)
        ok = jac >= thr - 1e-9
        out_i.append(r[ok])
        out_j.append(c[ok])
    if not out_i:
        return np.zeros(0, np.int64), np.zeros(0, np.int64)
    return np.concatenate(out_i).astype(np.int64), np.concatenate(out_j).astype(np.int64)


def rowwise_jaccard(b: sparse.csr_matrix, i: np.ndarray, j: np.ndarray) -> np.ndarray:
    size = np.asarray(b.sum(axis=1)).ravel()
    inter = np.asarray(b[i].multiply(b[j]).sum(axis=1)).ravel()
    union = size[i] + size[j] - inter
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(union > 0, inter / union, 0.0).astype(np.float32)


def meta_features(vids: list[dict], i: np.ndarray, j: np.ndarray, stop: set[str]) -> dict[str, np.ndarray]:
    """Step 2's metadata features (learn.py build_features) for the given pairs of one channel."""
    import search

    texts = [clean_title(v["title"], stop) for v in vids]
    tm = search.TitleIndex({k: t for k, t in enumerate(texts)}).m
    f = {"title_sim": np.asarray(tm[i].multiply(tm[j]).sum(axis=1)).ravel().astype(np.float32)}
    f["title_words"] = rowwise_jaccard(word_matrix([set(t.split()) for t in texts]), i, j)
    desc = [set(md.tokens(md.URL_RE.sub(" ", v.get("description") or ""))) for v in vids]
    f["desc"] = rowwise_jaccard(word_matrix(desc), i, j)
    tags = [{md.norm_tag(t) for t in json.loads(v.get("tags") or "[]")} for v in vids]
    f["tags"] = rowwise_jaccard(word_matrix(tags), i, j)
    d = np.array([max(1.0, v.get("duration") or 1.0) for v in vids])
    ld = np.log(d)
    f["dur_logratio"] = np.abs(ld[i] - ld[j]).astype(np.float32)
    f["dur_fit"] = np.maximum(0, np.abs(d[i] - d[j]) - 30).astype(np.float32)
    f["dur_min"] = np.minimum(ld[i], ld[j]).astype(np.float32)
    t = np.array([md.parse_time(v["published"]).timestamp() / 86400 for v in vids])
    f["days_log"] = np.log1p(np.abs(t[i] - t[j])).astype(np.float32)
    return f


def row_dots(m: np.ndarray, i: np.ndarray, j: np.ndarray, chunk: int = 20_000) -> np.ndarray:
    """Dot product of rows i and j of m for each pair, in chunks so a channel with a million pairs
    doesn't need (pairs x dim) memory (the main run was OOM-killed on such a channel, 2026-11-20)."""
    out = np.empty(len(i), np.float32)
    for s in range(0, len(i), chunk):
        out[s : s + chunk] = np.einsum("ij,ij->i", m[i[s : s + chunk]], m[j[s : s + chunk]])
    return out


def stop_rule(
    labels: list[tuple[str, float]],
    first: int = FIRST_LOOK,
    misses: int = STOP_MISSES,
    cap: int = PAIRS_PER_CHANNEL,
) -> str:
    """Whether a channel's agent review goes on, from its labels in review order: 'active' or why it
    stopped. Precision first: a channel whose first look finds no re-skin isn't searched further."""
    hits = [lab in REUSE and c >= BORDERLINE for lab, c in labels]  # borderline ones get measured
    if len(hits) >= first and not any(hits[:first]):
        return "stopped: no re-skin in the first look"
    run = 0
    for h in hits:
        run = 0 if h else run + 1
    if any(hits) and run >= misses:
        return f"stopped: {misses} in a row without a re-skin"
    if len(hits) >= cap:
        return f"stopped: cap of {cap} pairs"
    return "active"


def families(pairs: list[tuple[str, str]]) -> list[list[str]]:
    """Connected videos over the given pairs, largest first."""
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in pairs:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)
    groups: dict[str, list[str]] = defaultdict(list)
    for x in parent:
        groups[find(x)].append(x)
    return sorted((sorted(g) for g in groups.values()), key=lambda g: (-len(g), g[0]))


def text_table(header: list[str], rows: list[list[str]], right: set[int] = frozenset()) -> list[str]:
    """Rows as text with every column padded to its widest cell; columns in `right` right-aligned."""
    rows = [[str(x) for x in r] for r in [header, *rows]]
    w = [max(len(r[k]) for r in rows) for k in range(len(header))]
    out = [
        "  ".join(x.rjust(w[k]) if k in right else x.ljust(w[k]) for k, x in enumerate(r)).rstrip()
        for r in rows
    ]
    return [out[0], "  ".join("-" * x for x in w), *out[1:]]


BORDERLINE = 0.5  # labels from here to CONFIDENT are downloaded and decided by the frames
SHARE_MIN = 0.5  # of each video (human decision, 2026-11-18: about half the video, as step 6b)
# Kinds of reuse, each with its own page (human decision, 2026-11-18: captions and new intros are kept,
# as categories of their own, apart from re-skins).
KINDS = {"re-skin": ("re-skin",), "overlay": ("captions", "new-intro"), "re-edit": ("re-edit",)}
REUSE = ("re-skin", "captions", "new-intro", "re-edit")


def reskin_status(label: str, conf: float, frame_short: float | None, frame_long: float | None) -> str:
    """How a labelled pair of a reuse label (re-skin, captions, new-intro) stands: 'confirmed'
    (downloaded, at least half of each video the same animation frame by frame), 'images' (confident
    from the images, not downloaded yet), 'waiting' (borderline, to be measured), or '' (doesn't count)."""
    if label not in REUSE or conf < BORDERLINE:
        return ""
    if frame_short is not None and frame_short >= 0:
        return "confirmed" if frame_short >= SHARE_MIN and (frame_long or 0) >= SHARE_MIN else ""
    return "images" if conf >= CONFIDENT else "waiting"


IDENT_DIFF = (
    6.0  # mean abs pixel difference (0-255, 64 x 36 color) under which two frames are the same picture
)
IDENT_SAME = 0.95  # both videos' frames nearly all found unchanged in the other: the same video (re-upload)
LOOK_CHANGED = 0.5  # a re-skin needs at least half of its frames visibly changed (human decision, 2026-11-19)


def measured_label(label: str, ident_a: float | None, ident_b: float | None) -> str:
    """The agent's label checked against the pixels of the downloads: a pair whose frames are all found
    unchanged in each other is a re-upload, and a re-skin where most frames are unchanged (only some
    parts differ) is a re-edit (human decision, 2026-11-19). Captions and new intros stay as labelled."""
    if label not in ("re-skin", "re-edit") or ident_a is None or ident_b is None or ident_a < 0:
        return label
    if min(ident_a, ident_b) >= IDENT_SAME:
        return "re-upload"
    if label == "re-skin" and max(ident_a, ident_b) > 1 - LOOK_CHANGED:
        return "re-edit"
    return label


def reskin_rows(con, labels: tuple[str, ...] = KINDS["re-skin"]) -> list[tuple]:
    """Pairs whose (measured) label is one of these and that count (confirmed, or confident from the
    images), best first: (a, b, channel, note, frame_short, frame_long, l, status, label)."""
    rows = con.execute(
        "SELECT a, b, channel, note, frame_short, frame_long, l, label, confidence, ident_a, ident_b "
        f"FROM pairs WHERE label IN ({','.join('?' * len(REUSE))}) AND state = 'labelled'",
        REUSE,
    ).fetchall()
    out = []
    for a, b, ch, note, fs, fl, l_, lab, conf, ia, ib in rows:
        lab = measured_label(lab, ia, ib)
        if lab not in labels:
            continue
        st = reskin_status(lab, conf or 0, fs, fl)
        if st in ("confirmed", "images"):
            out.append((a, b, ch, note, fs, fl, l_, st, lab))
    return sorted(out, key=lambda r: -(r[6] or 0))


def identical_shares(pa: Path, pb: Path) -> tuple[float, float]:
    """Share of A's frames (1 a second) with a near-identical frame anywhere in B, and the reverse:
    a re-edit reuses the pixels, a re-skin changes them."""
    import media

    fa = media.frames(pa, (64, 36), fps=1).astype(np.int16).reshape(-1, 64 * 36 * 3)
    fb = media.frames(pb, (64, 36), fps=1).astype(np.int16).reshape(-1, 64 * 36 * 3)
    if not len(fa) or not len(fb):
        return 0.0, 0.0

    def share(x: np.ndarray, y: np.ndarray) -> float:
        best = np.array([np.abs(y - f).mean(axis=1).min() for f in x])
        return float((best < IDENT_DIFF).mean())

    return share(fa, fb), share(fb, fa)


def five_hour_used() -> tuple[float | None, float | None]:
    """The 5-hour limit's used percentage and reset time, as the status line last saw them."""
    try:
        d = json.loads(RATE_LIMITS.read_text())
        five = d.get("five_hour") or {}
        return five.get("used_percentage"), five.get("resets_at")
    except (OSError, ValueError):
        return None, None


# --- Storage -------------------------------------------------------------------------------


SCHEMA = """
CREATE TABLE IF NOT EXISTS channels (id TEXT PRIMARY KEY, title TEXT, grp TEXT, origin TEXT,
  videos_stated INTEGER, free_rank REAL, state TEXT DEFAULT 'new', listed INTEGER, with_neighbour INTEGER,
  eligible INTEGER, m_pairs INTEGER, m_videos INTEGER, rank_score REAL, batch INTEGER,
  images_done INTEGER DEFAULT 0,
  i_pairs INTEGER, agent TEXT, note TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS videos (id TEXT PRIMARY KEY, channel TEXT, title TEXT, published TEXT,
  description TEXT, duration REAL, views INTEGER, likes INTEGER, tags TEXT, kids INTEGER, live TEXT,
  compilation INTEGER, meta INTEGER DEFAULT 0, neighbour INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS videos_channel ON videos (channel);
CREATE TABLE IF NOT EXISTS pairs (a TEXT, b TEXT, channel TEXT, m REAL, i REAL, l REAL, state TEXT,
  sheet TEXT, label TEXT, confidence REAL, note TEXT, labelled_at TEXT, dl_state TEXT, source TEXT,
  share REAL, lag REAL, PRIMARY KEY (a, b));
CREATE INDEX IF NOT EXISTS pairs_channel ON pairs (channel, state);
CREATE TABLE IF NOT EXISTS batches (n INTEGER PRIMARY KEY, created TEXT, channels INTEGER, videos INTEGER,
  images_done TEXT, agent_done TEXT);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
"""


def connect() -> sqlite3.Connection:
    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB, timeout=120, check_same_thread=False)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    cols = {r[1] for r in con.execute("PRAGMA table_info(pairs)")}
    for c in ("frame_short", "frame_long", "ident_a", "ident_b"):  # measured after the download
        if c not in cols:
            con.execute(f"ALTER TABLE pairs ADD COLUMN {c} REAL")
    return con


def kv_get(con, key, default=None):
    r = con.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
    return json.loads(r[0]) if r else default


def kv_set(con, key, value):
    con.execute("INSERT OR REPLACE INTO kv VALUES (?, ?)", (key, json.dumps(value)))


# --- Models (fit on part 2's labels) -------------------------------------------------------


MODELS = CACHE / "models.pkl"


def fit_models() -> None:
    """M and I screens (logistic regression, 5 fold models averaged) and the look-alike model
    (boosted trees) on part 2's within-channel pairs, with step 2's cut-offs."""
    import learn as L
    from sklearn.ensemble import HistGradientBoostingClassifier

    rng = np.random.default_rng(L.SEED)
    ids, f = L.load_features()
    n = len(ids)
    index = {v: k for k, v in enumerate(ids)}
    iu, _ = np.triu_indices(n, 1)
    con = sqlite3.connect(L.DB, timeout=60)
    lab = L.class_labels(con, index, n, with_audit=False)
    cls = np.zeros(len(iu), np.int8)
    for p, c in lab["cls"].items():
        cls[p] = c
    del iu
    same = f["type_axb"] == 0
    medley = f["dur_logratio"] > math.log(MEDLEY_RATIO)
    edges = [
        (index[x["a"]], index[x["b"]]) for x in lab["info"].values() if x["label"] in ("re-skin", "re-upload")
    ]
    groups_pair = L.groups_of(n, edges)[np.triu_indices(n, 1)[0]]
    pos = np.nonzero((cls == L.POS) & same & ~medley)[0]
    tm = L.fit_tier(f, META_W, cls, groups_pair, same, rng)
    sm = tm["models"]["logreg"]["score"]
    cut_m = L.cut_for_recall(sm[pos], M_RECALL)
    ti = L.fit_tier(f, META_W + THUMB, cls, groups_pair, same, rng)
    si = ti["models"]["logreg"]["score"]
    keep_m = same & (sm >= cut_m)
    after = pos[keep_m[pos]]
    cut_i = L.cut_for_recall(si[after], min(1.0, math.ceil(I_RECALL * len(pos) - 1e-9) / len(after)))
    keep_i = keep_m & (si >= cut_i)
    rows = np.nonzero(keep_i & np.isin(cls, (L.POS, L.HARD_NEG, L.REUPLOAD, L.UNLABELLED)))[0]
    y = (cls[rows] == L.POS).astype(int)
    look = HistGradientBoostingClassifier(
        max_iter=200,
        learning_rate=0.1,
        max_leaf_nodes=15,
        min_samples_leaf=20,
        l2_regularization=1.0,
        random_state=L.SEED,
    )
    look.fit(L.matrix(f, META_W + THUMB, rows), y)
    sl = look.decision_function(L.matrix(f, META_W + THUMB, rows))
    top = rows[np.argsort(-sl)[:50]]
    summary = {
        "at": now(),
        "pairs_within_channel": int(same.sum()),
        "positives_same_length": len(pos),
        "cut_m": cut_m,
        "cut_i": cut_i,
        "m_kept": int(keep_m.sum()),
        "m_pos_kept": int(keep_m[pos].sum()),
        "i_kept": int(keep_i.sum()),
        "i_pos_kept": int(keep_i[pos].sum()),
        "look_train": len(rows),
        "look_top50_reskins": int((cls[top] == L.POS).sum()),
        "features_m": META_W,
        "features_i": META_W + THUMB,
    }
    CACHE.mkdir(parents=True, exist_ok=True)
    with MODELS.open("wb") as fh:
        pickle.dump(
            {
                "m": tm["models"]["logreg"]["models"],
                "i": ti["models"]["logreg"]["models"],
                "l": look,
                **summary,
            },
            fh,
        )
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "models.json").write_text(json.dumps(summary, indent=1, default=float))
    print(json.dumps(summary, indent=1, default=float))


def load_models() -> dict:
    with MODELS.open("rb") as fh:
        return pickle.load(fh)


def score(models: list, x: np.ndarray) -> np.ndarray:
    return np.mean([m.decision_function(x) for m in models], axis=0)


# --- Channels and the free first ranking ----------------------------------------------------


def seed_channels(con: sqlite3.Connection) -> None:
    if con.execute("SELECT COUNT(*) FROM channels").fetchone()[0]:
        return
    with CHANNELS_TSV.open() as fh:
        rows = [
            r
            for r in csv.DictReader(fh, delimiter="\t")
            if r["origin"] in IN_DATASET
            and r["dub"] == "0"
            and r["group"] not in (USP_GROUP, "featured only")
        ]
    titles: dict[str, list[str]] = defaultdict(list)
    for p in DATASETS:
        if p.exists():
            with p.open() as fh:
                for r in csv.DictReader(fh, delimiter="\t"):
                    titles[r["channel_id"]].append(r["title"])
    out = []
    for r in rows:
        ts = titles.get(r["channel_id"], [])
        stop = channel_stopwords(ts) if len(ts) >= MIN_VIDEOS else set()
        sets = [set(clean_title(t, stop).split()) for t in ts]
        i, j = title_pairs(sets) if len(sets) > 1 else (np.zeros(0, int), np.zeros(0, int))
        share = len(set(i) | set(j)) / len(sets) if sets else 0.0
        out.append((r["channel_id"], r["title"], r["group"], r["origin"], int(r["videos"] or 0), share))
    con.executemany(
        "INSERT INTO channels (id, title, grp, origin, videos_stated, free_rank) VALUES (?,?,?,?,?,?)", out
    )
    con.commit()
    log_event(f"channels: {len(out)} (non-dub dataset channels outside USP)")


# --- Inventory thread: list, title block, metadata, M screen --------------------------------


def next_pacific_day() -> float:
    from zoneinfo import ZoneInfo

    pac = ZoneInfo("America/Los_Angeles")
    t = datetime.now(UTC).astimezone(pac)
    nxt = datetime(t.year, t.month, t.day, tzinfo=pac).timestamp() + 86400 + 120
    return nxt


class Inventory(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.con = connect()
        self.models = load_models()
        self.waiting_until = 0.0
        self.error = ""

    def api(self, endpoint: str, params: dict, target: str) -> dict:
        while True:
            try:
                return yt.api(endpoint, params, EXP, "other: inventory", target=target)
            except yt.BudgetError as e:
                if "API budget" not in str(e):
                    raise
                self.waiting_until = next_pacific_day()
                log_event(f"inventory waits for the next Pacific day: {e}")
                time.sleep(max(60.0, self.waiting_until - time.time()))
                self.waiting_until = 0.0

    def list_channel(self, cid: str) -> int:
        token, rows = "", []
        while True:
            params = {"playlistId": "UU" + cid[2:], "part": "snippet", "maxResults": "50"}
            if token:
                params["pageToken"] = token
            d = self.api("playlistItems", params, f"UU{cid[2:]}:{token or 'first'}")
            for it in d.get("items", []):
                sn = it["snippet"]
                vid = sn.get("resourceId", {}).get("videoId")
                if vid:
                    rows.append(
                        (vid, cid, sn.get("title", ""), sn.get("publishedAt", ""), sn.get("description", ""))
                    )
            token = d.get("nextPageToken", "")
            if not token:
                break
        self.con.executemany(
            "INSERT OR IGNORE INTO videos (id, channel, title, published, description) VALUES (?,?,?,?,?)",
            rows,
        )
        return len(rows)

    def meta(self, ids: list[str]) -> None:
        import search

        for s in range(0, len(ids), 50):
            chunk = ids[s : s + 50]
            d = self.api(
                "videos",
                {"id": ",".join(chunk), "part": "snippet,contentDetails,statistics,status"},
                f"{len(chunk)} videos from {chunk[0]}",
            )
            got = set()
            for it in d.get("items", []):
                sn, st, stt = it["snippet"], it.get("statistics", {}), it.get("status", {})
                dur = md.iso_duration(it["contentDetails"].get("duration", "PT0S"))
                self.con.execute(
                    "UPDATE videos SET title = ?, published = ?, description = ?, duration = ?, views = ?, "
                    "likes = ?, "
                    "tags = ?, kids = ?, live = ?, compilation = ?, meta = 1 WHERE id = ?",
                    (
                        sn["title"],
                        sn["publishedAt"],
                        sn.get("description", ""),
                        dur,
                        int(st.get("viewCount", 0)),
                        int(st.get("likeCount", 0)),
                        json.dumps(sn.get("tags", [])),
                        int(bool(stt.get("madeForKids"))),
                        sn.get("liveBroadcastContent", "none"),
                        int(search.is_compilation(sn["title"], dur)),
                        it["id"],
                    ),
                )
                got.add(it["id"])
            for v in set(chunk) - got:  # private or deleted since listed
                self.con.execute("UPDATE videos SET meta = -1 WHERE id = ?", (v,))
            self.con.commit()  # never hold the write lock across API calls

    def screen(self, cid: str) -> None:
        """Title block on the listed titles, metadata for the videos with a neighbour, M screen."""
        vids = [
            dict(zip(("id", "title"), r, strict=True))
            for r in self.con.execute("SELECT id, title FROM videos WHERE channel = ? ORDER BY id", (cid,))
        ]
        stop = channel_stopwords([v["title"] for v in vids])
        sets = [set(clean_title(v["title"], stop).split()) for v in vids]
        i, j = title_pairs(sets)
        nb = sorted({vids[k]["id"] for k in np.concatenate([i, j]).tolist()})
        self.con.executemany("UPDATE videos SET neighbour = 1 WHERE id = ?", [(v,) for v in nb])
        self.con.commit()
        todo = [
            v
            for (v,) in self.con.execute(
                "SELECT id FROM videos WHERE channel = ? AND neighbour = 1 AND meta = 0", (cid,)
            )
        ]
        self.meta(todo)
        self.con.commit()
        cols = ("id", "title", "published", "description", "duration", "tags", "kids", "live", "compilation")
        el = [
            dict(zip(cols, r, strict=True))
            for r in self.con.execute(
                f"SELECT {', '.join(cols)} FROM videos WHERE channel = ? AND neighbour = 1 AND meta = 1 "
                "AND kids = 1 "
                "AND live = 'none' AND compilation = 0 AND duration > 0 ORDER BY id",
                (cid,),
            )
        ]
        n_m = n_mv = 0
        if len(el) > 1:
            sets = [set(clean_title(v["title"], stop).split()) for v in el]
            i, j = title_pairs(sets)
            keep_i, keep_j, keep_s = [], [], []
            for s in range(0, len(i), 500_000):
                ii, jj = i[s : s + 500_000], j[s : s + 500_000]
                f = meta_features(el, ii, jj, stop)
                sm = score(self.models["m"], np.column_stack([f[c] for c in META_W]).astype(np.float32))
                ok = sm >= self.models["cut_m"]
                keep_i.append(ii[ok])
                keep_j.append(jj[ok])
                keep_s.append(sm[ok])
            if keep_i:
                ki, kj, ks = np.concatenate(keep_i), np.concatenate(keep_j), np.concatenate(keep_s)
                rows = []
                for a, b, s in zip(ki.tolist(), kj.tolist(), ks.tolist(), strict=True):
                    x, y = (el[a], el[b]) if el[a]["published"] <= el[b]["published"] else (el[b], el[a])
                    rows.append((x["id"], y["id"], cid, float(s), "m"))
                self.con.executemany(
                    "INSERT OR IGNORE INTO pairs (a, b, channel, m, state) VALUES (?,?,?,?,?)", rows
                )
                n_m = len(rows)
                n_mv = len(set(ki.tolist()) | set(kj.tolist()))
        listed = len(vids)
        rank = n_mv / max(1, listed)  # share of the channel's videos with a look-alike candidate
        kv_set(self.con, f"stop:{cid}", sorted(stop))
        self.con.execute(
            "UPDATE channels SET state = 'screened', listed = ?, with_neighbour = ?, eligible = ?, "
            "m_pairs = ?, m_videos = ?, rank_score = ?, updated = ? WHERE id = ?",
            (listed, len(nb), len(el), n_m, n_mv, rank, now(), cid),
        )
        self.con.commit()
        log_event(
            f"screened {cid}: {listed} listed, {len(nb)} with a title neighbour, {len(el)} eligible, "
            f"{n_m} pairs pass M ({n_mv} videos)"
        )

    def run(self) -> None:
        try:
            while True:
                r = self.con.execute(
                    "SELECT id, state, videos_stated FROM channels WHERE state IN ('new', 'listed') "
                    "ORDER BY state = 'listed' DESC, free_rank DESC, videos_stated LIMIT 1"
                ).fetchone()
                if not r:
                    return
                cid, state, _ = r
                try:
                    if state == "new":
                        n = self.list_channel(cid)
                        self.con.execute(
                            "UPDATE channels SET state = 'listed', listed = ?, updated = ? WHERE id = ?",
                            (n, now(), cid),
                        )
                        self.con.commit()
                    if n_listed(self.con, cid) < MIN_VIDEOS:
                        self.con.execute(
                            "UPDATE channels SET state = 'small', updated = ? WHERE id = ?", (now(), cid)
                        )
                        self.con.commit()
                        continue
                    self.screen(cid)
                except Exception as e:  # e.g. a channel without an uploads playlist
                    if isinstance(e, yt.BudgetError):
                        raise
                    log_event(f"inventory {cid} failed: {e!r}")
                    self.con.execute(
                        "UPDATE channels SET state = 'error', note = ? WHERE id = ?", (repr(e)[:300], cid)
                    )
                    self.con.commit()
        except Exception:
            self.error = traceback.format_exc()
            log_event("inventory crashed: " + self.error)


def n_listed(con, cid: str) -> int:
    return con.execute("SELECT COUNT(*) FROM videos WHERE channel = ?", (cid,)).fetchone()[0]


# --- Images --------------------------------------------------------------------------------


IMG_URL = {"thumb": "hqdefault", "hq1": "hq1", "hq2": "hq2", "hq3": "hq3"}


class Fetcher(threading.Thread):
    """One image at a time (yt.image paces them): auto-frames for sheets (0) before thumbnails (1)."""

    def __init__(self):
        super().__init__(daemon=True)
        import heapq

        self.heapq = heapq
        self.heap: list = []
        self.cv = threading.Condition()
        self.queued: set = set()
        self.done: queue.Queue = queue.Queue()
        self.seq = 0
        self.requests = 0
        self.errors = 0

    def put(self, prio: tuple, video: str, kind: str) -> None:
        with self.cv:
            if (video, kind) in self.queued:
                return
            self.queued.add((video, kind))
            self.seq += 1
            self.heapq.heappush(self.heap, (prio, self.seq, video, kind))
            self.cv.notify()

    def pending(self) -> Counter:
        with self.cv:
            return Counter("frames" if p[0] == 0 else "thumbnails" for p, *_ in self.heap)

    def run(self) -> None:
        streak = 0
        while True:
            with self.cv:
                while not self.heap:
                    self.cv.wait()
                _, _, video, kind = self.heapq.heappop(self.heap)
            url = f"https://i.ytimg.com/vi/{video}/{IMG_URL[kind]}.jpg"
            for attempt in range(4):
                try:
                    before = yt._next_at["image"]
                    path = yt.image(
                        url, EXP, "thumbnail" if kind == "thumb" else "auto-frame", video, f"other: {kind}"
                    )
                    if yt._next_at["image"] != before:
                        self.requests += 1
                    self.done.put((video, kind, str(path) if path else None))
                    streak = 0
                    break
                except Exception as e:  # network trouble: back off, then go on
                    self.errors += 1
                    streak += 1
                    log_event(f"image error {video} {kind} (try {attempt + 1}): {e!r}")
                    time.sleep(30 * (attempt + 1) * (3 if streak >= 5 else 1))
            else:
                self.done.put((video, kind, "error"))
            with self.cv:
                self.queued.discard((video, kind))


def feat_path(v: str) -> Path:
    return FEAT / v[:2] / f"{v}.npz"


def load_feat(v: str) -> dict:
    p = feat_path(v)
    return dict(np.load(p)) if p.exists() else {}


def has_thumb(v: str) -> bool:
    f = load_feat(v)
    return "thumb_emb" in f or "thumb_missing" in f


# --- Downloads and overlap -------------------------------------------------------------------


def download_todo(rows: list[tuple]) -> list[str]:
    """The laptop's download order from queued pairs (a, b, channel, l, confidence, label): confident
    pairs first, then borderline ones by DOWNLOAD_PRIORITY, skipping NO_SECOND_PASS channels."""
    order = download_order([r[:4] for r in rows if r[4] >= CONFIDENT])
    for labels in DOWNLOAD_PRIORITY:
        unsure = [r[:4] for r in rows if r[4] < CONFIDENT and r[5] in labels and r[2] not in NO_SECOND_PASS]
        order += [v for v in download_order(unsure) if v not in order]
    return order


def finish_first(order: list[str], rows: list[tuple], have) -> list[str]:
    """Videos that complete a pair (its other video is already here) go first, in their order, so
    pairs get measured sooner; the rest keep their order (human decision, 2026-11-24)."""
    other_of: dict[str, set[str]] = defaultdict(set)
    for r in rows:
        other_of[r[0]].add(r[1])
        other_of[r[1]].add(r[0])
    done = [v for v in order if any(have(o) for o in other_of[v])]
    return done + [v for v in order if v not in set(done)]


def download_order(rows: list[tuple[str, str, str, float | None]]) -> list[str]:
    """Videos to download, from confident re-skin pairs (a, b, channel, look-alike score): every
    channel's best pair first, then each channel's second best, and so on; each video once."""
    by: dict[str, list] = defaultdict(list)
    for r in sorted(rows, key=lambda r: -(r[3] or 0)):
        by[r[2]].append(r)
    out: list[str] = []
    k = 0
    while any(len(v) > k for v in by.values()):
        for c in sorted(by, key=lambda c: -(by[c][0][3] or 0)):
            if len(by[c]) > k:
                for v in by[c][k][:2]:
                    if v not in out:
                        out.append(v)
        k += 1
    return out


def measure_pair(pa: Path, pb: Path) -> tuple[dict, float, float]:
    """Step 6b's alignment, plus the frame-by-frame share of each video (DINOv2 at 2 fps), always: a
    partial re-skin keeps the song, so the audio alone would pass it whatever the picture."""
    import overlap

    import media
    import visual as vis

    emb: dict[Path, np.ndarray] = {}

    def embed(p: Path) -> np.ndarray:
        if p not in emb:
            emb[p] = overlap.embed_frames(p)
        return emb[p]

    r = overlap.align_pair(pa, pb, media.audio(pa), media.audio(pb), embed=embed)
    ea, eb = embed(pa), embed(pb)
    da, db = len(ea) / overlap.RATE, len(eb) / overlap.RATE
    seg = vis.frame_alignment(ea, eb, overlap.RATE, da, db)
    shared = vis.frame_overlap(ea, eb, overlap.RATE, seg) if seg is not None else 0.0
    return r, min(1.0, shared / max(1e-9, min(da, db))), min(1.0, shared / max(1e-9, max(da, db)))


class Overlapper(threading.Thread):
    """Part 2's filter 6b on downloaded re-skin pairs."""

    def __init__(self):
        super().__init__(daemon=True)
        self.con = connect()

    def run(self) -> None:
        while True:
            rows = self.con.execute(
                "SELECT a, b FROM pairs WHERE dl_state = 'queued' AND share IS NULL"
            ).fetchall()
            did = 0
            for a, b in rows:
                pa, pb = yt.video_path(a), yt.video_path(b)
                if not (pa.exists() and pb.exists()):
                    continue
                try:
                    r, fs, fl = measure_pair(pa, pb)
                    ia, ib = identical_shares(pa, pb)
                    lag = r["segs"][0].lag if r["segs"] else None
                    self.con.execute(
                        "UPDATE pairs SET source = ?, share = ?, lag = ?, frame_short = ?, frame_long = ?, "
                        "ident_a = ?, ident_b = ? WHERE a = ? AND b = ?",
                        (r["source"], r["share"], lag, fs, fl, ia, ib, a, b),
                    )
                    log_event(f"overlap {a} {b}: {r['source']} {r['share']:.2f}, frames {fs:.2f}/{fl:.2f}")
                except Exception as e:
                    self.con.execute(
                        "UPDATE pairs SET source = 'error', share = -1, frame_short = -1 "
                        "WHERE a = ? AND b = ?",
                        (a, b),
                    )
                    log_event(f"overlap {a} {b} failed: {e!r}")
                self.con.commit()
                did += 1
            if not did:
                time.sleep(60)


# --- The run --------------------------------------------------------------------------------


class Run:
    def __init__(self):
        self.con = connect()
        seed_channels(self.con)
        self.models = load_models()
        self.fetcher = Fetcher()
        self.inventory = Inventory()
        self.overlapper = Overlapper()
        self.pending_embed: list = []
        self.t0 = time.time()
        self.history: list[tuple[float, int]] = []
        self.queued_frames: set[tuple[str, str]] = set()
        self.thumbed: set[str] = set()  # videos whose thumbnail is in (embedded, or missing on YouTube)

    def has_thumb(self, v: str) -> bool:
        if v in self.thumbed:
            return True
        if has_thumb(v) or self.import_part2_thumbs(v):
            self.thumbed.add(v)
            return True
        return False

    # -- batches --

    def current_batch(self) -> int:
        return self.con.execute("SELECT COALESCE(MAX(n), 0) FROM batches").fetchone()[0]

    def maybe_new_batch(self) -> None:
        """A new batch when the last one's images are done (images set the pace; its agent work can
        still be going). Its channels: the best-ranked screened channels not in a batch yet."""
        b = self.current_batch()
        if b:
            left = self.con.execute(
                "SELECT COUNT(*) FROM channels WHERE batch = ? AND images_done = 0", (b,)
            ).fetchone()[0]
            if left:
                return
            if not self.con.execute("SELECT images_done FROM batches WHERE n = ?", (b,)).fetchone()[0]:
                self.con.execute("UPDATE batches SET images_done = ? WHERE n = ?", (now(), b))
        cand = self.con.execute(
            "SELECT id, m_videos, listed FROM channels WHERE state = 'screened' AND batch IS NULL "
            "ORDER BY rank_score DESC"
        ).fetchall()
        pending = self.con.execute(
            "SELECT COUNT(*) FROM channels WHERE state IN ('new', 'listed')"
        ).fetchone()[0]
        total = sum(r[1] or 0 for r in cand)
        if not cand or (total < BATCH_VIDEOS and pending and b == 0 and len(cand) < 10):
            return  # wait for more channels to be screened before the first batch
        take, n = [], 0
        for cid, mv, _listed in cand:
            if n >= BATCH_VIDEOS and take:
                break
            take.append(cid)
            n += mv or 0
        nb = b + 1
        self.con.executemany("UPDATE channels SET batch = ? WHERE id = ?", [(nb, c) for c in take])
        self.con.execute(
            "INSERT INTO batches (n, created, channels, videos) VALUES (?,?,?,?)", (nb, now(), len(take), n)
        )
        self.con.commit()
        self.write_batches()
        log_event(f"batch {nb}: {len(take)} channels, {n} videos needing thumbnails")
        self.queue_thumbs()

    def queue_thumbs(self) -> None:
        rows = self.con.execute(
            "SELECT c.batch, c.rank_score, c.id FROM channels c "
            "WHERE c.batch IS NOT NULL AND c.images_done = 0"
        ).fetchall()
        for batch, rank, cid in rows:
            vs = self.channel_m_videos(cid)
            for v in vs:
                if not self.has_thumb(v):
                    self.fetcher.put((1, batch, -rank, cid), v, "thumb")

    def channel_m_videos(self, cid: str) -> list[str]:
        return sorted(
            {v for r in self.con.execute("SELECT a, b FROM pairs WHERE channel = ?", (cid,)) for v in r}
        )

    def write_batches(self) -> None:
        OUT.mkdir(parents=True, exist_ok=True)
        rows = self.con.execute(
            "SELECT c.batch, c.id, c.title, c.grp, c.listed, c.m_videos, c.rank_score, c.state, "
            "c.images_done, c.agent FROM channels c WHERE c.batch IS NOT NULL "
            "ORDER BY c.batch, c.rank_score DESC"
        ).fetchall()
        with (OUT / "batches.tsv").open("w") as fh:
            fh.write(
                "batch\tchannel_id\ttitle\tgroup\tlisted\tvideos_needing_thumbnails\trank_score\tstate\t"
                "images_done\tagent\n"
            )
            for r in rows:
                fh.write("\t".join("" if x is None else str(x) for x in r) + "\n")

    # -- images --

    def on_image(self, v: str, kind: str, path: str | None) -> None:
        import search

        import visual as vis

        if kind != "thumb":
            return  # auto-frames are only for the sheets; nothing to compute
        f = load_feat(v)
        if path in (None, "error"):
            f["thumb_missing"] = np.array(1)
            self.save_feat(v, f)
            return
        img = search.crop_bars(vis.load_image(path))
        f["thumb_outline"] = search.outline_vector(img)
        self.pending_embed.append((v, img, f))

    def save_feat(self, v: str, f: dict) -> None:
        p = feat_path(v)
        p.parent.mkdir(parents=True, exist_ok=True)
        np.savez(p, **f)

    def flush_embed(self) -> None:
        import search

        import visual as vis

        if not self.pending_embed:
            return
        batch, self.pending_embed = self.pending_embed, []
        embs = vis.embed([im for _, im, _ in batch], size=search.EMBED_SIZE)
        for (v, _, f), e in zip(batch, embs, strict=True):
            f["thumb_emb"] = e.astype(np.float32)
            self.save_feat(v, f)

    def import_part2_thumbs(self, v: str) -> bool:
        """A thumbnail already embedded by part 2 (same size and model) is reused."""
        p = ROOT / "cache" / "search" / f"{v}.npz"
        if not p.exists():
            return False
        old = dict(np.load(p))
        if "thumb_emb" not in old:
            return False
        self.save_feat(v, {"thumb_emb": old["thumb_emb"], "thumb_outline": old["thumb_outline"]})
        return True

    # -- I and L, per channel --

    def finish_channel_images(self) -> None:
        rows = self.con.execute(
            "SELECT id FROM channels WHERE batch IS NOT NULL AND images_done = 0"
        ).fetchall()
        for (cid,) in rows:
            vs = self.channel_m_videos(cid)
            if all(self.has_thumb(v) for v in vs):
                self.rank_channel(cid)

    def rank_channel(self, cid: str) -> None:
        cols = ("id", "title", "published", "description", "duration", "tags")
        pr = self.con.execute("SELECT a, b FROM pairs WHERE channel = ?", (cid,)).fetchall()
        ids = sorted({v for r in pr for v in r})
        n_i = 0
        if pr:
            vids = [
                dict(
                    zip(
                        cols,
                        self.con.execute(
                            f"SELECT {', '.join(cols)} FROM videos WHERE id = ?", (v,)
                        ).fetchone(),
                        strict=True,
                    )
                )
                for v in ids
            ]
            idx = {v: k for k, v in enumerate(ids)}
            i = np.array([idx[a] for a, _ in pr])
            j = np.array([idx[b] for _, b in pr])
            stop = set(kv_get(self.con, f"stop:{cid}", []))
            f = meta_features(vids, i, j, stop)
            feats = [load_feat(v) for v in ids]
            for key, dim in (("thumb_emb", 384), ("thumb_outline", 2304)):
                m = np.zeros((len(ids), dim), np.float32)
                ok = np.zeros(len(ids), bool)
                for k, x in enumerate(feats):
                    if key in x:
                        m[k], ok[k] = x[key], True
                val = row_dots(m, i, j)
                val[~(ok[i] & ok[j])] = np.nan
                f[key] = val
            x = np.column_stack([f[c] for c in META_W + THUMB]).astype(np.float32)
            si = score(self.models["i"], x)
            passed = si >= self.models["cut_i"]
            sl = np.where(passed, self.models["l"].decision_function(x), -np.inf)
            upd = [
                (float(si[k]), float(sl[k]) if passed[k] else None, "queued" if passed[k] else "cut", a, b)
                for k, (a, b) in enumerate(pr)
            ]
            self.con.executemany(
                "UPDATE pairs SET i = ?, l = ?, state = ? WHERE a = ? AND b = ? AND state = 'm'", upd
            )
            n_i = int(passed.sum())
        self.con.execute(
            "UPDATE channels SET images_done = 1, i_pairs = ?, agent = ?, updated = ? WHERE id = ?",
            (n_i, "active" if n_i else "none", now(), cid),
        )
        self.con.commit()
        log_event(f"ranked {cid}: {n_i} pairs pass the thumbnail screen")

    # -- agent --

    def queue_frames(self) -> None:
        """Auto-frames (1/4, 1/2, 3/4) for the next pairs of each active channel, ahead of the sheets."""
        for (cid,) in self.con.execute("SELECT id FROM channels WHERE agent = 'active'").fetchall():
            for a, b in self.con.execute(
                "SELECT a, b FROM pairs WHERE channel = ? AND state = 'queued' ORDER BY l DESC LIMIT ?",
                (cid, FRAMES_AHEAD),
            ).fetchall():
                for v in (a, b):
                    for k in ("hq1", "hq2", "hq3"):
                        if (v, k) not in self.queued_frames:
                            self.queued_frames.add((v, k))
                            self.fetcher.put((0,), v, k)

    def read_labels(self) -> bool:
        new = False
        for p in sorted(LABELS_DIR.glob("*.json")):
            if kv_get(self.con, f"labels:{p.name}"):
                continue
            try:
                data = json.loads(p.read_text())
            except json.JSONDecodeError:
                continue
            for it in data:
                self.con.execute(
                    "UPDATE pairs SET label = ?, confidence = ?, note = ?, state = 'labelled', "
                    "labelled_at = ? WHERE a = ? AND b = ?",
                    (
                        it["label"],
                        float(it.get("confidence", 0)),
                        it.get("note", ""),
                        now(),
                        it["a"],
                        it["b"],
                    ),
                )
            kv_set(self.con, f"labels:{p.name}", True)
            log_event(f"labels read: {p.name} ({len(data)} pairs)")
            new = True
        if new:
            for (cid,) in self.con.execute(
                "SELECT DISTINCT channel FROM pairs WHERE state = 'labelled'"
            ).fetchall():
                labs = self.con.execute(
                    "SELECT label, confidence FROM pairs WHERE channel = ? AND state = 'labelled' "
                    "ORDER BY l DESC",
                    (cid,),
                ).fetchall()
                st = stop_rule(labs)
                left = self.con.execute(
                    "SELECT COUNT(*) FROM pairs WHERE channel = ? AND state IN ('queued', 'sent')", (cid,)
                ).fetchone()[0]
                if st == "active" and not left:
                    st = "done: all pairs labelled"
                self.con.execute("UPDATE channels SET agent = ? WHERE id = ?", (st, cid))
            self.con.commit()
        return new

    def select_downloads(self) -> None:
        """All confident re-skins, downloaded on the user's laptop (human decision, 2026-11-18: no
        server downloads): the todo list for remote_download.py, and an import of what came back."""
        import import_downloads

        try:
            import_downloads.run_once()
        except Exception as e:
            log_event(f"import failed: {e!r}")
        self.con.execute(
            "UPDATE pairs SET dl_state = 'queued' "
            "WHERE label IN ('re-skin', 'captions', 'new-intro', 're-edit') "
            "AND confidence >= ? "
            "AND dl_state IS NULL",
            (BORDERLINE,),
        )
        rows = self.con.execute(
            "SELECT a, b, channel, l, confidence, label FROM pairs WHERE dl_state = 'queued'"
        ).fetchall()
        self.con.commit()
        open_pairs = self.con.execute(
            "SELECT a, b FROM pairs WHERE dl_state = 'queued' AND share IS NULL"
        ).fetchall()
        order = finish_first(download_todo(rows), open_pairs, lambda v: yt.video_path(v).exists())
        import_downloads.write_todo([v for v in order if not yt.video_path(v).exists()])

    # -- progress --

    def todo_left(self) -> int:
        import import_downloads

        try:
            return len(import_downloads.TODO.read_text().split())
        except OSError:
            return 0

    def write_status(self) -> None:
        c = self.con
        ch = Counter(s for (s,) in c.execute("SELECT state FROM channels"))
        n_ch = sum(ch.values())
        listed_ch = n_ch - ch["new"]
        vids = c.execute(
            "SELECT COUNT(*), SUM(meta = 1), "
            "SUM(meta = 1 AND kids = 1 AND live = 'none' AND compilation = 0) "
            "FROM videos"
        ).fetchone()
        m_pairs = c.execute("SELECT COUNT(*) FROM pairs").fetchone()[0]
        st = Counter(s for (s,) in c.execute("SELECT state FROM pairs"))
        labs = Counter(
            lab
            for (lab,) in c.execute(
                "SELECT label FROM pairs WHERE state = 'labelled' AND confidence >= ?", (CONFIDENT,)
            )
        )
        agents = Counter(
            (a or "").split(":")[0] for (a,) in c.execute("SELECT agent FROM channels WHERE images_done = 1")
        )
        conf = [r[:3] for r in reskin_rows(c)]
        rstat = Counter(
            (measured_label(lab, ia, ib), reskin_status(measured_label(lab, ia, ib), cf or 0, fs, fl))
            for lab, cf, fs, fl, ia, ib in c.execute(
                "SELECT label, confidence, frame_short, frame_long, ident_a, ident_b FROM pairs "
                "WHERE label IN ('re-skin', 'captions', 'new-intro', 're-edit') AND state = 'labelled'"
            )
        )
        fams = families([(a, b) for a, b, _ in conf])
        dl = c.execute(
            "SELECT COUNT(*), SUM(frame_short IS NOT NULL AND frame_short >= 0), "
            "SUM(frame_short >= 0.5 AND frame_long >= 0.5) FROM pairs WHERE dl_state = 'queued'"
        ).fetchone()
        pend = self.fetcher.pending()
        self.history.append((time.time(), self.fetcher.requests))
        recent = [h for h in self.history if h[0] >= time.time() - 600]
        rate = (
            (recent[-1][1] - recent[0][1]) / (recent[-1][0] - recent[0][0])
            if len(recent) >= 2 and recent[-1][0] > recent[0][0]
            else 0.0
        )
        five, reset = five_hour_used()
        b = self.current_batch()
        batches = c.execute(
            "SELECT n, channels, videos, created, images_done FROM batches ORDER BY n"
        ).fetchall()
        in_b = c.execute(
            "SELECT batch, COUNT(*), SUM(images_done), SUM(agent LIKE 'stopped%' OR agent LIKE 'done%' "
            "OR agent = 'none') FROM channels WHERE batch IS NOT NULL GROUP BY batch"
        ).fetchall()
        in_b = {r[0]: r[1:] for r in in_b}

        def n(x) -> str:
            return f"{int(x or 0):,}"

        def pct(a, z) -> str:
            return f"{100 * (a or 0) / z:.1f}%" if z else ""

        def hm(ts) -> str:
            return f"{datetime.fromtimestamp(ts, UTC):%H:%M} UTC" if ts else ""

        def short(t) -> str:
            return t.replace("T", " ")[:16] if t else "-"

        reuse_rows = []
        for lab in REUSE:
            rr = reskin_rows(c, (lab,))
            reuse_rows.append(
                [
                    lab,
                    n(len(rr)),
                    n(len({r[2] for r in rr})),
                    n(len(families([r[:2] for r in rr]))),
                    n(rstat[(lab, "confirmed")]),
                    n(rstat[(lab, "images")]),
                    n(rstat[(lab, "waiting")]),
                ]
            )
        kept_i = st["queued"] + st["sent"] + st["labelled"]
        thumbs_all = c.execute("SELECT COALESCE(SUM(videos), 0) FROM batches").fetchone()[0]
        ranked, in_batches, agent_all, agent_done = c.execute(
            "SELECT SUM(images_done = 1), SUM(batch IS NOT NULL), SUM(images_done = 1 AND agent != 'none'), "
            "SUM(agent LIKE 'stopped%' OR agent LIKE 'done%') FROM channels"
        ).fetchone()
        stages = [
            [
                "0",
                "Channels listed",
                n(listed_ch),
                n(n_ch),
                pct(listed_ch, n_ch),
                n(ch["screened"]),
                pct(ch["screened"], listed_ch),
                f"screened; {ch['small']} too small, {ch['error']} errors; pass % = screened of listed",
            ],
            [
                "",
                "Videos with metadata",
                n(vids[1]),
                n(vids[0]),
                pct(vids[1], vids[0]),
                n(vids[2]),
                pct(vids[2], vids[1]),
                "eligible: title neighbour, made for kids, not live, not a compilation; "
                "pass % = eligible of those with metadata",
            ],
            [
                "2",
                "Metadata screen",
                n(ch["screened"]),
                n(listed_ch),
                pct(ch["screened"], listed_ch),
                n(m_pairs),
                "",
                "channels screened of listed; passed = pairs kept",
            ],
            [
                "3",
                "Thumbnails",
                n(thumbs_all - pend.get("thumbnails", 0)),
                n(thumbs_all),
                pct(thumbs_all - pend.get("thumbnails", 0), thumbs_all),
                "",
                "",
                f"needed by the batches so far; {rate:.2f}/s, {n(self.fetcher.requests)} requests and "
                f"{self.fetcher.errors} errors since the last restart",
            ],
            [
                "",
                "Thumbnail screen",
                n(ranked),
                n(in_batches),
                pct(ranked, in_batches),
                n(kept_i),
                pct(kept_i, kept_i + st["cut"]),
                f"channels ranked of those in a batch; passed = pairs kept, {n(st['cut'])} cut; "
                "pass % = kept of kept + cut",
            ],
            [
                "5",
                "Agent",
                n(agent_done),
                n(agent_all),
                pct(agent_done, agent_all),
                n(len(conf)),
                pct(len(conf), st["labelled"]),
                f"channels reviewed of those with pairs; {n(st['labelled'])} pairs labelled; "
                f"passed = re-skin pairs that count, pass % = of pairs labelled; {n(st['sent'])} on sheets, "
                f"{n(pend.get('frames', 0))} frames queued",
            ],
            [
                "6",
                "Downloads (laptop)",
                n(dl[1]),
                n(dl[0]),
                pct(dl[1], dl[0]),
                n(dl[2]),
                pct(dl[2], dl[1]),
                f"pairs measured of queued; passed = half of each video the same frame by frame, "
                f"pass % = of pairs measured; "
                f"{self.todo_left()} videos on the todo list",
            ],
        ]
        api_note = (
            f"waiting for the next Pacific day ({hm(self.inventory.waiting_until)})"
            if self.inventory.waiting_until
            else ""
        )
        paused = five is not None and five >= 90
        budget = [
            ["API units today (Pacific)", n(yt.units_used_today()), n(yt.API_UNITS_PER_DAY), api_note],
            [
                "5-hour limit",
                f"{five}%" if five is not None else "?",
                "90%",
                ("agent paused; " if paused else "") + (f"resets {hm(reset)}" if reset else ""),
            ],
        ]
        batch_rows = []
        for bn, nch, nv, cr, imd in batches:
            x = in_b.get(bn, (0, 0, 0))
            batch_rows.append([str(bn), n(nch), n(nv), short(cr), short(imd), n(x[1]), n(x[2])])
        lines = [
            f"updated {short(now())} UTC   running {(time.time() - self.t0) / 3600:.1f} h   "
            f"current batch {b}",
            "",
            *text_table(
                ["#", "Stage", "Done", "Of", "Done %", "Passed", "Pass %", "Note"],
                stages,
                right={2, 3, 4, 5, 6},
            ),
            "",
            *text_table(
                [
                    "Reuse found",
                    "Pairs",
                    "Channels",
                    "Families",
                    "Confirmed by frames",
                    "From images only",
                    "Waiting for download",
                ],
                reuse_rows,
                right={1, 2, 3, 4, 5, 6},
            ),
            "",
            *text_table(
                ["Label (confidence >= 0.7)", "Pairs"], [[k, n(v)] for k, v in labs.most_common()], right={1}
            ),
            "",
            *text_table(
                ["Channels by agent state", "Channels"],
                [[k or "not ranked", n(v)] for k, v in agents.most_common()],
                right={1},
            ),
            "",
            *text_table(["Budget", "Used", "Limit", "Note"], budget, right={1, 2}),
            "",
            *text_table(
                ["Batch", "Channels", "Videos", "Created (UTC)", "Images done (UTC)", "Imaged", "Agent done"],
                batch_rows,
                right={0, 1, 2, 5, 6},
            ),
            "",
            "Restart point: batches.tsv (each batch's channels) and cache/other.db; "
            "channels outside every batch are not searched yet.",
        ]
        if self.inventory.error:
            lines.append("Inventory crashed, see events.log.")
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "status.txt").write_text("\n".join(lines) + "\n")
        (OUT / "families.json").write_text(
            json.dumps(
                {
                    "at": now(),
                    "families": [{"videos": g} for g in fams],
                    "pairs": [{"a": a, "b": b, "channel": ch_} for a, b, ch_ in conf],
                },
                indent=1,
            )
        )

    def run(self) -> None:
        self.inventory.start()
        self.fetcher.start()
        self.overlapper.start()
        self.queue_thumbs()
        last = 0.0
        while True:
            got = 0
            try:
                while got < 64:
                    v, kind, path = self.fetcher.done.get(timeout=1 if got == 0 else 0.01)
                    self.on_image(v, kind, path)
                    got += 1
            except queue.Empty:
                pass
            if len(self.pending_embed) >= 32 or (self.pending_embed and got == 0):
                self.flush_embed()
            if time.time() - last >= 60:
                self.flush_embed()
                try:
                    self.maybe_new_batch()
                    self.finish_channel_images()
                    self.queue_frames()
                    self.read_labels()
                    self.select_downloads()
                    self.write_batches()
                    self.write_status()
                except sqlite3.OperationalError as e:  # locked by another thread: try again next minute
                    self.con.rollback()
                    log_event(f"minute step skipped: {e}")
                last = time.time()


# --- Agent sheets ---------------------------------------------------------------------------


def allowance(con, cid: str) -> int:
    """How many more pairs of a channel may go on sheets now (first look, then the rest)."""
    lab, sent = con.execute(
        "SELECT SUM(state = 'labelled'), SUM(state = 'sent') FROM pairs WHERE channel = ?", (cid,)
    ).fetchone()
    lab, sent = lab or 0, sent or 0
    if lab + sent < FIRST_LOOK:
        return FIRST_LOOK - lab - sent
    if lab < FIRST_LOOK:
        return 0  # wait for the first look's labels
    if sent:
        return 0  # wait for the labels of the sheet already out, so the stop rule acts between sheets
    cap = PAIRS_PER_CHANNEL
    if cap > FIRST_PASS and (cid in NO_SECOND_PASS or not confirmed_in(con, cid)):
        cap = FIRST_PASS  # a second pass only where the downloads confirmed reuse
    return max(0, cap - lab - sent)


def confirmed_in(con, cid: str) -> bool:
    """Whether a channel has a pair whose reuse (measured label) the downloads confirmed."""
    rows = con.execute(
        "SELECT label, confidence, frame_short, frame_long, ident_a, ident_b FROM pairs "
        f"WHERE channel = ? AND state = 'labelled' AND label IN ({','.join('?' * len(SECOND_PASS))}) "
        "AND frame_short IS NOT NULL",
        (cid, *SECOND_PASS),
    ).fetchall()
    for lab, conf, fs, fl, ia, ib in rows:
        lab = measured_label(lab, ia, ib)
        if reskin_status(lab, conf or 0, fs, fl) == "confirmed":
            return True
    return False


def next_sheet(nmax: int) -> None:
    import review

    con = connect()
    chans = con.execute(
        "SELECT id, title FROM channels WHERE agent = 'active' ORDER BY batch, rank_score DESC"
    ).fetchall()
    picks: list[tuple[str, str, str]] = []
    queues = {}
    for cid, _ in chans:
        k = allowance(con, cid)
        if k <= 0:
            continue
        rows = con.execute(
            "SELECT a, b FROM pairs WHERE channel = ? AND state = 'queued' ORDER BY l DESC LIMIT ?", (cid, k)
        ).fetchall()
        rows = [
            r for r in rows if all(review.image_path(v, x) for v in r for x in ("thumb", "hq1", "hq2", "hq3"))
        ]
        if rows:
            queues[cid] = rows[:nmax]  # never more than a sheet, so the stop rule acts between sheets
    while len(picks) < nmax and queues:  # whole first looks together: a channel's pairs stay on one sheet
        cid = next(iter(queues))
        rows = queues.pop(cid)
        if picks and len(picks) + len(rows) > nmax:
            break
        picks += [(cid, a, b) for a, b in rows]
    if not picks:
        print("nothing to review")
        return
    SHEETS.mkdir(parents=True, exist_ok=True)
    k = 1 + max([int(p.stem.split("-")[1]) for p in SHEETS.glob("batch-*.json")], default=0)
    name = f"batch-{k:03d}"
    titles = dict(chans)
    vids = {}
    for v in {x for _, a, b in picks for x in (a, b)}:
        t, pub, dur = con.execute(
            "SELECT title, published, duration FROM videos WHERE id = ?", (v,)
        ).fetchone()
        vids[v] = {"title": t, "published": pub, "duration_s": dur}
    data = {
        "batch": name,
        "labels": list(LABELS),
        "pairs": [
            {"n": n, "a": a, "b": b, "channel": titles[cid], "video_a": vids[a], "video_b": vids[b]}
            for n, (cid, a, b) in enumerate(picks, 1)
        ],
    }
    review.sheet([(a, b) for _, a, b in picks], SHEETS / f"{name}.jpg")
    (SHEETS / f"{name}.json").write_text(json.dumps(data, indent=1, ensure_ascii=False))
    con.executemany(
        "UPDATE pairs SET state = 'sent', sheet = ? WHERE a = ? AND b = ?",
        [(name, a, b) for _, a, b in picks],
    )
    con.commit()
    print(SHEETS / f"{name}.jpg")
    print(SHEETS / f"{name}.json")


def backfill_pixels() -> None:
    """identical_shares for every measured pair that lacks them."""
    con = connect()
    rows = con.execute("SELECT a, b FROM pairs WHERE frame_short >= 0 AND ident_a IS NULL").fetchall()
    for a, b in rows:
        pa, pb = yt.video_path(a), yt.video_path(b)
        ia, ib = identical_shares(pa, pb) if pa.exists() and pb.exists() else (-1.0, -1.0)
        con.execute("UPDATE pairs SET ident_a = ?, ident_b = ? WHERE a = ? AND b = ?", (ia, ib, a, b))
        con.commit()
    print(f"{len(rows)} pairs measured")


def relabel_sheets(labels: tuple[str, ...] = ("re-skin", "same-song"), below: float = CONFIDENT) -> None:
    """Borderline pairs labelled before the half-the-video rule (human decision, 2026-11-18): re-skin
    or same-song below the confidence cut go on new sheets, relabel-NNN, for the agent."""
    import review

    con = connect()
    rows = con.execute(
        "SELECT p.a, p.b, c.title FROM pairs p JOIN channels c ON c.id = p.channel "
        f"WHERE p.state = 'labelled' AND p.label IN ({','.join('?' * len(labels))}) AND p.confidence < ? "
        "ORDER BY p.channel, p.l DESC",
        (*labels, below),
    ).fetchall()
    SHEETS.mkdir(parents=True, exist_ok=True)
    k = 1 + max([int(p.stem.split("-")[1]) for p in SHEETS.glob("relabel-*.json")], default=0)
    for s in range(0, len(rows), 10):
        chunk, name = rows[s : s + 10], f"relabel-{k:03d}"
        vids = {}
        for v in {x for a, b, _ in chunk for x in (a, b)}:
            t, pub, dur = con.execute(
                "SELECT title, published, duration FROM videos WHERE id = ?", (v,)
            ).fetchone()
            vids[v] = {"title": t, "published": pub, "duration_s": dur}
        data = {
            "batch": name,
            "labels": list(LABELS),
            "pairs": [
                {"n": n, "a": a, "b": b, "channel": t, "video_a": vids[a], "video_b": vids[b]}
                for n, (a, b, t) in enumerate(chunk, 1)
            ],
        }
        review.sheet([(a, b) for a, b, _ in chunk], SHEETS / f"{name}.jpg")
        (SHEETS / f"{name}.json").write_text(json.dumps(data, indent=1, ensure_ascii=False))
        con.executemany(
            "UPDATE pairs SET state = 'sent', sheet = ? WHERE a = ? AND b = ?",
            [(name, a, b) for a, b, _ in chunk],
        )
        con.commit()
        print(name, len(chunk))
        k += 1


def check_labels(path: Path) -> None:
    data = json.loads(path.read_text())
    sheet = json.loads((SHEETS / path.name).read_text())
    want = {(p["a"], p["b"]) for p in sheet["pairs"]}
    got = {(it["a"], it["b"]) for it in data}
    bad = [it for it in data if it["label"] not in LABELS or not 0 <= float(it["confidence"]) <= 1]
    print(f"{len(data)} labels; missing {len(want - got)}, extra {len(got - want)}, invalid {len(bad)}")
    if want != got or bad:
        sys.exit(1)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("fit")
    sub.add_parser("run")
    nx = sub.add_parser("next")
    nx.add_argument("--n", type=int, default=10)
    ck = sub.add_parser("check")
    ck.add_argument("file", type=Path)
    sub.add_parser("status")
    sub.add_parser("pixels")
    rl = sub.add_parser("relabel")
    rl.add_argument("--labels", nargs="+", default=["re-skin", "same-song"])
    rl.add_argument(
        "--below", type=float, default=CONFIDENT, help="only pairs labelled below this confidence"
    )
    a = ap.parse_args()
    if a.cmd == "fit":
        fit_models()
    elif a.cmd == "run":
        try:
            Run().run()
        except Exception:
            log_event("crashed: " + traceback.format_exc())
            raise
    elif a.cmd == "next":
        next_sheet(a.n)
    elif a.cmd == "pixels":
        backfill_pixels()
    elif a.cmd == "relabel":
        relabel_sheets(tuple(a.labels), a.below)
    elif a.cmd == "check":
        check_labels(a.file)
    else:
        print((OUT / "status.txt").read_text())


if __name__ == "__main__":
    main()
