import json
import logging

import pytest

from apps.scientific.app import worker
from apps.scientific.app.worker import process_raw_task


def test_process_raw_task_computes_summary():
    raw_payload = json.dumps(
        {
            "task_id": "task-001",
            "task_type": "summarize_measurements",
            "measurements": [1.0, 2.0, 3.0],
        }
    )

    result = process_raw_task(raw_payload)

    assert result.task_id == "task-001"
    assert result.count == 3
    assert result.minimum == 1.0
    assert result.maximum == 3.0
    assert result.mean == pytest.approx(2.0)


def test_process_raw_task_preserves_correlation_id():
    raw_payload = json.dumps(
        {
            "task_id": "task-correlation",
            "task_type": "summarize_measurements",
            "measurements": [1.0, 2.0],
            "correlation_id": "trace-worker-123",
        }
    )

    result = process_raw_task(raw_payload)

    assert result.correlation_id == "trace-worker-123"


def test_worker_stops_while_idle_and_processes_task_after_restart(
    monkeypatch, caplog
):
    class IdleRedis:
        def ping(self):
            return True

        def brpop(self, _key, timeout=0):
            worker._handle_shutdown_signal(15, None)

    class RestartedRedis:
        def __init__(self):
            self.messages = [
                (
                    worker.TASK_QUEUE,
                    json.dumps(
                        {
                            "task_id": "smoke-after-restart",
                            "task_type": "summarize_measurements",
                            "measurements": [1.0, 2.0, 3.0],
                        }
                    ),
                )
            ]

        def ping(self):
            return True

        def brpop(self, _key, timeout=0):
            if self.messages:
                return self.messages.pop()
            worker._handle_shutdown_signal(15, None)

    monkeypatch.setattr(worker, "_shutdown_requested", False)
    caplog.set_level(logging.INFO, logger="scientific-worker")

    worker.run_worker_loop(IdleRedis())

    assert worker._shutdown_requested is True
    assert "Tarea retirada de la cola" not in caplog.text

    monkeypatch.setattr(worker, "_shutdown_requested", False)
    worker.run_worker_loop(RestartedRedis())

    assert "Tarea retirada de la cola 'scientific:tasks'." in caplog.text
    assert "Tarea completada | task_id=smoke-after-restart" in caplog.text


@pytest.mark.parametrize(
    ("bad_payload", "expected_exc"),
    [
        ("not-json", ValueError),
        ("[]", TypeError),
        (
            json.dumps({"task_type": "summarize_measurements", "measurements": [1.0]}),
            ValueError,
        ),
        (
            json.dumps(
                {"task_id": "t1", "task_type": "unknown", "measurements": [1.0]}
            ),
            ValueError,
        ),
        (
            json.dumps(
                {
                    "task_id": "t1",
                    "task_type": "summarize_measurements",
                    "measurements": "not-a-list",
                }
            ),
            TypeError,
        ),
        (
            json.dumps(
                {
                    "task_id": "t1",
                    "task_type": "summarize_measurements",
                    "measurements": [],
                }
            ),
            ValueError,
        ),
        (
            json.dumps(
                {
                    "task_id": "t1",
                    "task_type": "summarize_measurements",
                    "measurements": [True],
                }
            ),
            TypeError,
        ),
    ],
)
def test_process_raw_task_rejects_invalid_payloads(
    bad_payload: str,
    expected_exc: type[Exception],
):
    with pytest.raises(expected_exc):
        process_raw_task(bad_payload)
