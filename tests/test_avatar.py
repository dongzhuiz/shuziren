"""avatar.py 与形象接口的测试：用假语音生成真实 mp4。"""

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
    """把数据目录指向临时目录，避免污染真实 data/。"""
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def client(临时数据目录):
    with TestClient(app_module.app) as test_client:
        yield test_client


def 写照片(
    path: Path,
    width: int = 800,
    height: int = 1000,
    exif_orientation: int | None = None,
) -> Path:
    """生成一张纯色 JPEG，可选写入 EXIF 方向。"""
    image = Image.new("RGB", (width, height), (180, 120, 80))
    if exif_orientation is not None:
        exif = Image.Exif()
        exif[0x0112] = exif_orientation
        image.save(path, format="JPEG", exif=exif)
    else:
        image.save(path, format="JPEG")
    return path


def 写语音(path: Path, 秒数: float = 3.0) -> Path:
    """生成一段 16kHz 单声道语音：响 0.25 秒、静 0.25 秒交替。"""
    采样率 = avatar.SAMPLE_RATE
    t = np.arange(int(采样率 * 秒数), dtype=np.float32) / 采样率
    envelope = (np.sin(2 * np.pi * 2 * t) > 0).astype(np.float32)
    samples = (
        0.4 * envelope * np.sin(2 * np.pi * 220 * t) * 32767
    ).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(采样率)
        wf.writeframes(samples.tobytes())
    return path


def test_prepare_photo_crops_to_4_5(tmp_path):
    """非 4:5 的照片应居中裁成 512×640。"""
    照片 = 写照片(tmp_path / "photo.jpg", width=800, height=600)
    image = avatar._prepare_photo(照片)
    assert image.size == (avatar.FRAME_WIDTH, avatar.FRAME_HEIGHT)


def test_prepare_photo_applies_exif_orientation(tmp_path):
    """EXIF 方向 6（顺时针转 90 度）应被正确处理。"""
    image = Image.new("RGB", (400, 200))
    image.paste((255, 0, 0), (0, 0, 200, 200))  # 左半边红色
    image.paste((0, 0, 255), (200, 0, 400, 200))  # 右半边蓝色
    exif = Image.Exif()
    exif[0x0112] = 6
    照片 = tmp_path / "exif.jpg"
    image.save(照片, format="JPEG", exif=exif)

    result = avatar._prepare_photo(照片)
    assert result.size == (avatar.FRAME_WIDTH, avatar.FRAME_HEIGHT)
    # 顺时针转正后，原来的左边变成上边
    顶部 = result.getpixel((256, 10))
    底部 = result.getpixel((256, 630))
    assert 顶部[0] > 150 and 顶部[2] < 100
    assert 底部[2] > 150 and 底部[0] < 100


def test_prepare_talking_photo_zooms_small_face(tmp_path, monkeypatch):
    """全身照人物太小时，应围绕头部裁剪并放大。"""
    照片 = 写照片(tmp_path / "photo.jpg", width=800, height=1000)
    monkeypatch.setattr(
        avatar.lipsync,
        "detect_largest_face",
        lambda photo: (380.0, 500.0, 60.0, 80.0),
    )

    image, zoomed = avatar._prepare_talking_photo(照片)

    assert image.size == (avatar.FRAME_WIDTH, avatar.FRAME_HEIGHT)
    assert zoomed is True


def test_prepare_talking_photo_keeps_large_face(tmp_path, monkeypatch):
    """人物已经够大时，保持原有的居中构图。"""
    照片 = 写照片(tmp_path / "photo.jpg", width=800, height=1000)
    monkeypatch.setattr(
        avatar.lipsync,
        "detect_largest_face",
        lambda photo: (300.0, 200.0, 300.0, 400.0),
    )

    image, zoomed = avatar._prepare_talking_photo(照片)

    assert image.size == (avatar.FRAME_WIDTH, avatar.FRAME_HEIGHT)
    assert zoomed is False


def test_frame_zooms_speaks_between_1_and_3_percent():
    """说话帧额外放大 1%～3%，安静帧只保留整体推近。"""
    levels = np.zeros(14, dtype=np.float32)
    levels[5:9] = [0.5, 1.0, 1.0, 0.5]
    zooms = avatar._frame_zooms(levels)
    extra = zooms - np.linspace(
        avatar.BASE_ZOOM_START,
        avatar.BASE_ZOOM_END,
        len(levels),
        dtype=np.float32,
    )
    # 开头和结尾离说话段足够远，额外放大应归零
    assert abs(float(extra[0])) < 1e-6
    assert abs(float(extra[-1])) < 1e-6
    # 说话段中部经平滑后仍在 1%～3% 之间
    assert 0.01 - 1e-6 <= float(extra[6]) <= 0.03 + 1e-6
    assert 0.01 - 1e-6 <= float(extra[7]) <= 0.03 + 1e-6


def test_make_still_creates_3_second_video(临时数据目录, tmp_path):
    """验收：3 秒假语音生成 3 秒、512×640 的 mp4。"""
    照片 = 写照片(tmp_path / "photo.jpg")
    语音 = 写语音(tmp_path / "speech.wav", 秒数=3.0)

    结果 = avatar.make_still(照片, 语音)

    assert 结果["engine"] == "still"
    assert 结果["seconds"] == 3.0

    视频 = 临时数据目录 / "avatar.mp4"
    assert 视频.is_file() and 视频.stat().st_size > 0

    reader = imageio_ffmpeg.read_frames(str(视频))
    try:
        meta = next(reader)
        assert meta["size"] == (avatar.FRAME_WIDTH, avatar.FRAME_HEIGHT)
        assert abs(float(meta["duration"]) - 3.0) < 0.05
    finally:
        reader.close()


def test_make_still_requires_existing_files(tmp_path):
    with pytest.raises(ValueError, match="照片"):
        avatar.make_still(tmp_path / "missing.jpg", tmp_path / "missing.wav")

    照片 = 写照片(tmp_path / "photo.jpg")
    with pytest.raises(ValueError, match="语音"):
        avatar.make_still(照片, tmp_path / "missing.wav")


def test_run_avatar_endpoint_saves_state(
    client, 临时数据目录, monkeypatch
):
    """POST /api/run/avatar 应把默认 auto 引擎传给合成函数并写入状态。"""
    照片路径 = 临时数据目录 / "assets" / "portrait.jpg"
    照片路径.parent.mkdir(parents=True)
    写照片(照片路径)
    (临时数据目录 / "speech.wav").write_bytes(b"fake-speech")
    store.update(
        assets=[
            {
                "id": "photo1",
                "name": "照片.jpg",
                "kind": "photo",
                "path": "assets/portrait.jpg",
                "size": 10,
            }
        ],
        portrait_id="photo1",
        speech_path="speech.wav",
    )

    调用记录 = {}

    def 假合成(photo_path, speech_path, engine="auto"):
        调用记录["photo"] = photo_path
        调用记录["speech"] = speech_path
        调用记录["engine"] = engine
        return {"video": "avatar.mp4", "engine": "still", "seconds": 3.0}

    monkeypatch.setattr(avatar, "make_talking", 假合成)

    响应 = client.post("/api/run/avatar")

    assert 响应.status_code == 200, 响应.text
    assert 调用记录["photo"] == 照片路径.resolve()
    assert 调用记录["speech"] == (临时数据目录 / "speech.wav").resolve()
    assert 调用记录["engine"] == "auto"
    assert store.read()["avatar"] == {
        "video": "avatar.mp4",
        "engine": "still",
        "seconds": 3.0,
    }


def test_run_avatar_accepts_still_engine(
    client, 临时数据目录, monkeypatch
):
    """显式选择轻微动态时，应把 still 传给合成函数。"""
    照片路径 = 临时数据目录 / "assets" / "portrait.jpg"
    照片路径.parent.mkdir(parents=True)
    写照片(照片路径)
    (临时数据目录 / "speech.wav").write_bytes(b"fake-speech")
    store.update(
        assets=[
            {
                "id": "photo1",
                "name": "照片.jpg",
                "kind": "photo",
                "path": "assets/portrait.jpg",
                "size": 10,
            }
        ],
        portrait_id="photo1",
        speech_path="speech.wav",
    )

    调用记录 = {}

    def 假合成(photo_path, speech_path, engine="auto"):
        调用记录["engine"] = engine
        return {"video": "avatar.mp4", "engine": "still", "seconds": 3.0}

    monkeypatch.setattr(avatar, "make_talking", 假合成)

    响应 = client.post("/api/run/avatar", json={"engine": "still"})

    assert 响应.status_code == 200, 响应.text
    assert 调用记录["engine"] == "still"


def test_run_avatar_rejects_unknown_engine(client):
    """未知引擎应立即返回中文提示，不需要先准备素材。"""
    响应 = client.post("/api/run/avatar", json={"engine": "magic"})
    assert 响应.status_code == 400
    assert "引擎" in 响应.json()["detail"]


def test_make_talking_reports_auto_framing(
    临时数据目录, tmp_path, monkeypatch
):
    """自动放大头部后，结果里应带中文说明。"""
    照片 = 写照片(tmp_path / "photo.jpg")
    语音 = 写语音(tmp_path / "speech.wav", 秒数=1.0)

    monkeypatch.setattr(
        avatar,
        "_prepare_talking_photo",
        lambda path: (Image.new("RGB", (512, 640)), True),
    )

    class 假口型:
        model_name = "wav2lip_256"
        seconds = 1.0

        def __init__(self, photo_bgr):
            self.photo = photo_bgr

        def frames(self, audio):
            for _ in range(25):
                yield bytes(avatar.FRAME_WIDTH * avatar.FRAME_HEIGHT * 3)

    monkeypatch.setattr(avatar.lipsync, "LipSync", 假口型)

    结果 = avatar.make_talking(照片, 语音, engine="wav2lip")

    assert 结果["engine"] == "wav2lip"
    assert any("自动放大" in 提醒 for 提醒 in 结果["warnings"])
    assert (临时数据目录 / "avatar.mp4").is_file()


def test_make_talking_auto_falls_back_to_still(
    临时数据目录, tmp_path, monkeypatch
):
    """缺少口型模型时，auto 应生成轻微动态视频并带回原因。"""
    照片 = 写照片(tmp_path / "photo.jpg")
    语音 = 写语音(tmp_path / "speech.wav", 秒数=1.0)

    def 不可用(photo_bgr):
        raise avatar.lipsync.LipSyncUnavailable("缺少 Wav2Lip 模型")

    monkeypatch.setattr(avatar.lipsync, "LipSync", 不可用)

    结果 = avatar.make_talking(照片, 语音, engine="auto")

    assert 结果["engine"] == "still"
    assert 结果["warnings"] == [
        "口型同步不可用，已退回轻微动态：缺少 Wav2Lip 模型"
    ]
    assert (临时数据目录 / "avatar.mp4").is_file()


def test_make_talking_wav2lip_requires_models(
    临时数据目录, tmp_path, monkeypatch
):
    """显式选择口型同步时，缺模型应抛出中文错误而不是静默退回。"""
    照片 = 写照片(tmp_path / "photo.jpg")
    语音 = 写语音(tmp_path / "speech.wav", 秒数=1.0)

    def 不可用(photo_bgr):
        raise avatar.lipsync.LipSyncUnavailable("缺少 Wav2Lip 模型")

    monkeypatch.setattr(avatar.lipsync, "LipSync", 不可用)

    with pytest.raises(avatar.AvatarError, match="缺少 Wav2Lip 模型"):
        avatar.make_talking(照片, 语音, engine="wav2lip")


def test_make_talking_rejects_unknown_engine(tmp_path):
    with pytest.raises(ValueError, match="引擎"):
        avatar.make_talking(
            tmp_path / "photo.jpg", tmp_path / "speech.wav", engine="bad"
        )


def test_run_avatar_requires_photo(client):
    """没有选中照片时应返回中文提示。"""
    响应 = client.post("/api/run/avatar")
    assert 响应.status_code == 400
    assert "照片" in 响应.json()["detail"]


def test_index_contains_avatar_panel(client):
    """首页应有形象视频的生成按钮和播放区域。"""
    html = client.get("/").text
    assert "形象视频" in html
    assert "/api/run/avatar" in html
    assert 'id="avatar-video"' in html


def test_run_avatar_requires_speech(client, 临时数据目录):
    """还没有合成语音时应提示先生成语音。"""
    照片路径 = 临时数据目录 / "assets" / "portrait.jpg"
    照片路径.parent.mkdir(parents=True)
    写照片(照片路径)
    store.update(
        assets=[
            {
                "id": "photo1",
                "name": "照片.jpg",
                "kind": "photo",
                "path": "assets/portrait.jpg",
                "size": 10,
            }
        ],
        portrait_id="photo1",
    )

    响应 = client.post("/api/run/avatar")
    assert 响应.status_code == 400
    assert "语音" in 响应.json()["detail"]
