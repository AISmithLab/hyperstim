import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build_other_site as bos  # noqa: E402
import build_report  # noqa: E402
import build_search_site as site  # noqa: E402
import other_reports  # noqa: E402

PUB = {"a": "2020-01-01", "b": "2021-01-01", "c": "2022-01-01", "x": "2019-01-01", "y": "2023-01-01"}


def test_select_spans_confirmed_families_from_the_earliest():
    rows = [
        ("b", "c", "C1", "re-skin", "confirmed"),
        ("a", "b", "C1", "re-skin", "confirmed"),
        ("a", "c", "C1", "re-skin", "images"),  # not downloaded: no report
        ("y", "x", "C2", "overlay", "confirmed"),
    ]
    sel = other_reports.select(rows, PUB)
    assert [(p["a"], p["b"], p["kind"]) for p in sel] == [
        ("a", "b", "re-skin"),
        ("b", "c", "re-skin"),
        ("x", "y", "overlay"),
    ]
    assert sel[0]["name"] == "Oth-a-b"


def test_groups_of_puts_confirmed_groups_first():
    rows = [
        {
            "a": "a",
            "b": "b",
            "channel": "C1",
            "status": "images",
            "confidence": 0.8,
            "share": None,
            "source": "",
        },
        {
            "a": "x",
            "b": "y",
            "channel": "C2",
            "status": "confirmed",
            "confidence": 0.6,
            "share": 0.9,
            "source": "frames",
        },
        {
            "a": "a",
            "b": "c",
            "channel": "C1",
            "status": "images",
            "confidence": 0.9,
            "share": None,
            "source": "",
        },
    ]
    gs = bos.groups_of(rows, PUB)
    assert [g["videos"] for g in gs] == [["x", "y"], ["a", "b", "c"]]
    assert gs[0]["pairs"][0]["type"] == "Confirmed frame by frame"
    assert gs[1]["confirmed"] == 0


def test_public_data_holdout_drops_views(tmp_path):
    p = tmp_path / "r.json"
    p.write_text(
        json.dumps(
            {
                "videos": {"a": {"description": "d", "stats": {"viewCount": 5}}},
                "signals": {"changes": {"audience": {"a": {"viewCount": 5}}}},
            }
        )
    )
    d = build_report.public_data(p, holdout=True)
    assert d["holdout"] is True
    assert d["videos"]["a"]["stats"] == {} and "description" not in d["videos"]["a"]
    assert d["signals"]["changes"]["audience"] == {"a": {}}
    assert "holdout" not in build_report.public_data(p)


def test_columns_and_group_page_without_audience():
    names = [c[0] for c in site.columns(audience=False)]
    assert "Views" not in names and "Like rate" not in names and "Visual intensity" in names
    assert len(site.columns()) == len(names) + 3
    page = site.group_page("", "", audience=False)
    assert "const AUDIENCE = false;" in page and "__AUDIENCE__" not in page


def test_viewer_copy_skips_files_too_big_for_the_asset_store(tmp_path, monkeypatch):
    import yt

    src = tmp_path / "src.mp4"
    src.write_bytes(b"x" * 10)
    monkeypatch.setattr(yt, "video_path", lambda v: src)
    monkeypatch.setattr(bos, "VIEWER", tmp_path / "viewer")
    monkeypatch.setattr(bos, "ASSET_LIMIT", 100)
    (tmp_path / "viewer").mkdir()
    (tmp_path / "viewer" / "big.mp4").write_bytes(b"x" * 101)
    (tmp_path / "viewer" / "ok.mp4").write_bytes(b"x" * 100)
    assert bos.viewer_copy("big") is None  # a long video still too big after re-encoding: stills only
    assert bos.viewer_copy("ok") == tmp_path / "viewer" / "ok.mp4"


def test_assign_groups_to_pages():
    g1 = {"confirmed": 1, "videos": ["a", "b"]}
    g2 = {"confirmed": 1, "videos": ["c", "d"]}
    g3 = {"confirmed": 0, "videos": ["e", "f"]}
    assets = {"p1": {"a": "/_blob/1", "b": "/_blob/2", "c": "/_blob/3"}, "p2": {}}
    # g1 is fully stored on page 1; g2 lacks a video there and g3 isn't confirmed: both go to the last page
    assert bos.assign([g1, g2, g3], ["p1", "p2"], assets) == {"p1": [0], "p2": [1, 2]}
    assert bos.assign([g1, g2], ["p1"], {"p1": {}}) == {"p1": [0, 1]}  # a single page takes everything
