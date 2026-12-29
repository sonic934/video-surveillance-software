from nvr.models import Camera
from nvr.onvif.client import OnvifClient, inject_rtsp_credentials
from tests.mock_onvif import MockOnvifServer


def test_inject_credentials():
    uri = inject_rtsp_credentials("rtsp://192.168.1.64:554/stream", "admin", "p@ss")
    assert uri.startswith("rtsp://admin:")
    assert "192.168.1.64:554/stream" in uri


def test_client_against_mock_server():
    server = MockOnvifServer().start()
    try:
        client = OnvifClient("127.0.0.1", server.port, "admin", "secret")
        info = client.connect()
        assert info.manufacturer == "Hikvision"
        assert client.media_url.endswith("/onvif/media_service")
        assert len(client.profiles) == 2
        assert client.profiles[0].stream_uri.startswith("rtsp://")
        assert client.ptz_available()
        presets = client.get_presets()
        assert len(presets) == 2
        client.continuous_move(0.4, 0, 0)
        client.stop()
        client.goto_preset("1")
        camera = Camera(host="127.0.0.1", port=server.port, username="admin", password="secret")
        client.apply_to_camera(camera)
        assert camera.main_rtsp.startswith("rtsp://admin:")
        assert camera.ptz_supported
        assert camera.model == "DS-2CD2347"
    finally:
        server.stop()
