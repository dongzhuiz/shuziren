"""双人形象测试：用假口型生成真实 mp4，不加载真实模型。"""

import wave
from pathlib import Path

import imageio_ffmpeg
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

import app as app_module
from talkingme import avatar, store


@pytest.fixture
def 临时数据目录(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def client(临时数据目录):
    with TestClient(app_module.app) as test_client:
        yield test_client


def 写照片(path: Path) -> Path:
    Image.new("RGB", (800, 1000), (180, 120, 80)).save(path, format="JPEG")
    return path


def 写语音(path: Path, 秒数: float = 2.0) -> Path:
    rate = avatar.SAMPLE_RATE
    t = np.arange(int(rate * 秒数), dtype=np.float32) / rate
    samples = (0.3 * np.sin(2 * np.pi * 220 * t) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(samples.tobytes())
    return path


def 读取视频时长(path: Path) -> float:
    reader = imageio_ffmpeg.read_frames(str(path))
    try:
        meta = next(reader)
        return float(meta["duration"])
    finally:
        reader.close()


class 假口型:
    model_name = "wav2lip_256"
    seconds = 0.0

    def __init__(self, photo_bgr):
        self.photo = photo_bgr

    def frames(self, audio):
        count = max(1, round(len(audio) / avatar.SAMPLE_RATE * avatar.FPS))
        for _ in range(count):
            yield bytes(avatar.FRAME_WIDTH * avatar.FRAME_HEIGHT * 3)


def test_make_duo_generates_two_full_length_videos(
    临时数据目录, tmp_path, monkeypatch
):
    """验收：两人各生成 2 秒 512×640 视频，只有自己的台词会动嘴。"""
    照片A = 写照片(tmp_path / "a.jpg")
    照片B = 写照片(tmp_path / "b.jpg")
    语音 = 写语音(tmp_path / "duo.wav", 2.0)
    monkeypatch.setattr(
        avatar,
        "_prepare_talking_photo",
        lambda path: (Image.new("RGB", (512, 640), (200, 150, 100)), False),
    )
    monkeypatch.setattr(avatar.lipsync, "LipSync", 假口型)

    cues = [
        {"speaker": "A", "text": "A 说话。", "start": 0.0, "end": 0.8},
        {"speaker": "B", "text": "B 说话。", "start": 1.0, "end": 1.8},
    ]
    结果 = avatar.make_duo(照片A, 照片B, 语音, cues, engine="wav2lip")

    assert 结果["engine"] == "wav2lip"
    assert 结果["seconds"] == 2.0
    assert 结果["a"]["video"] == "duo_avatar_a.mp4"
    assert 结果["b"]["video"] == "duo_avatar_b.mp4"
    for 名称 in ("duo_avatar_a.mp4", "duo_avatar_b.mp4"):
        视频 = 临时数据目录 / 名称
        assert 视频.is_file() and 视频.stat().st_size > 0
        assert abs(读取视频时长(视频) - 2.0) < 0.1


def test_make_duo_auto_falls_back_to_still(临时数据目录, tmp_path, monkeypatch):
    """缺模型时 auto 应退回轻微动态，并带回中文说明。"""
    照片A = 写照片(tmp_path / "a.jpg")
    照片B = 写照片(tmp_path / "b.jpg")
    语音 = 写语音(tmp_path / "duo.wav", 1.0)

    def 不可用(photo_bgr):
        raise avatar.lipsync.LipSyncUnavailable("缺少 Wav2Lip 模型")

    monkeypatch.setattr(avatar.lipsync, "LipSync", 不可用)
    monkeypatch.setattr(
        avatar,
        "_prepare_talking_photo",
        lambda path: (Image.new("RGB", (512, 640)), False),
    )

    cues = [
        {"speaker": "A", "text": "A 说话。", "start": 0.0, "end": 0.5},
        {"speaker": "B", "text": "B 说话。", "start": 0.6, "end": 1.0},
    ]
    结果 = avatar.make_duo(照片A, 照片B, 语音, cues, engine="auto")

    assert 结果["engine"] == "still"
    assert any("口型同步不可用" in item for item in 结果["warnings"])
    assert (临时数据目录 / "duo_avatar_a.mp4").is_file()
    assert (临时数据目录 / "duo_avatar_b.mp4").is_file()


def test_make_duo_explicit_wav2lip_raises(临时数据目录, tmp_path, monkeypatch):
    照片A = 写照片(tmp_path / "a.jpg")
    照片B = 写照片(tmp_path / "b.jpg")
    语音 = 写语音(tmp_path / "duo.wav", 1.0)

    def 不可用(photo_bgr):
        raise avatar.lipsync.LipSyncUnavailable("缺少 Wav2Lip 模型")

    monkeypatch.setattr(avatar.lipsync, "LipSync", 不可用)
    monkeypatch.setattr(
        avatar,
        "_prepare_talking_photo",
        lambda path: (Image.new("RGB", (512, 640)), False),
    )

    with pytest.raises(avatar.AvatarError, match="缺少 Wav2Lip 模型"):
        avatar.make_duo(
            照片A,
            照片B,
            语音,
            [{"speaker": "A", "text": "A", "start": 0.0, "end": 1.0}],
            engine="wav2lip",
        )


def test_run_duo_avatar_endpoint_saves_state(
    client, 临时数据目录, monkeypatch
):
    照片A = 临时数据目录 / "assets" / "a.jpg"
    照片B = 临时数据目录 / "assets" / "b.jpg"
    照片A.parent.mkdir(parents=True)
    写照片(照片A)
    写照片(照片B)
    写语音(临时数据目录 / "duo_speech.wav", 1.0)
    store.update(
        assets=[
            {
                "id": "a",
                "name": "a.jpg",
                "kind": "photo",
                "path": "assets/a.jpg",
                "size": 10,
            },
            {
                "id": "b",
                "name": "b.jpg",
                "kind": "photo",
                "path": "assets/b.jpg",
                "size": 10,
            },
        ],
        duo={
            **store.default_state()["duo"],
            "photo_a_id": "a",
            "photo_b_id": "b",
            "speech_path": "duo_speech.wav",
            "cues": [{"speaker": "A", "text": "A", "start": 0.0, "end": 1.0}],
        },
    )

    调用记录 = {}

    def 假双人(photo_a, photo_b, speech_path, cues, engine="auto"):
        调用记录["photos"] = (Path(photo_a), Path(photo_b))
        调用记录["engine"] = engine
        return {
            "a": {"video": "duo_avatar_a.mp4", "engine": "still", "seconds": 1.0},
            "b": {"video": "duo_avatar_b.mp4", "engine": "still", "seconds": 1.0},
            "seconds": 1.0,
            "engine": "still",
            "warnings": [],
        }

    monkeypatch.setattr(avatar, "make_duo", 假双人)

    响应 = client.post("/api/run/duo/avatar")
    assert 响应.status_code == 200, 响应.text
    assert 调用记录["photos"] == (照片A.resolve(), 照片B.resolve())
    assert 调用记录["engine"] == "auto"
    assert store.read()["duo"]["avatar"]["a"]["video"] == "duo_avatar_a.mp4"


def test_run_duo_avatar_requires_both_photos(client):
    响应 = client.post("/api/run/duo/avatar")
    assert 响应.status_code == 400
    assert "角色 A" in 响应.json()["detail"] or "角色 B" in 响应.json()["detail"]
