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


def test_camera_audio_defaults_on():
    camera = Camera(split_mode=SPLIT_TOP_BOTTOM)
    assert camera.record_audio is True
    saved = Camera.from_dict({"record_audio": False})
    assert saved.record_audio is False
    assert "нет звука" in AudioInfo(False).label()
