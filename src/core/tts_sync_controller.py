from __future__ import annotations

from src.ai.viseme_stream_analyzer import VisemeFrame


class TTSSyncController:
    """TTS 시작 게이트와 viseme 적용 시점을 관리한다."""

    def __init__(self, min_buffer_ms: int = 80, max_buffer_ms: int = 120):
        self.min_buffer_ms = max(0, int(min_buffer_ms))
        self.max_buffer_ms = max(self.min_buffer_ms, int(max_buffer_ms))
        self.buffered_audio_ms = 0
        self.started_at_ms: int | None = None
        self.viseme_ready_through = 0.0
        self.played_until = 0.0
        self._future_visemes: list[VisemeFrame] = []

    def push_audio(self, duration_ms: int, pcm_bytes: bytes) -> None:
        if pcm_bytes:
            self.buffered_audio_ms += max(0, int(duration_ms))

    def mark_viseme_ready_through(self, timestamp_sec: float) -> None:
        self.viseme_ready_through = max(self.viseme_ready_through, float(timestamp_sec))

    @property
    def started(self) -> bool:
        return self.started_at_ms is not None

    def should_start(self, now_ms: int, *, require_viseme: bool = True) -> bool:
        if self.started:
            return False
        if (
            int(now_ms) >= self.min_buffer_ms
            and self.buffered_audio_ms >= self.min_buffer_ms
            and (not require_viseme or self.viseme_ready_through >= self.min_buffer_ms / 1000.0)
        ):
            return True
        return int(now_ms) >= self.max_buffer_ms

    def should_use_rms_fallback(self, now_ms: int, *, require_viseme: bool = True) -> bool:
        return int(now_ms) >= self.max_buffer_ms and (
            not require_viseme or self.viseme_ready_through < self.min_buffer_ms / 1000.0
        )

    def mark_started(self, at_ms: int) -> None:
        self.started_at_ms = int(at_ms)

    def record_played_until(self, timestamp_sec: float) -> None:
        self.played_until = max(self.played_until, float(timestamp_sec))

    def push_viseme_frames(self, frames: list[VisemeFrame]) -> None:
        for frame in frames:
            if float(frame.timestamp) > self.played_until:
                self._future_visemes.append(frame)

    def take_viseme_at(self, timestamp_sec: float) -> VisemeFrame | None:
        """재생 시각에 도달한 마지막 입 모양을 꺼내고 이후 프레임은 보관한다."""
        cutoff = float(timestamp_sec) + 0.001
        matched = None
        future = []
        for frame in self._future_visemes:
            if frame.timestamp <= cutoff:
                matched = frame
            else:
                future.append(frame)
        self._future_visemes = future
        return matched
