"""Проверка и установка обновлений из GitHub Releases."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import requests
from urllib.parse import urlparse

from nvr import __version__
from nvr.paths import app_data_dir

log = logging.getLogger(__name__)

# Публичный репозиторий релизов. Токен не используется.
GITHUB_OWNER = "sonic934"
GITHUB_REPO = "video-surveillance-software"
SETUP_NAME_RE = re.compile(r"^OnvifNvr-Setup-\d+\.\d+\.\d+\.exe$", re.IGNORECASE)
INSTALL_ARGS = ("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS")

_API = "https://api.github.com/repos/{owner}/{repo}/releases/latest"
_SEMVER = re.compile(r"^[vV]?(\d+)\.(\d+)\.(\d+)")
_GITHUB_HOSTS = {
    "github.com",
    "api.github.com",
    "objects.githubusercontent.com",
    "github-releases.githubusercontent.com",
    "release-assets.githubusercontent.com",
}


def allowed_update_url(url: str) -> bool:
    parsed = urlparse(url or "")
    if parsed.scheme != "https" or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    if host in _GITHUB_HOSTS or host.endswith(".githubusercontent.com"):
        return True
    override = os.environ.get("ONVIFNVR_RELEASES_URL", "").strip()
    if not override:
        return False
    override_host = (urlparse(override).hostname or "").lower()
    return bool(override_host) and host == override_host


def require_update_url(url: str) -> str:
    if not allowed_update_url(url):
        raise ValueError("Адрес обновления должен быть HTTPS и вести на GitHub")
    return url


@dataclass
class ReleaseInfo:
    version: str
    tag: str
    notes: str
    exe_url: str
    sha256_url: str = ""
    html_url: str = ""
    asset_name: str = ""


def parse_version(text: str) -> tuple[int, int, int] | None:
    match = _SEMVER.match((text or "").strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def is_newer(remote: str, local: str = __version__) -> bool:
    remote_v = parse_version(remote)
    local_v = parse_version(local)
    if remote_v is None or local_v is None:
        return False
    return remote_v > local_v


def _headers() -> dict[str, str]:
    return {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"OnvifNvr/{__version__}",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def latest_release_url(owner: str = GITHUB_OWNER, repo: str = GITHUB_REPO) -> str:
    override = os.environ.get("ONVIFNVR_RELEASES_URL", "").strip()
    if override:
        log.info("Обновление: адрес списка релизов задан через ONVIFNVR_RELEASES_URL")
        return require_update_url(override)
    return _API.format(owner=owner, repo=repo)


def parse_release(payload: dict) -> ReleaseInfo:
    tag = str(payload.get("tag_name") or "")
    version = tag[1:] if tag[:1] in {"v", "V"} else tag
    assets = payload.get("assets") or []
    exe_url = ""
    sha_url = ""
    asset_name = ""
    expected_setup = f"OnvifNvr-Setup-{version or tag}.exe"
    sha_by_name: dict[str, str] = {}
    for asset in assets:
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        if name.lower().endswith(".sha256"):
            sha_by_name[name] = url
        if name == expected_setup or (not exe_url and SETUP_NAME_RE.match(name)):
            exe_url = url
            asset_name = name
    if asset_name:
        sha_url = sha_by_name.get(f"{asset_name}.sha256", "")
    if not exe_url:
        raise ValueError("В релизе нет установщика OnvifNvr-Setup")
    if not sha_url:
        raise ValueError("В релизе нет SHA-256 установщика")
    return ReleaseInfo(
        version=version or tag,
        tag=tag,
        notes=str(payload.get("body") or "").strip(),
        exe_url=exe_url,
        sha256_url=sha_url,
        html_url=str(payload.get("html_url") or ""),
        asset_name=asset_name,
    )


def fetch_latest_release(
    owner: str = GITHUB_OWNER,
    repo: str = GITHUB_REPO,
    timeout: float = 15.0,
) -> ReleaseInfo:
    response = requests.get(require_update_url(latest_release_url(owner, repo)), headers=_headers(), timeout=timeout)
    if response.status_code == 404:
        raise FileNotFoundError("Репозиторий или релиз GitHub не найден")
    response.raise_for_status()
    return parse_release(response.json())


def parse_sha256_text(text: str) -> str:
    for line in text.splitlines():
        token = line.strip().split()[0] if line.strip() else ""
        if re.fullmatch(r"[0-9a-fA-F]{64}", token):
            return token.lower()
    raise ValueError("В файле контрольной суммы нет SHA-256")


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def update_staging_path(asset_name: str = "OnvifNvr-Setup.exe") -> Path:
    """Куда класть скачанный установщик. Каталог данных пользователя, путь может быть с кириллицей."""
    folder = app_data_dir() / "updates"
    folder.mkdir(parents=True, exist_ok=True)
    safe_name = Path(asset_name).name or "OnvifNvr-Setup.exe"
    dest = folder / safe_name
    meipass = getattr(sys, "_MEIPASS", "")
    log.info(
        "Обновление: staging=%s executable=%s meipass=%s temp=%s",
        dest,
        sys.executable,
        meipass or "-",
        tempfile.gettempdir(),
    )
    if meipass:
        try:
            dest.resolve().relative_to(Path(meipass).resolve())
        except ValueError:
            pass
        else:
            raise RuntimeError("Загрузка обновления попала во временную папку распаковки")
    return dest


def clear_mark_of_the_web(path: Path) -> None:
    """Снимает Zone.Identifier, иначе Windows может не запустить скачанный exe."""
    if sys.platform != "win32":
        return
    import ctypes

    stream = f"{path}:Zone.Identifier"
    removed = bool(ctypes.windll.kernel32.DeleteFileW(stream))
    log.info("Обновление: Mark-of-the-Web для %s: %s", path, "снят" if removed else "не найден")


def download_file(
    url: str,
    dest: Path,
    progress: Callable[[int, int], None] | None = None,
    timeout: float = 30.0,
) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    url = require_update_url(url)
    log.info("Обновление: загрузка %s -> %s", url, dest)
    with requests.get(url, headers=_headers(), stream=True, timeout=timeout) as response:
        response.raise_for_status()
        require_update_url(response.url)
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        with dest.open("wb") as handle:
            for chunk in response.iter_content(chunk_size=1024 * 256):
                if not chunk:
                    continue
                handle.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    log.info("Обновление: загружено %s байт в %s", dest.stat().st_size if dest.exists() else 0, dest)
    clear_mark_of_the_web(dest)


def verify_download(path: Path, sha_url: str) -> None:
    if not sha_url:
        raise ValueError("Нет адреса файла SHA-256")
    response = requests.get(require_update_url(sha_url), headers=_headers(), timeout=15)
    response.raise_for_status()
    require_update_url(response.url)
    expected = parse_sha256_text(response.text)
    actual = file_sha256(path)
    log.info("Обновление: SHA-256 файла %s, ожидалось %s", actual, expected)
    if actual != expected:
        raise ValueError("Контрольная сумма загруженного файла не совпала")


def current_executable() -> Path:
    """Путь к запущенному exe. Для onefile это сам OnvifNvr.exe, не каталог _MEI."""
    exe = Path(sys.executable).resolve()
    meipass = getattr(sys, "_MEIPASS", "")
    log.info("Обновление: текущий exe=%s meipass=%s pid=%s ppid=%s", exe, meipass or "-", os.getpid(), os.getppid())
    if meipass:
        try:
            exe.relative_to(Path(meipass).resolve())
        except ValueError:
            return exe
        log.warning("sys.executable указывает внутрь _MEIPASS, беру argv0")
        argv0 = Path(sys.argv[0]).resolve()
        if argv0.exists():
            return argv0
    return exe


def installer_command(setup_path: Path, log_path: Path | None = None, wait_pid: int | None = None) -> list[str]:
    command = [str(setup_path), *INSTALL_ARGS, "/NORELAUNCH=1"]
    if wait_pid:
        command.append(f"/WAITPID={int(wait_pid)}")
    if log_path is not None:
        command.append(f"/LOG={log_path}")
    return command


def relaunch_command(executable: Path, wait_pid: int, installer_pid: int) -> list[str]:
    """Один перезапуск после выхода старого процесса и установщика."""
    return [
        str(executable),
        "--relaunch-after",
        str(int(wait_pid)),
        str(int(installer_pid)),
    ]


def launch_installer(setup_path: Path) -> list[str]:
    """Запускает установщик и один отложенный перезапуск. Сам установщик программу не открывает."""
    setup_path = Path(setup_path)
    log.info("Обновление: установщик %s", setup_path)
    if not setup_path.is_file() or setup_path.stat().st_size <= 0:
        raise FileNotFoundError(f"Нет скачанного установщика: {setup_path}")
    clear_mark_of_the_web(setup_path)
    log_path = app_data_dir() / "logs" / "setup-update.log"
    wait_pid = os.getpid()
    command = installer_command(setup_path, log_path, wait_pid=wait_pid)
    log.info("Обновление: запуск %s", " ".join(command))
    kwargs: dict = {
        "cwd": str(setup_path.parent),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if sys.platform == "win32":
        from nvr.winproc import hidden_kwargs

        kwargs.update(hidden_kwargs())
    installer = subprocess.Popen(command, **kwargs)
    _start_relaunch_waiter(wait_pid, installer.pid, current_executable(), kwargs)
    log.info("Обновление: установщик запущен, журнал установки %s", log_path)
    return command


def _start_relaunch_waiter(wait_pid: int, installer_pid: int, executable: Path, kwargs: dict) -> None:
    """Ждёт в отдельном процессе, который не держит OnvifNvr.exe, и запускает программу один раз."""
    script = app_data_dir() / "updates" / "relaunch-after-update.ps1"
    script.parent.mkdir(parents=True, exist_ok=True)
    exe = str(executable).replace("'", "''")
    script.write_text(
        "\n".join(
            [
                f"$deadline = (Get-Date).AddSeconds(180)",
                f"while ((Get-Date) -lt $deadline -and (Get-Process -Id {int(wait_pid)} -ErrorAction SilentlyContinue)) {{ Start-Sleep -Milliseconds 200 }}",
                f"while ((Get-Date) -lt $deadline -and (Get-Process -Id {int(installer_pid)} -ErrorAction SilentlyContinue)) {{ Start-Sleep -Milliseconds 200 }}",
                f"if (-not (Get-Process -Id {int(wait_pid)} -ErrorAction SilentlyContinue) -and -not (Get-Process -Id {int(installer_pid)} -ErrorAction SilentlyContinue)) {{",
                f"  Start-Process -FilePath '{exe}'",
                "}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    log.info("Обновление: один перезапуск после выхода pid=%s и установщика pid=%s", wait_pid, installer_pid)
    subprocess.Popen(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-WindowStyle",
            "Hidden",
            "-File",
            str(script),
        ],
        **kwargs,
    )


def wait_and_relaunch(wait_pid: int, installer_pid: int, timeout: float = 180.0) -> int:
    """Ждёт выход старой программы и установщика, затем запускает новую версию один раз."""
    deadline = time.time() + timeout
    for pid in (int(wait_pid), int(installer_pid)):
        while time.time() < deadline and _pid_running(pid):
            time.sleep(0.2)
    if _pid_running(wait_pid) or _pid_running(installer_pid):
        log.error("Обновление: старый процесс или установщик не завершились, перезапуск отменён")
        return 1
    exe = current_executable()
    log.info("Обновление: запуск %s", exe)
    kwargs: dict = {
        "cwd": str(exe.parent),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if sys.platform == "win32":
        from nvr.winproc import hidden_kwargs

        kwargs.update(hidden_kwargs())
    subprocess.Popen([str(exe)], **kwargs)
    return 0


def _pid_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel32.CloseHandle(handle)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def cleanup_replaced_executable() -> None:
    """Удаляет OnvifNvr.exe.old, оставшийся после обновления."""
    if not getattr(sys, "frozen", False):
        return
    target = Path(sys.executable)
    candidates = [target.with_name(target.name + ".old"), *target.parent.glob(target.name + ".*.old")]
    for old in candidates:
        if not old.exists() or old == target:
            continue
        removed = False
        for attempt in range(12):
            try:
                old.unlink()
                log.info("Обновление: удалён файл предыдущей версии %s", old)
                removed = True
                break
            except OSError as exc:
                log.info("Обновление: %s пока занят (%s), попытка %s", old, exc, attempt + 1)
                time.sleep(0.25)
        if not removed:
            log.warning("Обновление: файл предыдущей версии оставлен: %s", old)


def can_self_update() -> bool:
    return bool(getattr(sys, "frozen", False)) and sys.platform == "win32"
