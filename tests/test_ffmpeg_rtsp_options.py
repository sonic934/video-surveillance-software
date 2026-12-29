"""Команды записи не должны передавать опции, которых нет у установленного ffmpeg."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from nvr.models import SPLIT_TOP_BOTTOM, Camera
from nvr.recorder.ffmpeg import (
    build_channel_record_command,
    build_record_command,
    find_ffmpeg,
    rejected_rtsp_option,
    rtsp_demuxer_options,
    rtsp_input_args,
)
from nvr.winproc import hidden_kwargs


def _ffmpeg_under_test() -> str:
    override = os.environ.get("NVR_FFMPEG", "").strip()
    if override:
        return override
    return find_ffmpeg()


def _input_options(command: list[str]) -> list[str]:
    end = command.index("-i")
    return [item for item in command[1:end] if item.startswith("-")]


def test_rejected_option_is_parsed_from_ffmpeg_message():
    assert rejected_rtsp_option("Option rw_timeout not found.") == "rw_timeout"
    assert rejected_rtsp_option("Unrecognized option 'stimeout'.") == "stimeout"
    assert rejected_rtsp_option("Error opening input files: Option not found") is None


def test_record_commands_use_only_rtsp_options_from_this_ffmpeg():
    ffmpeg = _ffmpeg_under_test()
    supported = rtsp_demuxer_options(ffmpeg)
    assert supported, f"ffmpeg не вернул справку demuxer=rtsp: {ffmpeg}"
    crop = Camera(split_mode=SPLIT_TOP_BOTTOM).channels()[0].crop
    commands = [
        build_record_command(ffmpeg, "rtsp://127.0.0.1:1/none", "out_%Y%m%d_%H%M%S.mkv", 600, "mkv"),
        build_channel_record_command(
            ffmpeg,
            "rtsp://127.0.0.1:1/none",
            "out_ch0_%Y%m%d_%H%M%S.mkv",
            600,
            crop,
            "libx264",
            "mkv",
        ),
    ]
    for command in commands:
        assert command[0] == ffmpeg
        assert "-rw_timeout" not in command
        for option in _input_options(command):
            name = option.lstrip("-")
            if name in {"hide_banner", "loglevel", "fflags", "err_detect", "use_wallclock_as_timestamps"}:
                continue
            assert name in supported, f"{option} нет в справке RTSP у {ffmpeg}"
        result = subprocess.run(
            command[: command.index("-i") + 2] + ["-t", "0.2", "-f", "null", "-"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=12,
            check=False,
            **hidden_kwargs(),
        )
        err = (result.stderr or b"").decode("utf-8", errors="replace")
        assert "Option not found" not in err
        assert "Unrecognized option" not in err
        assert "rw_timeout" not in err


def test_rtsp_input_args_follow_demuxer_help():
    ffmpeg = _ffmpeg_under_test()
    supported = rtsp_demuxer_options(ffmpeg)
    args = rtsp_input_args(ffmpeg)
    assert args[:2] == ["-rtsp_transport", "tcp"]
    if "timeout" in supported:
        assert "-timeout" in args
        assert "-stimeout" not in args
    elif "stimeout" in supported:
        assert "-stimeout" in args
    assert "-rw_timeout" not in args


def test_packaged_ffmpeg_matches_when_present():
    packaged = Path("dist/OnvifNvr/_internal/ffmpeg.exe")
    if not packaged.exists():
        return
    supported = rtsp_demuxer_options(str(packaged.resolve()))
    assert "rtsp_transport" in supported
    assert "timeout" in supported or "stimeout" in supported
