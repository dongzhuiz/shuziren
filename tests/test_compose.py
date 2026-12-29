"""compose.py 与合成接口的测试：用假视频和假语音生成真实成片。"""

import subprocess
import wave
from pathlib import Path

import imageio_ffmpeg
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

import app as app_module
from talkingme import compose, store


@pytest.fixture
def 临时数据目录(tmp_path, monkeypatch):
    """把数据目录指向临时目录，避免污染真实 data/。"""
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def client(临时数据目录):
    with TestClient(app_module.app) as test_client:
        yield test_client


def 写假视频(path: Path, 秒数: float = 3.0) -> Path:
    """用 FFmpeg 的纯色测试源生成一段假数字人视频。"""
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-y",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"color=c=0x4a90d9:s=512x640:r=25:d={秒数}",
        "-an",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(path),
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return path


def 写语音(path: Path, 秒数: float = 3.0) -> Path:
    """生成一段 16kHz 单声道测试语音。"""
    rate = 16000
    t = np.arange(int(rate * 秒数), dtype=np.float32) / rate
    samples = (0.3 * np.sin(2 * np.pi * 220 * t) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(samples.tobytes())
    return path


def 读取视频信息(path: Path) -> str:
    """用 ffmpeg -i 读取容器信息（本机没有 ffprobe）。"""
    result = subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-i", str(path)],
        capture_output=True,
        text=True,
    )
    return result.stderr


def test_render_background_size(tmp_path):
    path = tmp_path / "background.png"
    compose._render_background("测试标题", ["要点一", "要点二"], path)
    image = Image.open(path)
    assert image.size == (compose.WIDTH, compose.HEIGHT)


def test_render_subtitle_is_transparent(tmp_path):
    path = tmp_path / "subtitle.png"
    compose._render_subtitle("第一句字幕", path)
    image = Image.open(path)
    assert image.size == (compose.SUB_W, compose.SUB_H)
    assert image.getpixel((0, 0))[3] == 0


def test_compose_creates_1280x720_video_with_audio(临时数据目录, tmp_path):
    """验收：假视频 + 假语音合成后同时有画面和声音，尺寸 1280×720。"""
    avatar = 写假视频(tmp_path / "avatar.mp4", 3.0)
    speech = 写语音(tmp_path / "speech.wav", 3.0)
    script = {
        "title": "测试讲解",
        "bullets": ["第一条要点", "第二条要点", "第三条要点"],
    }
    cues = [
        {"text": "第一句字幕。", "start": 0.0, "end": 1.4},
        {"text": "第二句字幕。", "start": 1.5, "end": 3.0},
    ]

    结果 = compose.compose(avatar, speech, script, cues)

    final = 临时数据目录 / 结果["video"]
    assert 结果["video"].startswith("works/final_")
    assert final.is_file() and final.stat().st_size > 0
    assert 结果 == {
        "video": 结果["video"],
        "title": "测试讲解",
        "seconds": 3.0,
    }

    reader = imageio_ffmpeg.read_frames(str(final))
    try:
        meta = next(reader)
        assert meta["size"] == (compose.WIDTH, compose.HEIGHT)
        assert abs(float(meta["duration"]) - 3.0) < 0.1
    finally:
        reader.close()

    info = 读取视频信息(final)
    assert "Video: h264" in info
    assert "1280x720" in info
    assert "Audio: aac" in info


def test_compose_requires_avatar_and_speech(临时数据目录, tmp_path):
    speech = 写语音(tmp_path / "speech.wav", 1.0)
    script = {"title": "标题", "bullets": ["要点一", "要点二"]}
    cues = [{"text": "字幕", "start": 0.0, "end": 1.0}]

    with pytest.raises(ValueError, match="形象视频"):
        compose.compose(tmp_path / "missing.mp4", speech, script, cues)

    avatar = 写假视频(tmp_path / "avatar.mp4", 1.0)
    with pytest.raises(ValueError, match="语音"):
        compose.compose(avatar, tmp_path / "missing.wav", script, cues)


def test_run_compose_endpoint_appends_work(client, 临时数据目录, monkeypatch):
    (临时数据目录 / "avatar.mp4").write_bytes(b"fake-avatar")
    (临时数据目录 / "speech.wav").write_bytes(b"fake-speech")
    store.update(
        script={
            "title": "标题",
            "sentences": ["第一句。"],
            "bullets": ["要点一", "要点二"],
        },
        avatar={"video": "avatar.mp4", "engine": "still", "seconds": 3.0},
        speech_path="speech.wav",
        cues=[{"text": "第一句。", "start": 0.0, "end": 1.0}],
    )

    monkeypatch.setattr(
        compose,
        "compose",
        lambda avatar, speech, script, cues: {
            "video": "final.mp4",
            "title": "标题",
            "seconds": 3.0,
        },
    )

    响应 = client.post("/api/run/compose")

    assert 响应.status_code == 200, 响应.text
    work = 响应.json()
    assert work["video"] == "final.mp4"
    assert work["title"] == "标题"
    assert work["seconds"] == 3.0
    assert work["id"]
    assert work["created_at"]

    state = store.read()
    assert state["works"] == [work]


def test_run_compose_requires_script(client):
    响应 = client.post("/api/run/compose")
    assert 响应.status_code == 400
    assert "讲稿" in 响应.json()["detail"]


def test_run_compose_requires_avatar(client):
    store.update(
        script={
            "title": "标题",
            "sentences": ["第一句。"],
            "bullets": ["要点一", "要点二"],
        }
    )
    响应 = client.post("/api/run/compose")
    assert 响应.status_code == 400
    assert "形象视频" in 响应.json()["detail"]


def test_index_contains_compose_panel(client):
    """首页应有合成成片的按钮和播放区域。"""
    html = client.get("/").text
    assert "成品视频" in html
    assert "/api/run/compose" in html
    assert 'id="compose-btn"' in html
    assert 'id="final-video"' in html


def test_run_compose_requires_speech(client, 临时数据目录):
    (临时数据目录 / "avatar.mp4").write_bytes(b"fake-avatar")
    store.update(
        script={
            "title": "标题",
            "sentences": ["第一句。"],
            "bullets": ["要点一", "要点二"],
        },
        avatar={"video": "avatar.mp4", "engine": "still", "seconds": 3.0},
    )
    响应 = client.post("/api/run/compose")
    assert 响应.status_code == 400
    assert "语音" in 响应.json()["detail"]
