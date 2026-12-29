"""互动网课的进入、保存、刷新和重试，不调用模型。"""
import json
import uuid

import pytest
from fastapi.testclient import TestClient

import app
from talkingme import store


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    with TestClient(app.app) as test_client:
        yield test_client


def test_lesson_player_and_entry(client):
    home = client.get("/").text
    assert 'id="lesson-entry" href="/courses"' in home
    assert 'id="home-lesson"' in home
    assert 'href="/lesson">进入示范课</a>' in home
    response = client.get("/lesson")
    assert response.status_code == 200
    assert "const points = [58, 84, 100]" in response.text
    assert "lesson.mp4" in response.text
    assert "导出学习记录" in response.text
    assert 'id="back" href="/">返回平台首页</a>' in response.text


def test_lesson_answers_survive_retries_and_workbench_updates(client):
    attempt = str(uuid.uuid4())
    url = "/api/lesson/records/" + attempt
    first = {"first": {"count": 3, "reason": "double"}}
    assert client.put(url, json=first).status_code == 200
    complete = {
        **first,
        "retry": {"count": 2, "reason": "same_x"},
        "transfer": ["derivative", "stationary", "values"],
        "correction": "有两个不同的实根。",
        "why": "平方项给出的两个根是同一个数。",
    }
    assert client.put(url, json=complete).status_code == 200
    assert client.put(url, json=complete).status_code == 200
    assert client.put(url, json=first).status_code == 200
    assert client.put(url, json={"first": complete["retry"]}).status_code == 400
    second = str(uuid.uuid4())
    assert client.put("/api/lesson/records/" + second, json={
        "first": complete["retry"], "transfer": ["method"],
    }).status_code == 200
    assert "lesson_records" not in store.update(source_text="一个新课题")
    state = json.loads(store.state_file().read_text("utf-8"))
    assert state["lesson_records"][attempt]["answers"] == complete
    assert "retry" not in state["lesson_records"][second]["answers"]
    assert state["source_text"] == "一个新课题"
    assert "lesson_records" not in client.get("/api/state").json()
    assert client.get("/files/state.json").status_code == 404


@pytest.mark.parametrize("answers", [
    {},
    {"first": {"count": True, "reason": "double"}},
    {"first": {"count": 3, "reason": "double"}, "transfer": ["values"]},
    {"first": {"count": 2, "reason": "same_x"}, "retry": {"count": 2, "reason": "same_x"}},
    {"first": {"count": 2, "reason": "same_x"}, "transfer": ["values", "values"]},
    {"first": {"count": 2, "reason": "same_x"}, "transfer": [{}]},
    {"first": {"count": 2, "reason": "same_x"}, "transfer": ["values"], "correction": " "},
    {"first": {"count": 2, "reason": "same_x"}, "transfer": ["values"], "correction": "字" * 601},
])
def test_invalid_submission_does_not_write(client, answers):
    assert client.put("/api/lesson/records/" + str(uuid.uuid4()), json=answers).status_code == 400
    assert not store.state_file().exists()


def test_quiz_is_sequential_and_each_answer_is_final(client):
    attempt = str(uuid.uuid4())
    url = "/api/lesson/records/" + attempt
    answers = {
        "first": {"count": 2, "reason": "same_x"},
        "transfer": ["derivative", "stationary", "values"],
        "correction": "两个不同的实根。",
        "why": "二重根的横坐标相同。",
    }
    assert client.put(url, json=answers).status_code == 200
    for invalid in ({"quiz2": "A"}, {"quiz1": ["B"]}, {"quiz1": "E"}):
        assert client.put(url, json={**answers, **invalid}).status_code == 400
    for index, value in enumerate("ADAC", 1):
        answers[f"quiz{index}"] = value
        assert client.put(url, json=answers).status_code == 200
    assert client.put(url, json={**answers, "quiz1": "B"}).status_code == 400
    record = json.loads(store.state_file().read_text("utf-8"))["lesson_records"][attempt]
    assert record["answers"] == answers
    assert record["quiz_score"] == 75
