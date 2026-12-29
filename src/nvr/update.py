"""Проверка и установка обновлений из GitHub Releases."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import requests

from nvr import __version__

log = logging.getLogger(__name__)

# Публичный репозиторий релизов. Токен не используется.
GITHUB_OWNER = "sonic934"
GITHUB_REPO = "video-surveillance-software"
ASSET_NAME = "OnvifNvr.exe"
SHA_ASSET_NAMES = ("OnvifNvr.exe.sha256", "OnvifNvr.exe.sha256.txt")

_API = "https://api.github.com/repos/{owner}/{repo}/releases/latest"
_SEMVER = re.compile(r"^[vV]?(\d+)\.(\d+)\.(\d+)")


@dataclass
class ReleaseInfo:
    version: str
    tag: str
    notes: str
    exe_url: str
    sha256_url: str = ""
    html_url: str = ""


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
    return _API.format(owner=owner, repo=repo)


def parse_release(payload: dict) -> ReleaseInfo:
    tag = str(payload.get("tag_name") or "")
    version = tag[1:] if tag[:1] in {"v", "V"} else tag
    assets = payload.get("assets") or []
    exe_url = ""
    sha_url = ""
    for asset in assets:
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        if name == ASSET_NAME:
            exe_url = url
        elif name in SHA_ASSET_NAMES or name.endswith(".sha256"):
            sha_url = url
    if not exe_url:
        raise ValueError("В релизе нет файла OnvifNvr.exe")
    return ReleaseInfo(
        version=version or tag,
        tag=tag,
        notes=str(payload.get("body") or "").strip(),
        exe_url=exe_url,
        sha256_url=sha_url,
        html_url=str(payload.get("html_url") or ""),
    )


def fetch_latest_release(
    owner: str = GITHUB_OWNER,
    repo: str = GITHUB_REPO,
    timeout: float = 15.0,
) -> ReleaseInfo:
    response = requests.get(latest_release_url(owner, repo), headers=_headers(), timeout=timeout)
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


def download_file(
    url: str,
    dest: Path,
    progress: Callable[[int, int], None] | None = None,
    timeout: float = 30.0,
) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with requests.get(url, headers=_headers(), stream=True, timeout=timeout) as response:
        response.raise_for_status()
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


def verify_download(path: Path, sha_url: str) -> None:
    if not sha_url:
        return
    response = requests.get(sha_url, headers=_headers(), timeout=15)
    response.raise_for_status()
    expected = parse_sha256_text(response.text)
    actual = file_sha256(path)
    if actual != expected:
        raise ValueError("Контрольная сумма загруженного файла не совпала")


def current_executable() -> Path:
    return Path(sys.executable).resolve()


def write_replace_script(target: Path, new_file: Path, pid: int, script_path: Path) -> Path:
    """Команда ждёт выхода процесса, подменяет exe и запускает новую версию."""
    target_s = str(target)
    new_s = str(new_file)
    script = "\r\n".join(
        [
            "@echo off",
            "setlocal",
            f'set "TARGET={target_s}"',
            f'set "NEW={new_s}"',
            f"set \"PID={int(pid)}\"",
            ":wait",
            'tasklist /FI "PID eq %PID%" | find "%PID%" >nul',
            "if not errorlevel 1 (",
            "  timeout /t 1 /nobreak >nul",
            "  goto wait",
            ")",
            'move /y "%NEW%" "%TARGET%" >nul',
            'start "" "%TARGET%"',
            'del "%~f0"',
            "",
        ]
    )
    script_path.write_text(script, encoding="utf-8")
    return script_path


def launch_replacer(new_file: Path, target: Path | None = None) -> Path:
    target = target or current_executable()
    script = Path(tempfile.gettempdir()) / f"onvifnvr-update-{os.getpid()}.cmd"
    write_replace_script(target, new_file, os.getpid(), script)
    from nvr.winproc import hidden_kwargs

    subprocess.Popen(
        ["cmd.exe", "/c", str(script)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        **hidden_kwargs(),
    )
    return script


def can_self_update() -> bool:
    return bool(getattr(sys, "frozen", False)) and sys.platform == "win32"
