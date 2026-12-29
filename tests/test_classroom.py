"""课堂编排与 0.999… 示例的测试。"""

import json

import pytest
from fastapi.testclient import TestClient

import app as app_module
from talkingme import classroom, script, store


@pytest.fixture
def 临时数据目录(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def client(临时数据目录):
    with TestClient(app_module.app) as test_client:
        yield test_client


def test_preset_project_passes_validation():
    project = classroom.preset_project()
    cleaned = classroom.validate(project)
    assert cleaned["topic"] == "0.999… 等不等于 1"
    assert len(cleaned["beats"]) == 6
    assert len(cleaned["branches"]) == 4
    assert cleaned["stance_a"]["name"] == "过程派"
    assert cleaned["stance_b"]["name"] == "对象派"


def test_duo_preset_is_valid_dialogue():
    preset = classroom.duo_preset()
    cleaned = script.validate_dialogue(preset["script"], "")
    assert cleaned["title"] == "0.999…双师辨析"
    assert {line["speaker"] for line in cleaned["lines"]} == {"A", "B"}
    assert all(
        len(line["text"]) <= script.MAX_DIALOGUE_LINE_CHARS
        for line in cleaned["lines"]
    )
    assert preset["voices"]["A"] != preset["voices"]["B"]


def test_validate_rejects_missing_topic():
    with pytest.raises(ValueError, match="课题"):
        classroom.validate({"topic": ""})


def test_validate_rejects_bad_beat_seconds():
    project = classroom.preset_project()
    project["beats"][0]["seconds"] = 0
    with pytest.raises(ValueError, match="时长"):
        classroom.validate(project)


def test_save_classroom_endpoint(client):
    project = classroom.preset_project()
    project["topic"] = "测试课题"
    响应 = client.put("/api/classroom", json=project)
    assert 响应.status_code == 200, 响应.text
    assert store.read()["classroom"]["topic"] == "测试课题"
    assert len(store.read()["classroom"]["beats"]) == 6


def test_make_scc_dialogue_uses_stance_cards(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "测试密钥")
    调用记录 = {}

    def 假调用(messages, api_key):
        调用记录["messages"] = messages
        return json.dumps(
            {
                "title": "测试双师",
                "bullets": ["要点一", "要点二"],
                "lines": [
                    {"speaker": "A", "text": "我的主张有依据。"},
                    {"speaker": "B", "text": "你的前提需要检验。"},
                    {"speaker": "A", "text": "我修正一个边界。"},
                    {"speaker": "B", "text": "我们在结论上收敛。"},
                ],
            },
            ensure_ascii=False,
        )

    monkeypatch.setattr(script, "_call_deepseek", 假调用)
    结果 = script.make_scc_dialogue(classroom.preset_project(), 1.0)

    提示 = 调用记录["messages"][0]["content"]
    assert "过程派" in 提示
    assert "对象派" in 提示
    assert "无事实性错误" in 提示 or "不得包含事实性错误" in 提示
    assert 结果["title"] == "测试双师"
    assert {line["speaker"] for line in 结果["lines"]} == {"A", "B"}


def test_make_scc_dialogue_local_fallback(临时数据目录, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setattr(
        script,
        "_call_deepseek",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("没有 Key 时不应联网")
        ),
    )
    结果 = script.make_scc_dialogue(classroom.preset_project(), 1.0)

    assert 结果["lines"]
    assert {line["speaker"] for line in 结果["lines"]} == {"A", "B"}
    assert any("规则版" in item for item in 结果["warnings"])


def test_run_classroom_dialogue_endpoint(client, monkeypatch):
    store.update(classroom=classroom.preset_project())
    monkeypatch.setattr(
        script,
        "make_scc_dialogue",
        lambda project, minutes: {
            "title": "双师草稿",
            "bullets": ["要点一", "要点二"],
            "lines": [
                {"speaker": "A", "text": "A 说。"},
                {"speaker": "B", "text": "B 说。"},
            ],
            "warnings": [],
        },
    )
    响应 = client.post("/api/run/classroom/dialogue", json={"minutes": 1})
    assert 响应.status_code == 200, 响应.text
    duo = store.read()["duo"]
    assert duo["script"]["title"] == "双师草稿"
    assert duo["name_a"] == "过程派"
    assert duo["name_b"] == "对象派"
    assert duo["mode"] == "teachers"


def test_load_preset_endpoint_syncs_duo(client):
    store.update(
        duo={
            **store.default_state()["duo"],
            "cues": [{"text": "旧", "speaker": "A", "start": 0, "end": 1}],
            "speech_path": "duo_speech.wav",
            "avatar": {"a": {}, "b": {}},
        }
    )

    响应 = client.post("/api/classroom/preset")
    assert 响应.status_code == 200, 响应.text
    data = 响应.json()
    assert data["classroom"]["topic"] == "0.999… 等不等于 1"
    duo = data["duo"]
    assert duo["name_a"] == "过程派"
    assert duo["name_b"] == "对象派"
    assert duo["script"]["title"] == "0.999…双师辨析"
    assert duo["cues"] == []
    assert duo["speech_path"] is None
    assert duo["avatar"] is None
