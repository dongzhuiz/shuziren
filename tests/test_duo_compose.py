"""双人成片合成测试：用假视频和假语音生成真实成片。"""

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
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def client(临时数据目录):
    with TestClient(app_module.app) as test_client:
        yield test_client


def 写假视频(path: Path, 秒数: float = 2.0) -> Path:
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


def 写语音(path: Path, 秒数: float = 2.0) -> Path:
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
    result = subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-i", str(path)],
        capture_output=True,
        text=True,
    )
    return result.stderr


def test_render_duo_background_size(tmp_path):
    path = tmp_path / "duo_background.png"
    compose._render_duo_background(
        "双师辨析",
        ["要点一", "要点二", "要点三"],
        {"A": "过程派", "B": "对象派"},
        "teachers",
        path,
    )
    image = Image.open(path)
    assert image.size == (compose.WIDTH, compose.HEIGHT)


def test_render_duo_subtitle_with_prefix_is_transparent(tmp_path):
    path = tmp_path / "subtitle.png"
    compose._render_subtitle(
        "第一句字幕",
        path,
        prefix="过程派：",
        prefix_color=compose.DUO_SUB_PREFIX_A,
    )
    image = Image.open(path)
    assert image.size == (compose.SUB_W, compose.SUB_H)
    assert image.getpixel((0, 0))[3] == 0


def test_compose_duo_creates_1280x720_video_with_audio(
    临时数据目录, tmp_path
):
    avatar_a = 写假视频(tmp_path / "a.mp4", 2.0)
    avatar_b = 写假视频(tmp_path / "b.mp4", 2.0)
    speech = 写语音(tmp_path / "duo.wav", 2.0)
    script = {
        "title": "双师辨析",
        "bullets": ["要点一", "要点二", "要点三"],
        "lines": [
            {"speaker": "A", "text": "第一句。"},
            {"speaker": "B", "text": "第二句。"},
        ],
    }
    cues = [
        {"text": "第一句。", "speaker": "A", "start": 0.0, "end": 0.8},
        {"text": "第二句。", "speaker": "B", "start": 1.0, "end": 1.9},
    ]

    结果 = compose.compose_duo(
        avatar_a,
        avatar_b,
        speech,
        script,
        cues,
        names={"A": "过程派", "B": "对象派"},
        mode="teachers",
    )

    final = 临时数据目录 / 结果["video"]
    assert 结果["video"].startswith("works/duo_final_")
    assert final.is_file() and final.stat().st_size > 0
    assert 结果 == {
        "video": 结果["video"],
        "title": "双师辨析",
        "seconds": 2.0,
    }

    reader = imageio_ffmpeg.read_frames(str(final))
    try:
        meta = next(reader)
        assert meta["size"] == (compose.WIDTH, compose.HEIGHT)
        assert abs(float(meta["duration"]) - 2.0) < 0.1
    finally:
        reader.close()

    info = 读取视频信息(final)
    assert "Video: h264" in info
    assert "1280x720" in info
    assert "Audio: aac" in info


def test_compose_duo_requires_both_videos(临时数据目录, tmp_path):
    speech = 写语音(tmp_path / "duo.wav", 1.0)
    script = {
        "title": "标题",
        "bullets": ["要点一", "要点二"],
    }
    cues = [
        {"text": "字幕", "speaker": "A", "start": 0.0, "end": 1.0},
    ]
    with pytest.raises(ValueError, match="角色 A"):
        compose.compose_duo(
            tmp_path / "missing.mp4",
            tmp_path / "missing2.mp4",
            speech,
            script,
            cues,
        )


def test_run_duo_compose_endpoint_appends_work(
    client, 临时数据目录, monkeypatch
):
    (临时数据目录 / "duo_avatar_a.mp4").write_bytes(b"fake-a")
    (临时数据目录 / "duo_avatar_b.mp4").write_bytes(b"fake-b")
    (临时数据目录 / "duo_speech.wav").write_bytes(b"fake-speech")
    store.update(
        duo={
            **store.default_state()["duo"],
            "script": {
                "title": "标题",
                "bullets": ["要点一", "要点二"],
                "lines": [
                    {"speaker": "A", "text": "第一句。"},
                    {"speaker": "B", "text": "第二句。"},
                ],
            },
            "speech_path": "duo_speech.wav",
            "cues": [
                {"text": "第一句。", "speaker": "A", "start": 0.0, "end": 1.0},
            ],
            "avatar": {
                "a": {"video": "duo_avatar_a.mp4"},
                "b": {"video": "duo_avatar_b.mp4"},
                "seconds": 1.0,
                "engine": "still",
            },
        }
    )

    monkeypatch.setattr(
        compose,
        "compose_duo",
        lambda *args, **kwargs: {
            "video": "duo_final.mp4",
            "title": "标题",
            "seconds": 1.0,
        },
    )

    响应 = client.post("/api/run/duo/compose")
    assert 响应.status_code == 200, 响应.text
    work = 响应.json()
    assert work["video"] == "duo_final.mp4"
    assert work["kind"] == "duo"
    assert work["role_a"] == "张老师"
    duo = store.read()["duo"]
    assert duo["works"] == [work]


def test_run_duo_compose_requires_avatar(client):
    store.update(
        duo={
            **store.default_state()["duo"],
            "script": {"title": "标题", "bullets": ["一", "二"]},
        }
    )
    响应 = client.post("/api/run/duo/compose")
    assert 响应.status_code == 400
    assert "形象" in 响应.json()["detail"]
