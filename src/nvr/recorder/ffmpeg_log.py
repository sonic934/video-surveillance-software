"""Сворачивает повторяющиеся предупреждения декодера FFmpeg."""

from __future__ import annotations

_NOISE = (
    "error constructing the frame rps",
    "could not find ref with poc",
)


def is_decoder_join_noise(line: str) -> bool:
    """HEVC пишет это, пока декодер не дошёл до ключевого кадра после старта посередине GOP."""
    text = line.lower()
    return any(marker in text for marker in _NOISE)


class FfmpegStderrGate:
    """Первое предупреждение пишет сразу, повторы считает и отдаёт сводкой."""

    def __init__(self, summary_every: float = 30.0, lasting_after: float = 8.0) -> None:
        self.summary_every = summary_every
        self.lasting_after = lasting_after
        self._count = 0
        self._first = 0.0
        self._last_summary = 0.0
        self._lasting_logged = False

    def feed(self, line: str, now: float) -> list[tuple[str, str]]:
        if not is_decoder_join_noise(line):
            return [*self.flush(), ("warning", line)]
        if self._count == 0:
            self._count = 1
            self._first = now
            self._last_summary = now
            self._lasting_logged = False
            return [
                (
                    "warning",
                    f"{line} (декодер ждёт ключевой кадр после старта посередине GOP, повторы будут свёрнуты)",
                )
            ]
        self._count += 1
        messages: list[tuple[str, str]] = []
        if not self._lasting_logged and now - self._first >= self.lasting_after:
            self._lasting_logged = True
            self._last_summary = now
            messages.append(
                (
                    "warning",
                    f"HEVC всё ещё не собирает опорные кадры, повторов {self._count}. Это уже не только старт записи.",
                )
            )
        elif now - self._last_summary >= self.summary_every:
            self._last_summary = now
            messages.append(("warning", f"повтор предупреждений HEVC: {self._count}"))
        return messages

    def flush(self) -> list[tuple[str, str]]:
        if self._count > 1:
            message = f"предупреждений HEVC при ожидании ключевого кадра: {self._count}"
            self._reset()
            return [("info", message)]
        self._reset()
        return []

    def _reset(self) -> None:
        self._count = 0
        self._first = 0.0
        self._last_summary = 0.0
        self._lasting_logged = False
