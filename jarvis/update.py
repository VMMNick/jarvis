"""Оновлення з випусків на GitHub. Файли замінює JarvisSetup.exe із самого випуску."""

import hashlib
import re
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

from jarvis import __version__, launcher

LATEST = "https://api.github.com/repos/VMMNick/jarvis/releases/latest"
_DOWNLOADS = "https://github.com/VMMNick/jarvis/releases/download/"
SETUP = "JarvisSetup.exe"
FOLDER = Path(__file__).resolve().parent.parent
_TIMEOUT = 30


class UpdateError(Exception):
    """Помилка, текст якої можна показати користувачеві."""


@dataclass(frozen=True)
class Release:
    version: str
    url: str
    sha256: str
    size: int


def installed(folder: Path = FOLDER) -> bool:
    """Копію з git оновлює git: інсталятор переписав би в ній незбережені зміни."""
    return (folder / SETUP).is_file() and not (folder / ".git").exists()


def newer(version: str, current: str = __version__) -> bool:
    return _numbers(version) > _numbers(current)


def _numbers(version: str) -> tuple[int, ...]:
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise UpdateError(f"Незрозумілий номер версії на GitHub: {version[:40]}.")
    return tuple(map(int, version.split(".")))


def latest(transport: httpx.BaseTransport | None = None) -> Release | None:
    """Новіший випуск або None, якщо оновлювати нічого."""
    try:
        with httpx.Client(timeout=_TIMEOUT, transport=transport) as client:
            response = client.get(LATEST, headers={"Accept": "application/vnd.github+json"})
            if response.status_code == 404:
                return None  # випусків ще немає
            if response.status_code in (403, 429):
                raise UpdateError("GitHub просить зачекати. Спробуйте за годину.")
            response.raise_for_status()
            data = response.json()
    except (httpx.HTTPError, ValueError) as error:
        raise UpdateError("Не вдалося зв'язатися з GitHub. Перевірте інтернет.") from error
    version = data["tag_name"].removeprefix("v")
    if not newer(version):
        return None
    for asset in data["assets"]:
        digest = asset.get("digest") or ""
        if (
            asset["name"] == SETUP
            and asset["browser_download_url"].startswith(_DOWNLOADS)
            and digest.startswith("sha256:")
        ):
            sha256 = digest.removeprefix("sha256:")
            return Release(version, asset["browser_download_url"], sha256, asset["size"])
    # Інсталятор додається до випуску автоматично, після перевірки на чистій Windows.
    raise UpdateError(f"Версія {version} ще готується. Спробуйте за кілька хвилин.")


def download(
    release: Release,
    report: Callable[[int], None],
    transport: httpx.BaseTransport | None = None,
) -> Path:
    """Завантажує інсталятор і звіряє контрольну суму. report отримує відсотки."""
    target = Path(tempfile.gettempdir(), "JarvisUpdate", SETUP)
    digest, done = hashlib.sha256(), 0
    try:
        target.parent.mkdir(exist_ok=True)
        with (
            httpx.Client(timeout=_TIMEOUT, follow_redirects=True, transport=transport) as client,
            client.stream("GET", release.url) as response,
            target.open("wb") as file,
        ):
            response.raise_for_status()
            for part in response.iter_bytes():
                file.write(part)
                digest.update(part)
                done += len(part)
                report(min(100, 100 * done // max(1, release.size)))
    except httpx.HTTPError as error:
        raise UpdateError("Завантаження обірвалося. Спробуйте ще раз.") from error
    except OSError as error:
        raise UpdateError(f"Не вдалося записати файл оновлення: {error}") from error
    if digest.hexdigest() != release.sha256:
        target.unlink()
        raise UpdateError("Файл завантажився пошкодженим. Спробуйте ще раз.")
    return target


def start(setup: Path, config: Path, folder: Path = FOLDER) -> None:
    """Закриває Jarvis у фоні й запускає інсталятор; той чекає, доки закриється й це вікно."""
    was_running = bool(launcher.running())
    if was_running:
        launcher.close_running()
    options = ["/update", f"/dir={folder}", *(["/run"] if was_running else [])]
    try:
        subprocess.Popen([str(setup), *options], cwd=setup.parent)
    except OSError as error:
        if was_running:
            launcher.restart(config)
        raise UpdateError(f"Не вдалося запустити оновлення: {error}") from error
