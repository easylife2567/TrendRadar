from __future__ import annotations

import pytest

from web_server.ai_runner import AiDailyLimitExceeded, AiRunner, prompt_hash
from web_server.errors import ApiError


class FakeClient:
    model = "fixture/model"

    def __init__(self, response="ok"):
        self.response = response
        self.messages = None

    def chat(self, messages):
        self.messages = messages
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def test_prompt_hash_is_stable():
    assert prompt_hash("hello") == prompt_hash("hello")
    assert prompt_hash("hello") != prompt_hash("world")


def test_runner_messages_json_and_status(tmp_path):
    runner = AiRunner(tmp_path, max_daily=3)
    client = FakeClient('{"answer": 1}')
    runner._load_client = lambda: client
    assert runner.run("prompt", "system", count_quota=False) == '{"answer": 1}'
    assert client.messages[0]["role"] == "system"
    assert runner.run_json("prompt", "return JSON", count_quota=False) == {"answer": 1}
    assert runner.model_name() == "fixture/model"
    assert runner.status()["remaining_today"] == 3


def test_runner_repairs_fenced_json(tmp_path):
    runner = AiRunner(tmp_path)
    assert runner._parse_output("```json\n{'value': 2,}\n```") == {"value": 2}
    with pytest.raises(ApiError):
        runner._parse_output("not-json-at-all")


def test_runner_quota_and_redacted_failure(tmp_path):
    runner = AiRunner(tmp_path, max_daily=1)
    runner._load_client = lambda: FakeClient("ok")
    assert runner.run("first") == "ok"
    with pytest.raises(AiDailyLimitExceeded):
        runner.run("second")

    failing = AiRunner(tmp_path)
    failing._load_client = lambda: FakeClient(RuntimeError("token=secret-value"))
    with pytest.raises(ApiError) as caught:
        failing.run("prompt", count_quota=False)
    assert "secret-value" not in caught.value.message
