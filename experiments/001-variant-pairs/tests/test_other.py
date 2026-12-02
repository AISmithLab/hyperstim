import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import other  # noqa: E402


def test_channel_stopwords_are_words_in_a_quarter_of_titles():
    titles = [f"Pinkfong Song {w}" for w in ("apple", "bus", "duck", "cat")] * 5 + ["Pinkfong Dino"]
    stop = other.channel_stopwords(titles)
    assert "pinkfong" in stop
    assert "apple" not in stop  # 5 of 21 titles: under a quarter
    assert "dino" not in stop
    assert other.channel_stopwords(titles[:5]) == set()  # too few titles to tell


def test_clean_title_drops_boilerplate_and_channel_words():
    assert other.clean_title("Wheels on the Bus | Pinkfong Nursery Rhymes", {"pinkfong"}) == "wheels on bus"


def test_title_pairs_keeps_shared_words_only():
    sets = [{"wheels", "bus"}, {"wheels", "bus", "christmas"}, {"duck", "five"}, {"five", "ducks"}, set()]
    i, j = other.title_pairs(sets, thr=0.25, chunk=2)
    assert sorted(zip(i.tolist(), j.tolist(), strict=True)) == [(0, 1), (2, 3)]


def test_rowwise_jaccard():
    b = other.word_matrix([{"a", "b"}, {"b", "c"}, set()])
    out = other.rowwise_jaccard(b, np.array([0, 0]), np.array([1, 2]))
    assert np.allclose(out, [1 / 3, 0])


def test_meta_features_for_pairs():
    vids = [
        {
            "title": "Wheels on the Bus",
            "published": "2020-01-01T00:00:00Z",
            "duration": 120,
            "description": "a b",
            "tags": json.dumps(["bus"]),
        },
        {
            "title": "Wheels on the Bus Halloween",
            "published": "2020-01-11T00:00:00Z",
            "duration": 125,
            "description": "a c",
            "tags": json.dumps(["bus", "x"]),
        },
    ]
    f = other.meta_features(vids, np.array([0]), np.array([1]), set())
    assert set(f) == set(other.META_W)
    assert f["title_words"][0] == np.float32(3 / 4)
    assert f["tags"][0] == np.float32(0.5)
    assert f["dur_fit"][0] == 0
    assert np.isclose(f["days_log"][0], np.log1p(10))


def test_row_dots_in_chunks_equals_the_plain_product():
    rng = np.random.default_rng(0)
    m = rng.normal(size=(30, 7)).astype(np.float32)
    i, j = rng.integers(0, 30, 101), rng.integers(0, 30, 101)
    want = np.einsum("ij,ij->i", m[i], m[j])
    assert np.allclose(other.row_dots(m, i, j, chunk=10), want)
    assert other.row_dots(m, i, j).dtype == np.float32
    assert len(other.row_dots(m, i[:0], j[:0])) == 0


def test_stop_rule():
    miss, hit = ("same-song", 0.9), ("re-skin", 0.9)
    assert other.stop_rule([miss] * 9) == "active"
    assert other.stop_rule([miss] * 10).startswith("stopped: no re-skin")
    assert other.stop_rule([("re-skin", 0.4)] + [miss] * 9).startswith("stopped: no re-skin")  # too unsure
    assert other.stop_rule([("re-skin", 0.5)] + [miss] * 9) == "active"  # borderline: measured later
    assert other.stop_rule([hit] + [miss] * 14) == "active"
    assert other.stop_rule([hit] + [miss] * 15).startswith("stopped: 15 in a row")
    assert other.stop_rule([hit] * 100, cap=100) == "stopped: cap of 100 pairs"
    assert other.stop_rule([hit] * 100, cap=300) == "active"  # second pass


def test_families_are_connected_videos():
    assert other.families([("a", "b"), ("b", "c"), ("x", "y")]) == [["a", "b", "c"], ["x", "y"]]


def test_five_hour_reading(tmp_path, monkeypatch):
    p = tmp_path / "rate-limits.json"
    monkeypatch.setattr(other, "RATE_LIMITS", p)
    assert other.five_hour_used() == (None, None)
    p.write_text(json.dumps({"five_hour": {"used_percentage": 91.5, "resets_at": 1800000000}}))
    assert other.five_hour_used() == (91.5, 1800000000)


def test_allowance_first_look_then_rest(tmp_path, monkeypatch):
    monkeypatch.setattr(other, "DB", tmp_path / "other.db")
    con = other.connect()
    rows = [(f"a{k}", f"b{k}", "C", "queued") for k in range(30)]
    con.executemany("INSERT INTO pairs (a, b, channel, state) VALUES (?,?,?,?)", rows)
    assert other.allowance(con, "C") == other.FIRST_LOOK
    con.execute("UPDATE pairs SET state = 'sent' WHERE a IN ('a0', 'a1', 'a2')")
    assert other.allowance(con, "C") == other.FIRST_LOOK - 3
    con.execute("UPDATE pairs SET state = 'sent' WHERE CAST(substr(a, 2) AS INT) < 10")
    assert other.allowance(con, "C") == 0  # waits for the first look's labels
    con.execute("UPDATE pairs SET state = 'labelled' WHERE state = 'sent'")
    assert other.allowance(con, "C") == other.PAIRS_PER_CHANNEL - 10
    con.execute("UPDATE pairs SET state = 'sent' WHERE a = 'a10'")
    assert other.allowance(con, "C") == 0  # a sheet is out: wait for its labels


def test_download_order_takes_each_channels_best_pair_first():
    rows = [("a1", "a2", "A", 5.0), ("a3", "a4", "A", 4.0), ("b1", "b2", "B", 3.0), ("a2", "a5", "A", 2.0)]
    assert other.download_order(rows) == ["a1", "a2", "b1", "b2", "a3", "a4", "a5"]


def test_text_table_aligns_columns():
    out = other.text_table(["Stage", "Done"], [["Thumbnails", "4,229"], ["Agent", "12"]], right={1})
    assert out == ["Stage        Done", "----------  -----", "Thumbnails  4,229", "Agent          12"]


def test_reskin_status():
    rs = other.reskin_status
    assert rs("re-skin", 0.8, None, None) == "images"
    assert rs("re-skin", 0.55, None, None) == "waiting"
    assert rs("re-skin", 0.55, 0.7, 0.6) == "confirmed"
    assert rs("re-skin", 0.9, 0.7, 0.3) == ""  # inside a much longer video
    assert rs("captions", 0.8, 0.95, 0.95) == "confirmed"
    assert rs("new-intro", 0.6, None, None) == "waiting"
    assert rs("same-song", 0.9, 0.9, 0.9) == ""
    assert rs("re-skin", 0.4, None, None) == ""


def test_re_edit_is_a_reuse_kind_of_its_own():
    assert other.reskin_status("re-edit", 0.55, 0.8, 0.7) == "confirmed"
    assert other.KINDS["re-edit"] == ("re-edit",)
    assert "re-edit" in other.LABELS


def test_measured_label_from_the_pixels():
    ml = other.measured_label
    assert ml("re-skin", 0.98, 0.97) == "re-upload"  # the same video
    assert ml("re-edit", 1.0, 0.96) == "re-upload"
    assert ml("re-skin", 0.9, 0.3) == "re-edit"  # only some parts differ
    assert ml("re-skin", 0.2, 0.1) == "re-skin"  # most frames visibly changed
    assert ml("re-edit", 0.8, 0.6) == "re-edit"
    assert ml("captions", 1.0, 1.0) == "captions"
    assert ml("re-skin", None, None) == "re-skin"  # not downloaded yet


def test_identical_shares(tmp_path, monkeypatch):
    import media

    a = np.zeros((4, 36, 64, 3), np.uint8)
    b = a.copy()
    b[2:] = 200  # half of B is changed
    monkeypatch.setattr(media, "frames", lambda p, size, fps=None: a if p.name == "a" else b)
    ia, ib = other.identical_shares(tmp_path / "a", tmp_path / "b")
    assert ia == 1.0 and ib == 0.5


def test_next_sheet_holds_one_sheet_of_a_channel(tmp_path, monkeypatch):
    import review

    monkeypatch.setattr(other, "DB", tmp_path / "other.db")
    monkeypatch.setattr(other, "SHEETS", tmp_path / "sheets")
    monkeypatch.setattr(review, "image_path", lambda v, k: tmp_path / f"{v}-{k}.jpg")
    monkeypatch.setattr(review, "sheet", lambda pairs, out: None)
    con = other.connect()
    con.execute(
        "INSERT INTO channels (id, title, agent, batch, rank_score) VALUES ('C', 'Ch', 'active', 1, 1)"
    )
    rows = [(f"a{k}", f"b{k}", "C", "labelled" if k < 10 else "queued", 1 - k / 100) for k in range(60)]
    con.executemany("INSERT INTO pairs (a, b, channel, state, l) VALUES (?,?,?,?,?)", rows)
    con.executemany(
        "INSERT INTO videos (id, title, published, duration) VALUES (?, 't', '2020-01-01T00:00:00Z', 60)",
        [(v,) for a, b, *_ in rows for v in (a, b)],
    )
    con.commit()
    other.next_sheet(10)
    data = json.loads((tmp_path / "sheets" / "batch-001.json").read_text())
    assert [p["a"] for p in data["pairs"]] == [f"a{k}" for k in range(10, 20)]  # best 10 after the first look


def test_second_pass_needs_confirmed_reuse(tmp_path, monkeypatch):
    monkeypatch.setattr(other, "DB", tmp_path / "other.db")
    monkeypatch.setattr(other, "PAIRS_PER_CHANNEL", 300)
    con = other.connect()
    rows = [(f"a{k}", f"b{k}", "C", "labelled" if k < 100 else "queued") for k in range(150)]
    con.executemany("INSERT INTO pairs (a, b, channel, state) VALUES (?,?,?,?)", rows)
    con.execute("UPDATE pairs SET label = 're-skin', confidence = 0.5 WHERE a = 'a0'")
    assert other.allowance(con, "C") == 0  # only borderline calls: no second pass
    con.execute("UPDATE pairs SET frame_short = 0.2, frame_long = 0.2 WHERE a = 'a0'")
    assert other.allowance(con, "C") == 0  # measured, not reuse
    con.execute(
        "UPDATE pairs SET frame_short = 0.8, frame_long = 0.7, ident_a = 0.6, ident_b = 0.5 WHERE a = 'a0'"
    )
    assert other.allowance(con, "C") == 200  # confirmed: second pass up to 300
    con.execute("UPDATE pairs SET label = 're-edit' WHERE a = 'a0'")
    assert other.allowance(con, "C") == 0  # a confirmed re-edit alone doesn't open it


def test_no_second_pass_channels(tmp_path, monkeypatch):
    monkeypatch.setattr(other, "DB", tmp_path / "other.db")
    monkeypatch.setattr(other, "PAIRS_PER_CHANNEL", 300)
    monkeypatch.setattr(other, "NO_SECOND_PASS", {"C": "test"})
    monkeypatch.setattr(other, "confirmed_in", lambda con, cid: True)
    con = other.connect()
    rows = [(f"a{k}", f"b{k}", "C", "labelled" if k < 100 else "queued") for k in range(150)]
    con.executemany("INSERT INTO pairs (a, b, channel, state) VALUES (?,?,?,?)", rows)
    assert other.allowance(con, "C") == 0


def test_download_todo_puts_borderline_reskins_before_reedits():
    rows = [
        ("e1", "e2", "C", 0.9, 0.5, "re-edit"),
        ("s1", "s2", "C", 0.1, 0.5, "re-skin"),
        ("k1", "k2", "C", 0.5, 0.9, "re-edit"),  # confident: first whatever its label
    ]
    assert other.download_todo(rows) == ["k1", "k2", "s1", "s2", "e1", "e2"]


def test_finish_first_puts_videos_that_complete_a_pair_first():
    order = ["a", "b", "c", "d", "e"]
    pairs = [("a", "b"), ("c", "d"), ("e", "x")]
    have = {"x", "d"}.__contains__
    assert other.finish_first(order, pairs, have) == ["c", "e", "a", "b", "d"]
