"""上传接口的测试：不调用任何外部服务，也不写入真实 data/。"""

import base64
import io

import pytest
from docx import Document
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


def test_upload_photo_and_text(client, tmp_path):
    """验收：上传一张图片和一个 txt，state 里能看到它们。"""
    resp = client.post(
        "/api/upload",
        files={"files": ("我.png", PNG_BYTES, "image/png")},
    )
    assert resp.status_code == 200, resp.text

    讲稿 = "大家好，我是今天的讲解人。"
    resp = client.post(
        "/api/upload",
        files={"files": ("讲稿.txt", 讲稿.encode("utf-8"), "text/plain")},
    )
    assert resp.status_code == 200, resp.text

    state = client.get("/api/state").json()
    assert len(state["assets"]) == 2
    照片 = next(a for a in state["assets"] if a["kind"] == "photo")
    文本 = next(a for a in state["assets"] if a["kind"] == "text")
    assert 照片["name"] == "我.png"
    assert 文本["name"] == "讲稿.txt"
    assert state["portrait_id"] == 照片["id"]
    assert state["ref_audio_id"] is None
    assert state["source_text"] == 讲稿
    assert state["text_id"] == 文本["id"]

    # 文件真实落盘，且能通过 /files 访问
    assert (tmp_path / 照片["path"]).is_file()
    文件响应 = client.get(f"/files/{照片['path']}")
    assert 文件响应.status_code == 200
    assert 文件响应.content == PNG_BYTES


def test_upload_audio_auto_selected(client):
    """第一段录音应被自动选中。"""
    resp = client.post(
        "/api/upload",
        files={"files": ("录音.mp3", b"fake-mp3-bytes", "audio/mpeg")},
    )
    assert resp.status_code == 200, resp.text
    state = resp.json()
    录音 = next(a for a in state["assets"] if a["kind"] == "audio")
    assert state["ref_audio_id"] == 录音["id"]


def test_upload_docx_extracts_text(client):
    """docx 应读出段落文字并写入 source_text。"""
    文档 = Document()
    文档.add_paragraph("第一段")
    文档.add_paragraph("第二段")
    缓冲区 = io.BytesIO()
    文档.save(缓冲区)

    resp = client.post(
        "/api/upload",
        files={
            "files": (
                "讲稿.docx",
                缓冲区.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert resp.status_code == 200, resp.text
    assert "第一段" in resp.json()["source_text"]
    assert "第二段" in resp.json()["source_text"]


def test_upload_rejects_unsupported_extension(client):
    """不支持的扩展名应返回中文错误，且不改变状态。"""
    resp = client.post(
        "/api/upload",
        files={"files": ("病毒.exe", b"MZ", "application/octet-stream")},
    )
    assert resp.status_code == 400
    assert "不支持的文件类型" in resp.json()["detail"]
    assert client.get("/api/state").json()["assets"] == []


def test_files_blocks_path_traversal(client):
    """路径穿越访问应被拒绝。"""
    resp = client.get("/files/%2e%2e/%2e%2e/Windows/win.ini")
    assert resp.status_code == 404


def test_index_contains_script_editor(client):
    """首页应包含讲稿的显示和编辑区域。"""
    resp = client.get("/")
    assert resp.status_code == 200
    assert "讲解讲稿" in resp.text
    assert "编辑讲稿" in resp.text
    assert "/api/script" in resp.text
