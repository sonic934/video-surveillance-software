import time

from nvr.streams.decoder import StreamDecoder


class _StalledCapture:
    def read(self):
        return False, None

    def release(self):
        return None

    def set(self, *_args):
        return False

    def isOpened(self):
        return True


def test_stalled_live_decoder_survives_and_keeps_running():
    decoder = StreamDecoder("rtsp://camera/live", name="stall", reconnect_delay=0.05, stall_seconds=0.15)
    decoder._open = lambda: _StalledCapture()
    decoder.start()
    time.sleep(0.6)
    alive = decoder.is_alive()
    decoder.stop()
    assert alive


def test_gui_watchdog_dumps_after_stall(tmp_path):
    from nvr.gui_watchdog import GuiWatchdog

    path = tmp_path / "stall.log"
    handle = path.open("a", encoding="utf-8")
    watchdog = GuiWatchdog(stall_seconds=0.2)
    watchdog._fault_file = handle
    watchdog._beat = time.monotonic() - 1.0
    assert watchdog.dump_if_stalled()
    handle.close()
    text = path.read_text(encoding="utf-8")
    assert "GUI stall" in text
