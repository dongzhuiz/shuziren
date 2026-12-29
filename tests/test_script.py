"""script.py 与讲稿接口的测试：全部使用模拟返回，不联网。"""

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


def test_make_script_calls_deepseek_and_normalizes(临时数据目录, monkeypatch):
    """有 Key 时应调用 DeepSeek，并把输出裁剪到规定长度。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "测试密钥")
    调用记录 = {}

    def 假的调用(messages, api_key):
        调用记录["messages"] = messages
        调用记录["api_key"] = api_key
        return json.dumps(
            {
                "title": "这是一个超过十二个字的标题",
                "sentences": ["第一句正常的话。", "很长" * 30],
                "bullets": ["要点一", "要点二", "要点三", "要点四", "要点五"],
            },
            ensure_ascii=False,
        )

    monkeypatch.setattr(script, "_call_deepseek", 假的调用)
    结果 = script.make_script("原文内容。", 0.5)

    assert 调用记录["api_key"] == "测试密钥"
    系统提示 = 调用记录["messages"][0]["content"]
    assert "120" in 系统提示
    assert len(结果["title"]) == 12
    assert all(len(sentence) <= 40 for sentence in 结果["sentences"])
    assert len(结果["bullets"]) == 4
    assert all(len(bullet) <= 16 for bullet in 结果["bullets"])
    assert 结果["warnings"] == []


def test_make_script_local_fallback_without_key(临时数据目录, monkeypatch):
    """没有 API Key 时应本地切分原文，取第一句作标题。"""

    def 不应该联网(*args, **kwargs):
        raise AssertionError("没有 API Key 时不应调用 DeepSeek")

    monkeypatch.setattr(script, "_call_deepseek", 不应该联网)
    结果 = script.make_script("第一句话。第二句话！第三句话？", 0.5)

    assert 结果["title"] == "第一句话"
    assert 结果["sentences"] == ["第一句话。", "第二句话！", "第三句话？"]
    assert 2 <= len(结果["bullets"]) <= 4
    assert all(len(bullet) <= 16 for bullet in 结果["bullets"])
    assert any("DEEPSEEK_API_KEY" in warning for warning in 结果["warnings"])


def test_make_script_warns_about_new_numbers(临时数据目录, monkeypatch):
    """讲稿里出现原文没有的数字时应给出提醒。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "测试密钥")
    monkeypatch.setattr(
        script,
        "_call_deepseek",
        lambda messages, api_key: json.dumps(
            {
                "title": "数字测试",
                "sentences": ["原文提到 3 个重点，但这里出现了 2025 年。"],
                "bullets": ["要点一", "要点二"],
            },
            ensure_ascii=False,
        ),
    )
    结果 = script.make_script("原文只提到 3 个重点。", 0.5)

    assert "讲稿中出现了原文没有的数字：2025" in 结果["warnings"]
    assert "讲稿中出现了原文没有的数字：3" not in 结果["warnings"]


def test_load_api_key_from_secrets_file(临时数据目录):
    """环境变量没有时，应从 data/secrets.json 读取。"""
    (临时数据目录 / "secrets.json").write_text(
        json.dumps({"DEEPSEEK_API_KEY": "文件里的密钥"}, ensure_ascii=False),
        encoding="utf-8",
    )
    assert script.load_api_key() == "文件里的密钥"


def test_run_script_endpoint_saves_script(client, monkeypatch):
    """POST /api/run/script 应生成并保存讲稿。"""
    store.update(source_text="第一句话。第二句话。")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "测试密钥")
    monkeypatch.setattr(
        script,
        "_call_deepseek",
        lambda messages, api_key: json.dumps(
            {
                "title": "测试讲稿",
                "sentences": ["第一句话。", "第二句话。"],
                "bullets": ["要点一", "要点二"],
            },
            ensure_ascii=False,
        ),
    )

    响应 = client.post("/api/run/script", json={"minutes": 0.5})
    assert 响应.status_code == 200, 响应.text
    数据 = 响应.json()
    assert 数据["title"] == "测试讲稿"
    assert store.read()["script"] == 数据


def test_run_script_requires_source_text(client):
    """没有原文时应返回中文提示。"""
    响应 = client.post("/api/run/script", json={"minutes": 0.5})
    assert 响应.status_code == 400
    assert "文本" in 响应.json()["detail"]


def test_save_script_endpoint(client):
    """PUT /api/script 应保存手工修改的讲稿。"""
    store.update(source_text="原文没有数字。")
    新讲稿 = {
        "title": "手工标题",
        "sentences": ["这是手工改写的句子。"],
        "bullets": ["要点一", "要点二"],
    }

    响应 = client.put("/api/script", json=新讲稿)
    assert 响应.status_code == 200, 响应.text
    数据 = 响应.json()
    assert 数据["title"] == "手工标题"
    assert 数据["warnings"] == []
    assert store.read()["script"]["sentences"] == ["这是手工改写的句子。"]


def test_save_script_rejects_too_long_title(client):
    """手工修改时超出长度限制应返回中文错误。"""
    响应 = client.put(
        "/api/script",
        json={
            "title": "一个超过十二个字的标题内容测试",
            "sentences": ["句子。"],
            "bullets": ["一", "二"],
        },
    )
    assert 响应.status_code == 400
    assert "标题" in 响应.json()["detail"]


def test_save_script_warns_new_number(client):
    """手工修改的讲稿也应检查原文没有的数字。"""
    store.update(source_text="原文没有数字。")
    响应 = client.put(
        "/api/script",
        json={
            "title": "标题",
            "sentences": ["这里出现了 2025 年。"],
            "bullets": ["要点一", "要点二"],
        },
    )
    assert 响应.status_code == 200, 响应.text
    assert any("2025" in warning for warning in 响应.json()["warnings"])
