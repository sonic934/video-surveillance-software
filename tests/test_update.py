from pathlib import Path

from nvr.update import (
    file_sha256,
    is_newer,
    parse_release,
    parse_sha256_text,
    parse_version,
    write_replace_script,
)


def test_semver_compare():
    assert parse_version("v1.2.3") == (1, 2, 3)
    assert parse_version("1.0.0") == (1, 0, 0)
    assert is_newer("1.0.1", "1.0.0")
    assert is_newer("v2.0.0", "1.9.9")
    assert not is_newer("1.0.0", "1.0.0")
    assert not is_newer("1.0.0", "1.0.1")
    assert not is_newer("nightly", "1.0.0")


def test_parse_release_finds_exe_and_sha():
    release = parse_release(
        {
            "tag_name": "v1.2.0",
            "body": "Исправления",
            "html_url": "https://github.com/sonic934/video-surveillance-software/releases/tag/v1.2.0",
            "assets": [
                {"name": "OnvifNvr.exe", "browser_download_url": "https://example.test/OnvifNvr.exe"},
                {"name": "OnvifNvr.exe.sha256", "browser_download_url": "https://example.test/OnvifNvr.exe.sha256"},
            ],
        }
    )
    assert release.version == "1.2.0"
    assert release.exe_url.endswith("OnvifNvr.exe")
    assert release.sha256_url.endswith(".sha256")
    assert "Исправления" in release.notes


def test_sha256_file_formats(tmp_path):
    digest = "a" * 64
    assert parse_sha256_text(digest) == digest
    assert parse_sha256_text(f"{digest}  OnvifNvr.exe\n") == digest
    sample = tmp_path / "OnvifNvr.exe"
    sample.write_bytes(b"nvr")
    assert len(file_sha256(sample)) == 64


def test_replace_script_waits_and_restarts(tmp_path):
    script = tmp_path / "update.cmd"
    write_replace_script(Path(r"C:\Apps\OnvifNvr.exe"), Path(r"C:\Temp\OnvifNvr-update.exe"), 4321, script)
    text = script.read_text(encoding="utf-8")
    assert "PID=4321" in text
    assert "tasklist" in text
    assert r"C:\Apps\OnvifNvr.exe" in text
    assert "start" in text
