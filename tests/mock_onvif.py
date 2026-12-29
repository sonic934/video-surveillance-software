"""Локальный mock ONVIF HTTP-сервер для интеграционных тестов клиента."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

FIXTURES = Path(__file__).parent / "fixtures"


def _read(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


class OnvifHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A003
        return

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length).decode("utf-8", errors="replace")
        if "GetDeviceInformation" in body:
            payload = _read("device_info.xml")
        elif "GetCapabilities" in body:
            xml = _read("capabilities.xml").decode("utf-8")
            host = self.headers.get("Host") or "127.0.0.1"
            xml = xml.replace("http://192.168.1.64/onvif/device_service", f"http://{host}/onvif/device_service")
            xml = xml.replace("http://192.168.1.64/onvif/media_service", f"http://{host}/onvif/media_service")
            xml = xml.replace("http://192.168.1.64/onvif/ptz_service", f"http://{host}/onvif/ptz_service")
            payload = xml.encode("utf-8")
        elif "GetProfiles" in body:
            payload = _read("profiles.xml")
        elif "GetStreamUri" in body:
            payload = _read("stream_uri.xml")
        elif "GetSnapshotUri" in body:
            payload = _read("snapshot_uri.xml")
        elif "GetPresets" in body:
            payload = _read("presets.xml")
        elif "GetNodes" in body:
            payload = b"""<?xml version="1.0"?><s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body><tptz:GetNodesResponse xmlns:tptz="http://www.onvif.org/ver20/ptz/wsdl"><tptz:PTZNode token="Node1"/></tptz:GetNodesResponse></s:Body></s:Envelope>"""
        elif "ContinuousMove" in body or "Stop" in body or "GotoPreset" in body or "SetPreset" in body:
            payload = b"""<?xml version="1.0"?><s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body><ok/></s:Body></s:Envelope>"""
        else:
            payload = b"""<?xml version="1.0"?><s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body><s:Fault><s:Reason><s:Text>Unknown</s:Text></s:Reason></s:Fault></s:Body></s:Envelope>"""
        self.send_response(200)
        self.send_header("Content-Type", "application/soap+xml; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class MockOnvifServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 0) -> None:
        self.httpd = ThreadingHTTPServer((host, port), OnvifHandler)
        self.thread = Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def port(self) -> int:
        return int(self.httpd.server_address[1])

    def start(self) -> "MockOnvifServer":
        self.thread.start()
        return self

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
