import json
import os
import subprocess
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from nvr.archive.catalog import list_recordings
from nvr.config import load_settings, save_settings
from nvr.models import Camera, RecordingSettings
from nvr.onvif.client import OnvifClient, align_url_host, inject_rtsp_credentials
from nvr.onvif.parse import parse_profiles
from nvr.recorder.ffmpeg import find_ffmpeg
from nvr.recorder.recorder import RecordJob, RecordTarget, RecorderService
from nvr.winproc import hidden_kwargs
from tests.mock_onvif import MockOnvifServer

FIX = Path(__file__).parent / "fixtures"


def test_align_url_host_rewrites_camera_lan_address():
    rewritten = align_url_host("http://192.168.1.64/onvif/media_service", "127.0.0.1", 8080, rewrite_port=True)
    assert rewritten == "http://127.0.0.1:8080/onvif/media_service"
    same = align_url_host("rtsp://192.168.1.64:554/Streaming/Channels/101", "10.0.0.8")
    assert same == "rtsp://10.0.0.8:554/Streaming/Channels/101"


def test_inject_credentials_keeps_ipv6_brackets():
    uri = inject_rtsp_credentials("rtsp://[fe80::1]:554/stream", "admin", "p@ss")
    assert uri.startswith("rtsp://admin:")
    assert "[fe80::1]:554/stream" in uri


def test_parse_media2_profiles_reads_encoder_resolution():
    xml = """<?xml version="1.0"?>
    <s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">
      <s:Body>
        <tr2:GetProfilesResponse xmlns:tr2="http://www.onvif.org/ver20/media/wsdl"
                                 xmlns:tt="http://www.onvif.org/ver10/schema">
          <tr2:Profiles token="P1">
            <tr2:Name>Main</tr2:Name>
            <tr2:Configurations>
              <tr2:VideoEncoder token="VE1">
                <tt:Encoding>H264</tt:Encoding>
                <tt:Resolution><tt:Width>1920</tt:Width><tt:Height>1080</tt:Height></tt:Resolution>
              </tr2:VideoEncoder>
            </tr2:Configurations>
          </tr2:Profiles>
        </tr2:GetProfilesResponse>
      </s:Body>
    </s:Envelope>
    """
    profiles = parse_profiles(xml)
    assert len(profiles) == 1
    assert profiles[0].token == "P1"
    assert profiles[0].width == 1920
    assert profiles[0].height == 1080
    assert profiles[0].encoding == "H264"


class _LanXAddrHandler(BaseHTTPRequestHandler):
    empty_ptz = False

    def log_message(self, format, *args):  # noqa: A003
        return

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length).decode("utf-8", errors="replace")
        if "GetDeviceInformation" in body:
            payload = (FIX / "device_info.xml").read_bytes()
        elif "GetCapabilities" in body:
            payload = (FIX / "capabilities.xml").read_bytes()
        elif "GetProfiles" in body:
            payload = (FIX / "profiles.xml").read_bytes()
        elif "GetStreamUri" in body:
            payload = (FIX / "stream_uri.xml").read_bytes()
        elif "GetSnapshotUri" in body:
            payload = (FIX / "snapshot_uri.xml").read_bytes()
        elif "GetPresets" in body:
            payload = (FIX / "presets.xml").read_bytes()
        elif "GetNodes" in body:
            if self.empty_ptz:
                payload = (
                    b'<?xml version="1.0"?><s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
                    b"<s:Body><tptz:GetNodesResponse xmlns:tptz=\"http://www.onvif.org/ver20/ptz/wsdl\">"
                    b"</tptz:GetNodesResponse></s:Body></s:Envelope>"
                )
            else:
                payload = (
                    b'<?xml version="1.0"?><s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
                    b'<s:Body><tptz:GetNodesResponse xmlns:tptz="http://www.onvif.org/ver20/ptz/wsdl">'
                    b'<tptz:PTZNode token="Node1"/></tptz:GetNodesResponse></s:Body></s:Envelope>'
                )
        else:
            payload = (
                b'<?xml version="1.0"?><s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
                b"<s:Body><s:Fault><s:Reason><s:Text>Unknown</s:Text></s:Reason></s:Fault></s:Body></s:Envelope>"
            )
        self.send_response(200)
        self.send_header("Content-Type", "application/soap+xml; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def _start_lan_server(empty_ptz: bool = False):
    handler = type("Handler", (_LanXAddrHandler,), {"empty_ptz": empty_ptz})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd


def test_connect_rewrites_unreachable_xaddr_and_rtsp_host():
    httpd = _start_lan_server()
    try:
        port = int(httpd.server_address[1])
        client = OnvifClient("127.0.0.1", port, "admin", "secret", timeout=2.0)
        info = client.connect()
        assert info.model == "DS-2CD2347"
        assert client.media_url.startswith(f"http://127.0.0.1:{port}/")
        camera = Camera(host="127.0.0.1", port=port, username="admin", password="secret")
        client.apply_to_camera(camera)
        assert "127.0.0.1" in camera.main_rtsp
        assert "192.168.1.64" not in camera.main_rtsp
        assert camera.ptz_supported
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_ptz_unavailable_when_get_nodes_returns_empty():
    httpd = _start_lan_server(empty_ptz=True)
    try:
        port = int(httpd.server_address[1])
        client = OnvifClient("127.0.0.1", port, "admin", "secret", timeout=2.0)
        client.connect()
        assert client.ptz_available() is False
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_failed_password_decrypt_is_preserved_on_save(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps(
            {
                "cameras": [{"id": "c1", "name": "Cam", "host": "1.1.1.1", "password": "dpapi:AAAA"}],
                "layout": 4,
                "recording": {},
                "snapshot_path": "x",
            }
        ),
        encoding="utf-8",
    )
    loaded = load_settings(path)
    assert loaded.cameras[0].password == ""
    save_settings(loaded, path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["cameras"][0]["password"] == "dpapi:AAAA"


def test_corrupt_camera_port_does_not_crash_settings(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"cameras": [{"name": "x", "port": "bad", "host": "10.0.0.2"}], "layout": "nope"}), encoding="utf-8")
    loaded = load_settings(path)
    assert loaded.layout == 4
    assert loaded.cameras[0].port == 80


def test_catalog_camera_id_is_not_matched_by_substring(tmp_path):
    folder = tmp_path / "xxabc123yy_zzzzzz" / "2026-12-29"
    folder.mkdir(parents=True)
    (folder / "zzzzzz_20261229_101500.mkv").write_bytes(b"video")
    items = list_recordings(tmp_path, camera_id="abc123")
    assert items == []


def test_archive_search_closes_previous_players(tmp_path):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from nvr.ui.playback_widget import PlaybackWidget

    app = QApplication.instance() or QApplication([])
    folder = tmp_path / "Cam_abc123" / "2026-12-29"
    folder.mkdir(parents=True)
    path = folder / "abc123_20261229_101500.mkv"
    subprocess.run(
        [
            find_ffmpeg(),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=160x120:rate=10",
            "-t",
            "2",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        **hidden_kwargs(),
    )
    widget = PlaybackWidget()
    camera = Camera(id="abc123", name="Cam")
    widget.set_context([camera], str(tmp_path))
    first = widget.players[0]
    assert first.container is not None or first.capture is not None
    widget.search()
    assert first.container is None and first.capture is None
    widget.stop()
    widget.deleteLater()
    app.processEvents()


def test_motion_recording_restarts_during_post_window(tmp_path):
    camera = Camera(id="cam1", name="Cam", main_rtsp=str(tmp_path / "missing.mkv"), recording_mode="motion")
    settings = RecordingSettings(mode="motion", storage_path=str(tmp_path), segment_minutes=1)
    target = RecordTarget(
        key=camera.id,
        camera_id=camera.id,
        channel_index=None,
        name=camera.name,
        url=camera.main_rtsp,
        crop=None,
        encode=False,
        mode="motion",
    )
    job = RecordJob(camera, settings, target)
    job.motion_until = time.time() + 10
    started = {"n": 0}

    def fake_start():
        started["n"] += 1
        job.recording = True

    job.start = fake_start  # type: ignore[method-assign]
    job.poll()
    assert started["n"] == 1


def test_recorder_service_sync_does_not_block_on_ffmpeg_start(tmp_path):
    camera = Camera(id="cam1", name="Cam", main_rtsp="rtsp://127.0.0.1/stream", recording_mode="continuous")
    settings = RecordingSettings(mode="continuous", storage_path=str(tmp_path), segment_minutes=1)
    service = RecorderService(settings)
    started = time.time()
    service.sync([camera], settings)
    elapsed = time.time() - started
    assert elapsed < 0.5
    assert "cam1" in service.jobs
    assert service.jobs["cam1"]._want_recording is True
    service.shutdown(wait_s=0.2)


def test_mock_client_still_connects_after_rewrite():
    server = MockOnvifServer().start()
    try:
        client = OnvifClient("127.0.0.1", server.port, "admin", "secret")
        client.connect()
        assert client.profiles
        assert client.ptz_available()
    finally:
        server.stop()
