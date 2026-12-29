"""双人对话生成与配置接口的测试：全部使用模拟返回，不联网。"""

import json

import pytest
from fastapi.testclient import TestClient

import app as app_module
from talkingme import script, store


@pytest.fixture
def 临时数据目录(tmp_path, monkeypatch):
    """把数据目录指向临时目录，并清掉可能存在的真实 API Key。"""
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    return tmp_path


@pytest.fixture
def client(临时数据目录):
    with TestClient(app_module.app) as test_client:
        yield test_client


def 写照片素材(临时数据目录, 编号: str = "photo1") -> dict:
    """在临时数据目录里放一张可用的照片素材。"""
    目标 = 临时数据目录 / "assets" / f"{编号}.jpg"
    目标.parent.mkdir(parents=True, exist_ok=True)
    目标.write_bytes(b"fake-photo")
    return {
        "id": 编号,
        "name": f"{编号}.jpg",
        "kind": "photo",
        "path": f"assets/{编号}.jpg",
        "size": 10,
    }


def test_make_dialogue_calls_deepseek_and_normalizes(临时数据目录, monkeypatch):
    """有 Key 时应调用 DeepSeek，并裁剪标题、句长和要点。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "测试密钥")
    调用记录 = {}

    def 假的调用(messages, api_key):
        调用记录["messages"] = messages
        调用记录["api_key"] = api_key
        return json.dumps(
            {
                "title": "这是一个超过十二个字的双人标题",
                "bullets": ["要点一", "要点二", "要点三", "要点四", "要点五"],
                "lines": [
                    {"speaker": "A", "text": "第一句正常的话。"},
                    {"speaker": "B", "text": "很长" * 30},
                    {"speaker": "A", "text": "第三句正常的话。"},
                ],
            },
            ensure_ascii=False,
        )

    monkeypatch.setattr(script, "_call_deepseek", 假的调用)
    结果 = script.make_dialogue("原文内容。", 0.5, "teachers")

    assert 调用记录["api_key"] == "测试密钥"
    系统提示 = 调用记录["messages"][0]["content"]
    assert "120" in 系统提示
    assert "A/B" in 系统提示
    assert len(结果["title"]) == script.MAX_TITLE_CHARS
    assert len(结果["bullets"]) <= script.MAX_BULLETS
    assert all(
        len(line["text"]) <= script.MAX_DIALOGUE_LINE_CHARS
        for line in 结果["lines"]
    )
    assert {line["speaker"] for line in 结果["lines"]} == {"A", "B"}
    assert 结果["warnings"] == []


def test_make_dialogue_local_fallback_without_key(临时数据目录, monkeypatch):
    """没有 API Key 时应本地生成 A/B 交替的对话。"""
    monkeypatch.setattr(
        script,
        "_call_deepseek",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("没有 API Key 时不应联网")
        ),
    )
    结果 = script.make_dialogue("第一句话。第二句话！", 0.5, "teacher_student")

    assert 结果["lines"]
    assert {line["speaker"] for line in 结果["lines"]} == {"A", "B"}
    assert any("DEEPSEEK_API_KEY" in item for item in 结果["warnings"])


def test_make_dialogue_warns_about_new_numbers(临时数据目录, monkeypatch):
    """对话里出现原文没有的数字时应给出提醒。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "测试密钥")
    monkeypatch.setattr(
        script,
        "_call_deepseek",
        lambda messages, api_key: json.dumps(
            {
                "title": "数字测试",
                "bullets": ["要点一", "要点二"],
                "lines": [
                    {"speaker": "A", "text": "原文提到 3 个重点。"},
                    {"speaker": "B", "text": "但这里出现了 2025 年。"},
                    {"speaker": "A", "text": "所以要核对原文。"},
                ],
            },
            ensure_ascii=False,
        ),
    )
    结果 = script.make_dialogue("原文只提到 3 个重点。", 0.5)

    assert "讲稿中出现了原文没有的数字：2025" in 结果["warnings"]
    assert "讲稿中出现了原文没有的数字：3" not in 结果["warnings"]


def test_validate_dialogue_requires_both_speakers():
    with pytest.raises(ValueError, match="A 和 B"):
        script.validate_dialogue(
            {
                "title": "标题",
                "bullets": ["要点一", "要点二"],
                "lines": [
                    {"speaker": "A", "text": "只有一个人说话。"},
                    {"speaker": "A", "text": "还是同一个人。"},
                ],
            },
            "原文",
        )


def test_validate_dialogue_checks_line_length():
    with pytest.raises(ValueError, match="超过"):
        script.validate_dialogue(
            {
                "title": "标题",
                "bullets": ["要点一", "要点二"],
                "lines": [
                    {"speaker": "A", "text": "很长" * 30},
                    {"speaker": "B", "text": "第二句。"},
                ],
            },
            "原文",
        )


def test_duo_config_endpoint_saves_roles_and_invalidates_script(
    client, 临时数据目录
):
    照片A = 写照片素材(临时数据目录, "photoA")
    写照片素材(临时数据目录, "photoB")
    store.update(
        assets=[
            照片A,
            {
                "id": "photoB",
                "name": "photoB.jpg",
                "kind": "photo",
                "path": "assets/photoB.jpg",
                "size": 10,
            },
        ],
        duo={
            **store.default_state()["duo"],
            "script": {"title": "旧对话"},
        },
    )

    响应 = client.put(
        "/api/duo/config",
        json={
            "mode": "teacher_student",
            "name_a": "王老师",
            "name_b": "小林",
            "photo_a_id": "photoA",
            "photo_b_id": "photoB",
            "voices": {
                "A": "zh-CN-XiaoxiaoNeural",
                "B": "zh-CN-YunjianNeural",
            },
        },
    )

    assert 响应.status_code == 200, 响应.text
    duo = 响应.json()["duo"]
    assert duo["mode"] == "teacher_student"
    assert duo["name_a"] == "王老师"
    assert duo["name_b"] == "小林"
    assert duo["photo_a_id"] == "photoA"
    assert duo["photo_b_id"] == "photoB"
    assert duo["voices"]["B"] == "zh-CN-YunjianNeural"
    # 修改模式和音色后，旧对话和旧语音都应失效
    assert duo["script"] is None
    assert duo["speech_path"] is None


def test_duo_config_rejects_unknown_voice(client):
    响应 = client.put(
        "/api/duo/config",
        json={"voices": {"A": "unknown-voice"}},
    )
    assert 响应.status_code == 400
    assert "音色" in 响应.json()["detail"]


def test_run_duo_script_endpoint_saves_script(client, monkeypatch):
    store.update(source_text="第一句话。第二句话。")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "测试密钥")
    monkeypatch.setattr(
        script,
        "_call_deepseek",
        lambda messages, api_key: json.dumps(
            {
                "title": "测试对话",
                "bullets": ["要点一", "要点二"],
                "lines": [
                    {"speaker": "A", "text": "第一句话。"},
                    {"speaker": "B", "text": "第二句话？"},
                ],
            },
            ensure_ascii=False,
        ),
    )

    响应 = client.post("/api/run/duo/script", json={"minutes": 0.5})
    assert 响应.status_code == 200, 响应.text
    数据 = 响应.json()
    assert 数据["title"] == "测试对话"
    assert store.read()["duo"]["script"] == 数据


def test_save_duo_script_endpoint(client):
    store.update(
        duo={
            **store.default_state()["duo"],
            "cues": [{"text": "旧", "speaker": "A", "start": 0, "end": 1}],
            "speech_path": "duo_speech.wav",
        }
    )
    响应 = client.put(
        "/api/duo/script",
        json={
            "title": "手工对话",
            "bullets": ["要点一", "要点二"],
            "lines": [
                {"speaker": "A", "text": "学生先说困惑。"},
                {"speaker": "B", "text": "教师再引导。"},
            ],
        },
    )
    assert 响应.status_code == 200, 响应.text
    duo = store.read()["duo"]
    assert duo["script"]["title"] == "手工对话"
    assert duo["cues"] == []
    assert duo["speech_path"] is None
