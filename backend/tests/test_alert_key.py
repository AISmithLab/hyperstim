"""Installing the alert check's GitHub App key on the server (plan 013, decision 12):
deploy/alert-key.sh, which setup.sh runs as root."""

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ALERT_KEY = ROOT / "deploy" / "alert-key.sh"
PEM = b"-----BEGIN RSA PRIVATE KEY-----\nMIIE...\n-----END RSA PRIVATE KEY-----\n"


def run(app_id: str, key: Path | str, installed: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(ALERT_KEY), app_id, str(key), str(installed)], capture_output=True, text=True
    )


def test_the_downloaded_key_can_be_deleted_once_installed(tmp_path: Path) -> None:
    downloaded, installed = tmp_path / "app.pem", tmp_path / "alerts-app.pem"
    downloaded.write_bytes(PEM)
    first = run("123", downloaded, installed)
    assert first.returncode == 0, first.stderr
    assert first.stdout.strip() == str(installed)
    assert installed.read_bytes() == PEM
    assert installed.stat().st_mode & 0o777 == 0o600

    downloaded.unlink()  # as deploy/README.md says, once setup.sh has run
    again = run("123", downloaded, installed)
    assert again.returncode == 0, again.stderr
    assert again.stdout == ""
    assert installed.read_bytes() == PEM


def test_a_new_key_replaces_the_installed_one(tmp_path: Path) -> None:
    downloaded, installed = tmp_path / "app.pem", tmp_path / "alerts-app.pem"
    installed.write_bytes(PEM)
    downloaded.write_bytes(PEM.replace(b"MIIE", b"MIIF"))
    result = run("123", downloaded, installed)
    assert result.returncode == 0, result.stderr
    assert installed.read_bytes() == downloaded.read_bytes()


def test_an_app_without_any_key_or_with_a_wrong_file_is_refused(tmp_path: Path) -> None:
    installed = tmp_path / "alerts-app.pem"
    missing = run("123", tmp_path / "gone.pem", installed)
    assert missing.returncode != 0
    assert "ALERT_APP_KEY" in missing.stderr
    assert not installed.exists()

    not_a_key = tmp_path / "notes.txt"
    not_a_key.write_text("hello\n")
    wrong = run("123", not_a_key, installed)
    assert wrong.returncode != 0
    assert "isn't a PEM private key" in wrong.stderr


def test_no_app_leaves_an_empty_key_so_the_check_only_logs(tmp_path: Path) -> None:
    installed = tmp_path / "alerts-app.pem"
    installed.write_bytes(PEM)  # an app that was taken out of server.env
    result = run("", "", installed)
    assert result.returncode == 0, result.stderr
    assert installed.read_bytes() == b""
    assert run("", "", installed).stdout == ""  # already empty: nothing changes

    alone = run("", tmp_path / "app.pem", installed)
    assert alone.returncode != 0
    assert "without ALERT_APP_ID" in alone.stderr
