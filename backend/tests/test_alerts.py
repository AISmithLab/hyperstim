"""The alert issues (plan 013, decision 12): fixed text with typed slots, nothing before a day,
comments only on a change or at 3 and 7 days, closing on recovery, and the limits."""

import importlib.metadata
import io
import json
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path
from typing import Any, cast

import jwt
import pytest

from hyperstim_api.collector import __main__ as collector_main
from hyperstim_api.collector import alerts
from hyperstim_api.collector.alerts import DAY_S, HOUR_S, Job, Seen
from hyperstim_api.collector.collector import utc
from hyperstim_api.collector.store import Store
from tests.conftest import FakePipeline
from tests.test_collector import Clock, FakeYouTube, make_collector

T0 = 1_793_000_000.0  # 2026-10-26 (a Monday), 07:33 UTC


def seen(
    last_added: float | None = T0, state: str = "running", jobs: dict[str, Job] | None = None
) -> Seen:
    return Seen(last_added=last_added, state=state, retrying=2, jobs=jobs or {})


class FakeIssues:
    def __init__(self) -> None:
        self.log: list[tuple[Any, ...]] = []
        self.number = 40

    def find_open(self, labels: tuple[str, ...]) -> int | None:
        return None

    def open(self, title: str, body: str, labels: tuple[str, ...]) -> int:
        self.number += 1
        self.log.append(("open", self.number, title, body, labels))
        return self.number

    def comment(self, number: int, body: str) -> None:
        self.log.append(("comment", number, body))

    def close(self, number: int, body: str) -> None:
        self.log.append(("close", number, body))


def hourly(start: float, hours: int, see: Any, memory: dict[str, Any]) -> list[alerts.Post]:
    """Runs `decide` every hour from `start`; `see(now)` gives what the check sees."""
    posts = []
    for h in range(hours):
        now = start + h * HOUR_S
        posts += alerts.decide(see(now), memory, now)
    return posts


@pytest.mark.parametrize(
    ("kind", "value", "expected"),
    [
        ("count", 3, "3"),
        ("count", "3 (see https://rr2---sn-x.googlevideo.com/…)", "unknown"),
        ("state", "blocked", "blocked"),
        ("state", "ERROR: HTTP Error 403 (from 203.0.113.7)", "unknown"),
        ("job", "backup", "backup"),
        ("job", "/srv/x/collector.db: database is locked", "unknown"),
        ("time", "2026-11-03 09:14 UTC", "2026-11-03 09:14 UTC"),
        ("time", "2026-11-03 09:14 UTC on host-1", "unknown"),
        ("date", "3 Nov 2026", "3 Nov 2026"),
        ("date", "3 Nov 2026\nmore", "unknown"),
    ],
)
def test_a_slot_takes_only_its_type(kind: str, value: object, expected: str) -> None:
    assert alerts.slot(kind, value) == expected


def test_every_template_fills_from_slots_only() -> None:
    title = alerts.fill(alerts.STALLED_TITLE, since_date=alerts.date_slot(T0))
    assert title == "Collector: no video added since 26 Oct 2026"
    body = alerts.fill(
        alerts.STALLED_BODY, since=alerts.time_slot(T0), state="blocked", retrying="3"
    )
    assert "since 2026-10-26 07:33 UTC" in body
    assert "YouTube is refusing our downloads" in body
    job = alerts.fill(alerts.JOB_BODY, job="data-commit", since="unknown", failures="2")
    assert "Nothing is lost" in job
    assert alerts.fill(alerts.STALLED_BODY, since="x", state="unknown", retrying="1")


def test_nothing_is_opened_before_a_day() -> None:
    memory: dict[str, Any] = {}
    assert alerts.decide(seen(), memory, T0 + 23 * HOUR_S) == []
    [post] = alerts.decide(seen(), memory, T0 + DAY_S)
    assert post.action == "open"
    assert post.title == "Collector: no video added since 26 Oct 2026"
    assert post.labels == ("alert", "alert:stalled")


def test_an_unchanged_problem_gets_no_comments_until_3_and_7_days() -> None:
    memory: dict[str, Any] = {}
    posts = hourly(T0 + DAY_S, 8 * 24, lambda now: seen(), memory)
    assert [p.action for p in posts] == ["open", "comment", "comment"]
    assert posts[1].body == "Still no new video after 3 days. State: `running`."
    assert posts[2].body.startswith("Still no new video after 7 days.")
    assert posts[2].body.endswith("the next comment will be when it works again.")
    assert hourly(T0 + 9 * DAY_S, 24 * 5, lambda now: seen(), memory) == []


def test_a_state_change_is_reported_once_it_held_for_two_checks() -> None:
    memory: dict[str, Any] = {}
    alerts.decide(seen(state="not-running"), memory, T0 + DAY_S)
    # A one-check flicker isn't reported.
    assert alerts.decide(seen(state="blocked"), memory, T0 + DAY_S + HOUR_S) == []
    assert alerts.decide(seen(state="not-running"), memory, T0 + DAY_S + 2 * HOUR_S) == []
    assert alerts.decide(seen(state="blocked"), memory, T0 + DAY_S + 3 * HOUR_S) == []
    [post] = alerts.decide(seen(state="blocked"), memory, T0 + DAY_S + 4 * HOUR_S)
    assert post.body.startswith("Still no new video. State is now `blocked`.")
    assert alerts.decide(seen(state="blocked"), memory, T0 + DAY_S + 5 * HOUR_S) == []


def test_recovery_closes_and_the_kind_waits_a_day_before_opening_again() -> None:
    memory: dict[str, Any] = {}
    alerts.decide(seen(), memory, T0 + DAY_S)
    back = T0 + DAY_S + 30 * 60
    [close] = alerts.decide(seen(last_added=back), memory, T0 + DAY_S + HOUR_S)
    assert close.action == "close"
    assert close.body == "Working again since 2026-10-27 08:03 UTC."
    # Stalled again a day later, but the issue closed under 24 h ago: held back for an hour.
    assert alerts.decide(seen(last_added=back), memory, back + DAY_S) == []
    [again] = alerts.decide(seen(last_added=back), memory, back + DAY_S + HOUR_S)
    assert again.action == "open"


def test_at_most_3_issues_a_day() -> None:
    memory: dict[str, Any] = {}
    jobs = {w: Job(T0, T0) for w in ("repair", "details", "discovery", "upload-lists")}
    posts = alerts.decide(seen(jobs=jobs), memory, T0 + DAY_S)
    assert [p.key for p in posts] == ["stalled", "job:repair", "job:details"]
    assert alerts.decide(seen(jobs=jobs), memory, T0 + DAY_S + HOUR_S) == []
    later = alerts.decide(seen(jobs=jobs), memory, T0 + 2 * DAY_S + HOUR_S)
    assert [p.key for p in later] == ["job:discovery", "job:upload-lists"]


def test_a_failing_job_is_named_by_when_it_last_worked() -> None:
    memory: dict[str, Any] = {}
    backup = Job(T0, T0 + DAY_S, failures=26)  # daily: due a day after it last worked

    def at(now: float) -> list[alerts.Post]:
        return alerts.decide(
            seen(now - HOUR_S, jobs={"backup": backup}), memory, now
        )  # videos come in

    assert at(T0 + 47 * HOUR_S) == []
    [post] = at(T0 + 2 * DAY_S)
    assert post.title == "Collector: backup not working since 26 Oct 2026"
    assert "- Failures in a row: 26" in post.body
    assert post.labels == ("alert", "alert:job-failing", "job:backup")
    [mark] = at(T0 + 3 * DAY_S)
    assert mark.body == "`backup` still not working after 3 days."


def test_a_failing_waiting_channels_refresh_is_retried_daily_and_reported_after_a_week(
    tmp_path: Path, pipeline: FakePipeline
) -> None:
    clock = Clock()
    youtube = FakeYouTube()
    collector = make_collector(tmp_path, youtube, pipeline, clock)
    store = collector.store
    waiting = "UC" + "w" * 22
    store.upsert_channel(id=waiting, title="W", status="in", source="discovery")
    youtube.channels[waiting] = ("W", 50_000, 200)
    start = clock()
    collector.api_job(collector.refresh_waiting, start)  # a good run
    store.update_channel(waiting, checked_at=utc(start - 8 * DAY_S))  # due again
    youtube.fails = lambda method, params: method == "channels"
    youtube.calls.clear()
    memory: dict[str, Any] = {}
    reported: list[float] = []
    for h in range(1, 8 * 24 + 1):
        now = start + h * HOUR_S
        collector.api_job(collector.refresh_waiting, now)
        store.set("tick_at", now)
        for post in alerts.decide(alerts.observe(store, now, None), memory, now):
            if post.key == "job:waiting-channels" and post.action == "open":
                reported.append(h)
                assert post.title == "Collector: waiting-channels not working since 26 Oct 2026"
                assert post.labels == ("alert", "alert:job-failing", "job:waiting-channels")
    # Tried at hour 1, again 1 hour and then 6 hours later, then once a day: 1, 2, 8, 32, …
    assert len(youtube.calls) == len([1, 2, *range(8, 8 * 24 + 1, 24)])
    assert reported == [7 * 24]  # not before a whole week without a good run
    youtube.fails = lambda method, params: False
    later = start + 8 * DAY_S + DAY_S
    collector.api_job(collector.refresh_waiting, later)
    assert "waiting-channels" in alerts.observe(store, later, None).jobs
    closes = alerts.decide(alerts.observe(store, later, None), memory, later)
    assert [p.action for p in closes if p.key == "job:waiting-channels"] == ["close"]


def test_a_stopped_collector_is_one_issue_not_one_per_job() -> None:
    memory: dict[str, Any] = {}
    jobs = {"repair": Job(T0, T0), "data-commit": Job(T0, T0 + DAY_S)}
    posts = alerts.decide(seen(state="not-running", jobs=jobs), memory, T0 + 2 * DAY_S)
    assert [p.key for p in posts] == ["stalled", "job:data-commit"]


def test_the_daily_commit_is_followed_through_systemds_last_run() -> None:
    memory: dict[str, Any] = {}

    def run(at: float, result: str) -> Job | None:
        return alerts.data_commit_job(
            memory, "x-data.service", lambda unit: f"Result={result}\nExecMainExitTimestamp=@{at}"
        )

    assert run(T0, "success") == Job(T0, T0 + DAY_S, 0)
    assert run(T0 + DAY_S, "exit-code") == Job(T0, T0 + DAY_S, 1)
    assert run(T0 + DAY_S, "exit-code") == Job(T0, T0 + DAY_S, 1)  # the same run, seen again
    assert run(T0 + 2 * DAY_S, "exit-code") == Job(T0, T0 + DAY_S, 2)
    assert run(T0 + 3 * DAY_S, "success") == Job(T0 + 3 * DAY_S, T0 + 4 * DAY_S, 0)


def test_the_check_reads_the_collector_and_sends(tmp_path: Path) -> None:
    store = Store(tmp_path / "collector.db")
    store.db.execute("INSERT INTO collected VALUES ('v1', ?, 'music', '{}', 0.1, '{}')", (utc(T0),))
    store.set("tick_at", T0 + 2 * DAY_S)  # running
    store.set("blocked_until", T0 + 3 * DAY_S)
    store.set("ok:repair", utc(T0 + 2 * DAY_S))
    issues = FakeIssues()
    memory = tmp_path / "alerts.json"
    alerts.check(store, memory, issues, T0 + 2 * DAY_S)
    [(action, number, title, body, labels)] = issues.log
    assert (action, number, title) == ("open", 41, "Collector: no video added since 26 Oct 2026")
    assert "State: `blocked`" in body
    assert json.loads(memory.read_text())["issues"]["stalled"]["number"] == 41

    store.db.execute(
        "INSERT INTO collected VALUES ('v2', ?, 'music', '{}', 0.1, '{}')",
        (utc(T0 + 2 * DAY_S + 600),),
    )
    alerts.check(store, memory, issues, T0 + 2 * DAY_S + HOUR_S)
    assert issues.log[-1] == ("close", 41, "Working again since 2026-10-28 07:43 UTC.")
    assert json.loads(memory.read_text())["issues"] == {}


def test_a_failed_send_is_tried_again_at_the_next_check(tmp_path: Path) -> None:
    store = Store(tmp_path / "collector.db")
    store.db.execute("INSERT INTO collected VALUES ('v1', ?, 'music', '{}', 0.1, '{}')", (utc(T0),))

    class Down(FakeIssues):
        def open(self, title: str, body: str, labels: tuple[str, ...]) -> int:
            raise OSError("network down")

    memory = tmp_path / "alerts.json"
    alerts.check(store, memory, Down(), T0 + DAY_S)
    assert json.loads(memory.read_text())["issues"] == {}
    issues = FakeIssues()
    alerts.check(store, memory, issues, T0 + DAY_S + HOUR_S)
    assert issues.log[0][0] == "open"


def test_the_collector_records_what_the_check_reads(tmp_path: Path, pipeline: FakePipeline) -> None:
    """The heartbeat, the backup's time and the export's failures (collector.py)."""
    clock = Clock()
    collector = make_collector(tmp_path, FakeYouTube(), pipeline, clock)
    store = collector.store
    collector.tick()
    assert float(store.get("tick_at")) == clock()
    assert store.get("ok:back_up") == utc(clock())
    folder = tmp_path / "data" / "collected"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "removed.tsv").unlink(missing_ok=True)
    (folder / "removed.tsv").mkdir()  # the export can't replace a folder
    collector.export()
    assert store.get("export_failures") == "1"
    assert float(store.get("export_failed_since")) == clock()


# yt-dlp failing (2026-12-02): live checks failing for playable videos, and format errors.


class YtDlpScene:
    """A collector that keeps adding videos (so nothing is `stalled`), an analysis folder, and
    the hourly check over them."""

    def __init__(self, tmp_path: Path) -> None:
        self.store = Store(tmp_path / "collector.db")
        self.analyses = tmp_path / "analyses"
        self.analyses.mkdir()
        self.memory = tmp_path / "alerts.json"
        self.issues = FakeIssues()
        self.n = 0

    def download(self, at: float, outcome: str = "collected", message: str = "") -> None:
        self.n += 1
        self.store.log_attempt(f"vid{self.n:08d}", at, outcome, message)
        if outcome == "collected":
            self.store.db.execute(
                "INSERT INTO collected VALUES (?, ?, 'music', '{}', 0.1, '{}')",
                (f"vid{self.n:08d}", utc(at)),
            )

    def marker(self, name: str, at: float) -> None:
        (self.analyses / name).write_text(f"{at}\n")

    def check(self, now: float) -> list[alerts.Post]:
        self.store.set("tick_at", now)
        return alerts.check(self.store, self.memory, self.issues, now, analysis_dir=self.analyses)


def test_live_checks_failing_while_the_collector_works_open_an_issue_after_a_day(
    tmp_path: Path,
) -> None:
    scene = YtDlpScene(tmp_path)
    scene.marker("youtube-blocked", T0 - 3 * DAY_S)  # an old block
    (scene.analyses / "live0000001.json").write_text(json.dumps({"status": "waiting"}))
    (scene.analyses / "live0000002.json").write_text(json.dumps({"status": "done"}))
    posts = []
    for h in range(26):
        now = T0 + h * HOUR_S
        scene.download(now - 600)
        scene.marker("youtube-failing", now - 60)  # the hourly retry fails again
        posts += scene.check(now)
    [opened] = posts
    assert opened.action == "open"
    assert opened.title == "Live checks: playable videos failing since 26 Oct 2026"
    assert opened.labels == ("alert", "alert:live-check-failing")
    assert "Since 2026-10-26 07:33 UTC, live checks have failed" in opened.body
    assert "(the last one 2026-10-27 07:23 UTC)" in opened.body
    assert "- Checks waiting: 1" in opened.body
    assert "yt-dlp likely needs an upgrade (plan 002)" in opened.body
    assert posts[0] == opened and [p.action for p in posts] == ["open"]
    # A check goes through: the API removes the marker, and the issue closes.
    (scene.analyses / "youtube-failing").unlink()
    [closed] = scene.check(T0 + 26 * HOUR_S)
    assert closed.action == "close"


def test_a_real_block_or_a_stopped_collector_is_not_a_failing_yt_dlp(tmp_path: Path) -> None:
    # A newer bot-check marker: YouTube blocks us, which `stalled` reports if it lasts.
    scene = YtDlpScene(tmp_path)
    for h in range(30):
        now = T0 + h * HOUR_S
        scene.download(now - 600)
        scene.marker("youtube-failing", now - 120)
        scene.marker("youtube-blocked", now - 60)
        assert scene.check(now) == []
    # The collector hasn't downloaded since the failures began: not a sign that it's ours.
    other = YtDlpScene(tmp_path / "other")
    other.download(T0 - 600)
    for h in range(30):
        other.marker("youtube-failing", T0 + h * HOUR_S - 60)
        posts = other.check(T0 + h * HOUR_S)
        assert all(p.key != "live-check-failing" for p in posts)


def test_live_checks_failing_for_less_than_a_day_open_nothing(tmp_path: Path) -> None:
    scene = YtDlpScene(tmp_path)
    for h in range(24):
        now = T0 + h * HOUR_S
        scene.download(now - 600)
        scene.marker("youtube-failing", now - 60)
        assert scene.check(now) == []


def test_five_format_errors_in_a_day_open_an_issue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(alerts, "ytdlp_released", lambda: T0 - 100 * DAY_S)
    scene = YtDlpScene(tmp_path)
    error = "ERROR: [youtube] abc: Requested format is not available. Use --list-formats"
    for k in range(4):
        scene.download(T0 + k * HOUR_S, "failed", error)
    scene.download(T0 + 4 * HOUR_S, "failed", "ERROR: [youtube] abc: Video unavailable")
    scene.download(T0 + 4 * HOUR_S, "blocked", error)  # only failed downloads count
    scene.download(T0 + 4 * HOUR_S + 60)
    assert scene.check(T0 + 5 * HOUR_S) == []  # 4 in 24 hours
    scene.download(T0 + 5 * HOUR_S, "failed", error)
    scene.download(T0 + 5 * HOUR_S + 60)
    [opened] = scene.check(T0 + 6 * HOUR_S)
    assert opened.title == "Collector: yt-dlp failing on formats since 26 Oct 2026"
    assert opened.labels == ("alert", "alert:ytdlp-format-errors")
    assert "Since 2026-10-26 07:33 UTC, downloads keep failing" in opened.body
    assert ": 5 in the past 24 hours." in opened.body
    assert "- Installed yt-dlp: released 18 Jul 2026" in opened.body
    assert "Upgrade yt-dlp (plan 002)" in opened.body
    # It keeps its date while it lasts, and closes once the day has fewer than 5.
    scene.download(T0 + 20 * HOUR_S, "failed", error)
    assert scene.check(T0 + 21 * HOUR_S) == []
    [closed] = scene.check(T0 + 25 * HOUR_S)  # the first two are over a day old
    assert closed.action == "close"


def test_the_yt_dlp_slots_take_only_their_types(tmp_path: Path) -> None:
    released = alerts.ytdlp_released()
    assert released is not None  # the installed version parses as a date
    assert alerts.date_slot(released) != alerts.UNKNOWN
    body = alerts.fill(
        alerts.LIVE_BODY,
        since=alerts.time_slot(T0),
        last_download=alerts.time_slot(None),
        waiting=alerts.slot("count", "3 (/srv/x)"),
    )
    assert "(the last one unknown)" in body
    assert "- Checks waiting: unknown" in body


def test_an_unknown_yt_dlp_version_is_no_date(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(name: str) -> str:
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, "version", missing)
    assert alerts.ytdlp_released() is None
    monkeypatch.setattr(importlib.metadata, "version", lambda name: "1.0.dev")
    assert alerts.ytdlp_released() is None


def test_a_failing_yt_dlp_gets_the_3_day_reminder_and_unreadable_checks_are_skipped(
    tmp_path: Path,
) -> None:
    scene = YtDlpScene(tmp_path)
    (scene.analyses / "live0000001.json").write_text("{not json")
    (scene.analyses / "live0000002.json").write_text(json.dumps({"status": "waiting"}))
    posts = []
    for h in range(4 * 24):
        now = T0 + h * HOUR_S
        scene.download(now - 600)
        scene.marker("youtube-failing", now - 60)
        posts += scene.check(now)
    assert [p.action for p in posts] == ["open", "comment"]
    assert "- Checks waiting: 1" in posts[0].body
    assert posts[1].body == "Still failing after 3 days."


# --- Signing in as the GitHub App (2026-12-03) ------------------------------------------------


@pytest.fixture(scope="module")
def app_key() -> tuple[bytes, bytes]:
    """A throwaway RSA key: the private key in PEM, and its public key to check signatures."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return private, public


class FakeGitHub:
    """Stands in for `urlopen`: the app's installation, its token, and the issue calls."""

    def __init__(self, fail_exchange: bool = False) -> None:
        self.calls: list[tuple[str, str, str, Any]] = []
        self.fail_exchange = fail_exchange

    def __call__(self, request: urllib.request.Request, timeout: float) -> io.BytesIO:
        auth = str(request.get_header("Authorization")).removeprefix("Bearer ")
        body = json.loads(cast(bytes, request.data)) if request.data else None
        url = request.full_url
        self.calls.append((request.get_method(), url, auth, body))
        if url.endswith("/repos/lab/site/installation"):
            answer: Any = {"id": 77}
        elif url.endswith("/app/installations/77/access_tokens"):
            if self.fail_exchange:
                raise urllib.error.HTTPError(url, 401, "Bad", Message(), io.BytesIO(b"ghs_leak"))
            answer = {"token": "ghs_installation"}
        elif "/issues?state=open" in url:
            answer = []
        elif url.endswith("/issues"):
            answer = {"number": 12}
        else:
            answer = {}
        return io.BytesIO(json.dumps(answer).encode())


def test_the_app_signs_in_once_and_the_issue_calls_use_its_installation_token(
    monkeypatch: pytest.MonkeyPatch, app_key: tuple[bytes, bytes]
) -> None:
    github = FakeGitHub()
    monkeypatch.setattr(urllib.request, "urlopen", github)
    issues = alerts.GitHubIssues("lab/site", "123", app_key[0], clock=lambda: T0)
    assert issues.find_open(("alert", "alert:stalled")) is None
    assert issues.open("Title", "Body", ("alert",)) == 12
    issues.close(12, "Working again.")

    (_, _, app_jwt, _), (_, _, app_jwt2, exchange) = github.calls[:2]
    assert app_jwt == app_jwt2
    claims = jwt.decode(app_jwt, app_key[1], algorithms=["RS256"], options={"verify_exp": False})
    assert claims["iss"] == "123"
    assert claims["exp"] - T0 <= 10 * 60
    assert claims["iat"] <= T0
    assert exchange == {"repositories": ["site"], "permissions": {"issues": "write"}}
    rest = github.calls[2:]
    assert [c[0] for c in rest] == ["GET", "POST", "POST", "PATCH"]
    assert all(c[1].startswith("https://api.github.com/repos/lab/site/issues") for c in rest)
    assert all(c[2] == "ghs_installation" for c in rest)


def test_a_failed_sign_in_posts_nothing_and_logs_no_response_text(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    app_key: tuple[bytes, bytes],
) -> None:
    github = FakeGitHub(fail_exchange=True)
    monkeypatch.setattr(urllib.request, "urlopen", github)
    store = Store(tmp_path / "collector.db")
    store.db.execute("INSERT INTO collected VALUES ('v1', ?, 'music', '{}', 0.1, '{}')", (utc(T0),))
    memory = tmp_path / "alerts.json"
    issues = alerts.GitHubIssues("lab/site", "123", app_key[0], clock=lambda: T0 + DAY_S)
    alerts.check(store, memory, issues, T0 + DAY_S)
    assert json.loads(memory.read_text())["issues"] == {}
    assert not any("/issues" in c[1] for c in github.calls)
    assert "HTTPError" in caplog.text
    assert "ghs_leak" not in caplog.text


def test_the_app_comes_from_its_id_and_the_key_systemd_hands_over(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    app_key: tuple[bytes, bytes],
) -> None:
    for name in ("ALERT_APP_ID", "ALERT_APP_KEY", "CREDENTIALS_DIRECTORY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ALERT_REPO", "lab/site")
    assert isinstance(collector_main.alert_issues(), alerts.LogOnly)

    monkeypatch.setenv("ALERT_APP_ID", "123")
    assert isinstance(collector_main.alert_issues(), alerts.LogOnly)
    assert "needs both" in caplog.text

    (tmp_path / "alerts-app.pem").write_bytes(app_key[0])
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    issues = collector_main.alert_issues()
    assert isinstance(issues, alerts.GitHubIssues)
    assert issues.key == app_key[0]

    monkeypatch.delenv("CREDENTIALS_DIRECTORY")
    monkeypatch.setenv("ALERT_APP_KEY", str(tmp_path / "alerts-app.pem"))
    assert isinstance(collector_main.alert_issues(), alerts.GitHubIssues)


def test_the_app_needs_a_repo_and_a_numeric_id(app_key: tuple[bytes, bytes]) -> None:
    with pytest.raises(ValueError, match="ALERT_REPO"):
        alerts.GitHubIssues("not a repo", "123", app_key[0])
    with pytest.raises(ValueError, match="ALERT_APP_ID"):
        alerts.GitHubIssues("lab/site", "my-app", app_key[0])
