from nvr.config import load_settings, save_settings
from nvr.models import SPLIT_TOP_BOTTOM, STREAM_AUTO, STREAM_MAIN, STREAM_SUB, AppSettings, Camera
from nvr.streams.manager import CameraStream, channel_quality, needed_qualities
from nvr.sysinfo import process_ram_mb


def test_channel_quality_auto_and_explicit():
    assert channel_quality(STREAM_AUTO, enlarged=False) == STREAM_SUB
    assert channel_quality(STREAM_AUTO, enlarged=True) == STREAM_MAIN
    assert channel_quality(STREAM_MAIN, enlarged=False) == STREAM_MAIN
    assert channel_quality(STREAM_SUB, enlarged=True) == STREAM_SUB


def test_split_camera_opens_each_distinct_stream_once():
    camera = Camera(
        id="cam",
        name="Двор",
        split_mode=SPLIT_TOP_BOTTOM,
        channel_streams=[STREAM_SUB, STREAM_SUB],
        main_rtsp="rtsp://cam/main",
        sub_rtsp="rtsp://cam/sub",
    )
    visible = {"cam:0", "cam:1"}
    assert needed_qualities(camera, "", visible) == {STREAM_SUB}
    camera.channel_streams = [STREAM_SUB, STREAM_MAIN]
    assert needed_qualities(camera, "", visible) == {STREAM_SUB, STREAM_MAIN}
    camera.channel_streams = [STREAM_AUTO, STREAM_AUTO]
    assert needed_qualities(camera, "cam:1", {"cam:1"}) == {STREAM_MAIN}
    camera.channel_streams = [STREAM_MAIN, STREAM_MAIN]
    assert needed_qualities(camera, "", visible) == {STREAM_MAIN}


def test_same_url_is_one_decoder_slot():
    camera = Camera(main_rtsp="rtsp://cam/live", sub_rtsp="rtsp://cam/live")
    stream = CameraStream(camera)
    assert stream.url_for("main") == stream.url_for("sub")


def test_rename_and_stream_choice_persist(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    path = tmp_path / "settings.json"
    settings = AppSettings()
    camera = Camera(
        name="Двор",
        host="10.0.0.8",
        split_mode=SPLIT_TOP_BOTTOM,
        channel_names=["Крыльцо", "Двор низ"],
        channel_streams=[STREAM_SUB, STREAM_MAIN],
    )
    settings.cameras.append(camera)
    settings.show_tile_timestamp = False
    save_settings(settings, path)
    loaded = load_settings(path)
    saved = loaded.cameras[0]
    assert saved.name == "Двор"
    assert [channel.name for channel in saved.channels()] == ["Крыльцо", "Двор низ"]
    assert [channel.stream for channel in saved.channels()] == [STREAM_SUB, STREAM_MAIN]
    assert loaded.show_tile_timestamp is False


def test_process_ram_is_reported():
    assert process_ram_mb() > 1.0
