import hashlib
import json

import httpx
import pytest

from jarvis import launcher, update

DATA = b"setup" * 1000
SHA = hashlib.sha256(DATA).hexdigest()
URL = "https://github.com/VMMNick/jarvis/releases/download/v9.0.0/JarvisSetup.exe"


def release(tag="v9.0.0", **changes):
    asset = {
        "name": "JarvisSetup.exe",
        "browser_download_url": URL,
        "digest": f"sha256:{SHA}",
        "size": len(DATA),
    }
    return {"tag_name": tag, "assets": [asset | changes]}


def github(body, status=200):
    return httpx.MockTransport(lambda request: httpx.Response(status, content=json.dumps(body)))


def test_versions_are_compared_as_numbers():
    assert update.newer("0.10.0", "0.9.9")
    assert not update.newer("0.3.0", "0.3.0")
    assert not update.newer("0.1.0", "0.3.0")


def test_newer_release_is_offered():
    assert update.latest(github(release())) == update.Release("9.0.0", URL, SHA, len(DATA))


@pytest.mark.parametrize("tag", ["v0.1.0", f"v{update.__version__}"])
def test_older_or_same_release_is_never_offered(tag):
    assert update.latest(github(release(tag))) is None


def test_no_releases_yet():
    assert update.latest(github({}, 404)) is None


@pytest.mark.parametrize(
    ("body", "status", "message"),
    [
        (release() | {"assets": []}, 200, "ще готується"),
        (release(browser_download_url="https://example.com/JarvisSetup.exe"), 200, "ще готується"),
        (release(digest=None), 200, "ще готується"),
        (release("nightly"), 200, "номер версії"),
        ({}, 403, "зачекати"),
        ({}, 500, "зв'язатися"),
    ],
)
def test_unsuitable_answers_are_explained(body, status, message):
    with pytest.raises(update.UpdateError, match=message):
        update.latest(github(body, status))


def test_download_is_verified(tmp_path, monkeypatch):
    monkeypatch.setattr(update.tempfile, "gettempdir", lambda: str(tmp_path))
    server = httpx.MockTransport(lambda request: httpx.Response(200, content=DATA))
    percents = []
    good = update.Release("9.0.0", URL, SHA, len(DATA))
    assert update.download(good, percents.append, server).read_bytes() == DATA
    assert percents[-1] == 100

    bad = update.Release("9.0.0", URL, "0" * 64, len(DATA))
    with pytest.raises(update.UpdateError, match="пошкодженим"):
        update.download(bad, percents.append, server)
    assert not (tmp_path / "JarvisUpdate" / "JarvisSetup.exe").exists()


@pytest.mark.parametrize("running", [True, False])
def test_jarvis_returns_only_if_it_was_running(tmp_path, monkeypatch, running):
    calls = []
    monkeypatch.setattr(launcher, "running", lambda: ["process"] if running else [])
    monkeypatch.setattr(launcher, "close_running", lambda: calls.append("close"))
    monkeypatch.setattr(update.subprocess, "Popen", lambda args, cwd: calls.append(args))
    update.start(tmp_path / "JarvisSetup.exe", tmp_path / "config.toml", tmp_path)
    assert ("close" in calls) == running
    assert calls[-1][1:] == ["/update", f"/dir={tmp_path}", *(["/run"] if running else [])]


def test_jarvis_is_started_again_when_the_installer_is_blocked(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(launcher, "running", lambda: ["process"])
    monkeypatch.setattr(launcher, "close_running", lambda: None)
    monkeypatch.setattr(launcher, "restart", calls.append)
    with pytest.raises(update.UpdateError):
        update.start(tmp_path / "missing.exe", tmp_path / "config.toml", tmp_path)
    assert calls == [tmp_path / "config.toml"]


def test_copy_from_git_is_not_touched(tmp_path):
    assert not update.installed(tmp_path)
    (tmp_path / "JarvisSetup.exe").touch()
    assert update.installed(tmp_path)
    (tmp_path / ".git").mkdir()
    assert not update.installed(tmp_path)
