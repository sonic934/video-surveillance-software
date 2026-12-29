from pathlib import Path

from nvr.onvif.parse import (
    choose_main_sub,
    parse_capabilities,
    parse_device_information,
    parse_presets,
    parse_probe_matches,
    parse_profiles,
    parse_snapshot_uri,
    parse_stream_uri,
)

FIX = Path(__file__).parent / "fixtures"


def test_device_information():
    info = parse_device_information((FIX / "device_info.xml").read_text(encoding="utf-8"))
    assert info.manufacturer == "Hikvision"
    assert info.model == "DS-2CD2347"
    assert info.serial == "DS123456"


def test_capabilities():
    caps = parse_capabilities((FIX / "capabilities.xml").read_text(encoding="utf-8"))
    assert caps["media"].endswith("/media_service")
    assert caps["ptz"].endswith("/ptz_service")


def test_profiles_and_main_sub():
    profiles = parse_profiles((FIX / "profiles.xml").read_text(encoding="utf-8"))
    assert len(profiles) == 2
    main, sub = choose_main_sub(profiles)
    assert main is not None and sub is not None
    assert main.token == "Profile_1"
    assert main.width == 1920
    assert sub.token == "Profile_2"


def test_stream_and_snapshot_uri():
    assert parse_stream_uri((FIX / "stream_uri.xml").read_bytes()).startswith("rtsp://")
    assert "snapshot" in parse_snapshot_uri((FIX / "snapshot_uri.xml").read_bytes())


def test_presets():
    presets = parse_presets((FIX / "presets.xml").read_text(encoding="utf-8"))
    assert [p.name for p in presets] == ["Двор", "Калитка"]
    assert presets[0].token == "1"


def test_probe_matches():
    devices = parse_probe_matches((FIX / "probe_match.xml").read_text(encoding="utf-8"))
    assert len(devices) == 1
    device = devices[0]
    assert device.host == "192.168.1.64"
    assert device.port == 80
    assert device.name == "DvorCam"
    assert device.hardware == "IPC-Dual"
