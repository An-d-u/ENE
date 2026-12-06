"""생활 기록 테스트에서 쓰는 합성 시간 구간과 수동 작업자."""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from src.ai.response_protocol import OneShotTokenUsage, ResponseStatus
from src.core.bridge_workers import LifeRecordWorkerResult


SEOUL = ZoneInfo("Asia/Seoul")
START = datetime(2099, 8, 6, 23, 0, tzinfo=SEOUL)
END = datetime(2099, 8, 7, 10, 0, tzinfo=SEOUL)


class Signal:
    """연결된 순서로 동기 전달하며 필요하면 다른 신호와 함께 순서를 기록한다."""

    def __init__(self, events=None, name=""):
        self.callbacks = []
        self.emitted = []
        self.events = events
        self.name = name

    def connect(self, callback):
        self.callbacks.append(callback)

    def emit(self, *args):
        self.emitted.append(args)
        if self.events is not None:
            self.events.append((self.name, *args))
        for callback in tuple(self.callbacks):
            callback(*args)


class LifeWorker:
    instances = []

    def __init__(self, llm_client, request):
        self.llm_client = llm_client
        self.request = request
        self.result_ready = Signal()
        self.error_occurred = Signal()
        self.finished = Signal()
        self.started = False
        self.interrupted = False
        self.instances.append(self)

    def start(self):
        self.started = True

    def requestInterruption(self):
        self.interrupted = True

    def isInterruptionRequested(self):
        return self.interrupted


def valid_output(*, start=START, end=END, activity="가상 정원에서 조용히 시간을 보냈다."):
    entry = {
        "started_at": start.isoformat(),
        "ended_at": end.isoformat(),
        "place": "가상 정원",
        "activity": activity,
    }
    return json.dumps({
        "entries": [entry],
        "ending_state": {"place": "가상 정원", "summary": "정원의 의자에 앉아 있었다."},
    }, ensure_ascii=False)


def worker_result(
    operation_id, output=None, *, usage=(1, 1, 2), status=ResponseStatus.COMPLETE,
    error_code=None, attempt_count=1,
):
    return LifeRecordWorkerResult(
        operation_id=operation_id, output=output, status=status,
        token_usage=OneShotTokenUsage(*usage), attempt_count=attempt_count,
        error_code=error_code,
    )
