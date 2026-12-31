import subprocess
from pathlib import Path

from nvr.audio import AudioInfo, audio_encode_args, probe_audio
from nvr.models import SPLIT_TOP_BOTTOM, Camera, CropRect
from nvr.recorder.ffmpeg import build_channel_record_command, build_record_command, find_ffmpeg


def test_g711_is_transcoded_and_aac_is_copied():
    assert audio_encode_args(None) == ["-an"]
    assert audio_encode_args("aac")[-2:] == ["-c:a", "copy"]
    alaw = audio_encode_args("pcm_alaw")
    assert "aac" in alaw
    assert "pcm_alaw" not in alaw


def test_channel_record_keeps_audio_when_codec_known():
    crop = CropRect(0, 0, 1, 0.5)
    silent = build_channel_record_command("ffmpeg", "rtsp://cam/main", "out.mkv", 600, crop, "libx264", "mkv")
    voiced = build_channel_record_command(
        "ffmpeg", "rtsp://cam/main", "out.mkv", 600, crop, "libx264", "mkv", audio_codec="pcm_mulaw"
    )
    assert "-an" in silent
    assert "-an" not in voiced
    assert "aac" in voiced
    whole = build_record_command("ffmpeg", "rtsp://cam/main", "out.mkv", 600, "mkv", audio_codec="aac")
    assert "-c:a" in whole and "copy" in whole


def test_probe_finds_audio_in_file(tmp_path):
    path = tmp_path / "tone.mkv"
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
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=800:sample_rate=16000",
            "-t",
            "1",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
    )
    info = probe_audio(str(path))
    assert info.present
    assert info.codec == "aac"
    silent = tmp_path / "silent.mkv"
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
            "1",
            "-c:v",
            "libx264",
            "-an",
            str(silent),
        ],
        check=True,
    )
    missing = probe_audio(str(silent))
    assert not missing.present
    assert "нет звука" in missing.label()


def test_separate_audio_url_is_second_ffmpeg_input():
    command = build_record_command(
        "ffmpeg",
        "rtsp://cam/live/ch00_0",
        "out.mkv",
        600,
        "mkv",
        audio_codec="pcm_alaw",
        audio_url="rtsp://cam/live/ch00_1",
    )
    assert command.count("-i") == 2
    assert "rtsp://cam/live/ch00_1" in command
    assert "1:a:0" in command


def test_probe_timeout_is_not_reported_as_missing_audio(monkeypatch):
    def boom(*_args, **_kwargs):
        raise subprocess.TimeoutExpired(cmd="ffmpeg", timeout=1)

    monkeypatch.setattr("nvr.audio.subprocess.run", boom)
    monkeypatch.setattr("nvr.audio.find_ffmpeg", lambda: "ffmpeg")
    from nvr.audio import clear_audio_cache

    clear_audio_cache()
    info = probe_audio("rtsp://cam/live/ch00_0", timeout=1)
    assert info.timed_out
    assert not info.present
    assert "нет звука" not in info.label()


def test_v380_variants_include_main_sub_and_audio_query():
    from nvr.audio import audio_url_variants

    camera = Camera(host="10.0.0.8", main_rtsp="rtsp://10.0.0.8/live/ch00_0", sub_rtsp="rtsp://10.0.0.8/live/ch00_1")
    urls = audio_url_variants(camera)
    assert "rtsp://10.0.0.8/live/ch00_0" in urls
    assert "rtsp://10.0.0.8/live/ch00_1" in urls
    assert any(item.endswith("ch01_0") or "/live/ch01_0" in item for item in urls)
    assert any("audio=1" in item for item in urls)
    assert any("/live/av0" in item for item in urls)
    assert any("/tcp/av0_0" in item for item in urls)
    assert any(item.endswith("/live/ch00_1") or "/live/ch00_1?" in item for item in urls)


def test_v380_native_port_message_does_not_claim_rtsp_audio():
    text = AudioInfo(False, native_audio_port=True).label()
    assert "RTSP" in text
    assert "8800" in text
    assert "Record audio" in text
    assert "Звук есть" not in text


def test_camera_audio_defaults_on():
    camera = Camera(split_mode=SPLIT_TOP_BOTTOM)
    assert camera.record_audio is True
    saved = Camera.from_dict({"record_audio": False, "audio_from_sub": True})
    assert saved.record_audio is False
    assert saved.audio_from_sub is True
    assert "нет звука" in AudioInfo(False).label()
