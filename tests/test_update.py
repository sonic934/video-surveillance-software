from pathlib import Path

from nvr.update import (
    file_sha256,
    installer_command,
    is_newer,
    parse_release,
    parse_sha256_text,
    parse_version,
)


def test_semver_compare():
    assert parse_version("v1.2.3") == (1, 2, 3)
    assert parse_version("1.0.0") == (1, 0, 0)
    assert is_newer("1.0.1", "1.0.0")
    assert is_newer("v2.0.0", "1.9.9")
    assert not is_newer("1.0.0", "1.0.0")
    assert not is_newer("1.0.0", "1.0.1")
    assert not is_newer("nightly", "1.0.0")


def test_parse_release_finds_setup_and_sha():
    release = parse_release(
        {
            "tag_name": "v1.2.0",
            "body": "Исправления",
            "html_url": "https://github.com/sonic934/video-surveillance-software/releases/tag/v1.2.0",
            "assets": [
                {
                    "name": "OnvifNvr-Setup-1.2.0.exe",
                    "browser_download_url": "https://example.test/OnvifNvr-Setup-1.2.0.exe",
                },
                {
                    "name": "OnvifNvr-Setup-1.2.0.exe.sha256",
                    "browser_download_url": "https://example.test/OnvifNvr-Setup-1.2.0.exe.sha256",
                },
                {"name": "OnvifNvr.exe", "browser_download_url": "https://example.test/OnvifNvr.exe"},
            ],
        }
    )
    assert release.version == "1.2.0"
    assert release.asset_name == "OnvifNvr-Setup-1.2.0.exe"
    assert release.exe_url.endswith("OnvifNvr-Setup-1.2.0.exe")
    assert release.sha256_url.endswith(".sha256")
    assert "Исправления" in release.notes


def test_sha256_file_formats(tmp_path):
    digest = "a" * 64
    assert parse_sha256_text(digest) == digest
    assert parse_sha256_text(f"{digest}  OnvifNvr-Setup-1.0.3.exe\n") == digest
    sample = tmp_path / "OnvifNvr-Setup-1.0.3.exe"
    sample.write_bytes(b"nvr")
    assert len(file_sha256(sample)) == 64


def test_installer_waits_for_running_app_mutex():
    script = (Path(__file__).resolve().parents[1] / "installer" / "OnvifNvr.iss").read_text(encoding="utf-8")
    assert "AppMutex=Local\\OnvifNvr.SingleInstance" in script
    assert "CheckForMutexes('Local\\OnvifNvr.SingleInstance')" in script
    assert "function InitializeSetup()" in script
    run_line = next(line for line in script.splitlines() if line.startswith("Filename:") and "MyAppExeName" in line)
    assert "postinstall" in run_line
    assert "skipifsilent" in run_line.lower()
    assert "WAITPID" in script
    assert "NORELAUNCH" in script


def test_installer_command_is_silent_and_closes_app(tmp_path):
    setup = tmp_path / "Даниил" / "OnvifNvr-Setup-1.0.4.exe"
    log_path = tmp_path / "Даниил" / "setup-update.log"
    command = installer_command(setup, log_path, wait_pid=4242)
    assert command[0] == str(setup)
    assert "/VERYSILENT" in command
    assert "/SUPPRESSMSGBOXES" in command
    assert "/NORESTART" in command
    assert "/CLOSEAPPLICATIONS" in command
    assert "/NORELAUNCH=1" in command
    assert "/WAITPID=4242" in command
    assert f"/LOG={log_path}" in command
