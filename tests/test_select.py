"""素材切换接口的测试：只使用临时目录，不调用外部服务。"""

import base64

import pytest
from fastapi.testclient import TestClient

import app as app_module
from talkingme import store

# 1x1 透明 PNG 的字节内容
PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


@pytest.fixture
def client(tmp_path, monkeypatch):
    """把数据目录指向临时目录，并返回测试客户端。"""
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    with TestClient(app_module.app) as test_client:
        yield test_client


def 上传(client, 文件名, 内容, 类型):
    """上传一个文件并返回更新后的完整状态。"""
    resp = client.post("/api/upload", files={"files": (文件名, 内容, 类型)})
    assert resp.status_code == 200, resp.text
    return resp.json()


def 找素材(state, kind, name):
    return next(
        a for a in state["assets"] if a["kind"] == kind and a["name"] == name
    )


def test_switch_photo(client):
    """上传多张照片后，可以把当前照片切换到另一张。"""
    first = 上传(client, "第一张.png", PNG_BYTES, "image/png")
    first_photo = 找素材(first, "photo", "第一张.png")
    assert first["portrait_id"] == first_photo["id"]

    second = 上传(client, "第二张.png", PNG_BYTES, "image/png")
    second_photo = 找素材(second, "photo", "第二张.png")
    # 后续上传不会抢走已选照片
    assert second["portrait_id"] == first_photo["id"]

    resp = client.post(
        "/api/select", json={"kind": "photo", "id": second_photo["id"]}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["portrait_id"] == second_photo["id"]
    assert client.get("/api/state").json()["portrait_id"] == second_photo["id"]


def test_switch_audio(client):
    """第一段录音自动选中，之后可以切换到另一段。"""
    first = 上传(client, "第一段.mp3", b"fake-mp3", "audio/mpeg")
    first_audio = 找素材(first, "audio", "第一段.mp3")
    second = 上传(client, "第二段.mp3", b"fake-mp3-2", "audio/mpeg")
    second_audio = 找素材(second, "audio", "第二段.mp3")
    assert second["ref_audio_id"] == first_audio["id"]

    resp = client.post(
        "/api/select", json={"kind": "audio", "id": second_audio["id"]}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["ref_audio_id"] == second_audio["id"]


def test_switch_text_updates_source_text(client):
    """切换文本素材时，原文和 text_id 应同步变化。"""
    first_text = "第一份原文：大家好。"
    second_text = "第二份原文：欢迎上课。"
    first = 上传(client, "旧稿.txt", first_text.encode("utf-8"), "text/plain")
    old_asset = 找素材(first, "text", "旧稿.txt")
    assert first["source_text"] == first_text
    assert first["text_id"] == old_asset["id"]

    second = 上传(
        client, "新稿.txt", second_text.encode("utf-8"), "text/plain"
    )
    new_asset = 找素材(second, "text", "新稿.txt")
    assert second["source_text"] == second_text
    assert second["text_id"] == new_asset["id"]

    # 切回旧稿
    resp = client.post(
        "/api/select", json={"kind": "text", "id": old_asset["id"]}
    )
    assert resp.status_code == 200, resp.text
    state = resp.json()
    assert state["source_text"] == first_text
    assert state["text_id"] == old_asset["id"]


def test_select_rejects_unknown_kind_or_asset(client):
    """类型不对或编号不存在时应返回中文错误，且不改动状态。"""
    state = 上传(client, "我.png", PNG_BYTES, "image/png")
    photo = 找素材(state, "photo", "我.png")

    resp = client.post("/api/select", json={"kind": "video", "id": photo["id"]})
    assert resp.status_code == 400
    assert "只能选择" in resp.json()["detail"]

    # 用照片的编号冒充文本，应被拒绝
    resp = client.post("/api/select", json={"kind": "text", "id": photo["id"]})
    assert resp.status_code == 400
    assert "素材不存在" in resp.json()["detail"]

    resp = client.post("/api/select", json={"kind": "photo", "id": "不存在"})
    assert resp.status_code == 400

    assert client.get("/api/state").json()["portrait_id"] == photo["id"]


def test_select_rejects_missing_file(client, tmp_path):
    """素材记录还在但文件被删除时，应提示重新上传。"""
    state = 上传(client, "我.png", PNG_BYTES, "image/png")
    photo = 找素材(state, "photo", "我.png")
    (tmp_path / photo["path"]).unlink()

    resp = client.post("/api/select", json={"kind": "photo", "id": photo["id"]})
    assert resp.status_code == 400
    assert "文件不存在" in resp.json()["detail"]
