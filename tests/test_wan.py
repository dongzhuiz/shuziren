"""万相适配器测试：不联网，用假任务和假视频验证分段与拼接。"""

import subprocess
import wave
from pathlib import Path

import imageio_ffmpeg
import numpy as np
import pytest

from talkingme import avatar, store, wan


@pytest.fixture
def 临时数据目录(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    for key in (
        "DASHSCOPE_API_KEY",
        "WAN_PUBLIC_BASE_URL",
        "DASHSCOPE_WORKSPACE_ID",
        "WAN_RESOLUTION",
    ):
        monkeypatch.delenv(key, raising=False)
    return tmp_path


def 写照片(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    from PIL import Image

    Image.new("RGB", (800, 1000), (180, 120, 80)).save(path, format="JPEG")
    return path


def 写语音(path: Path, 秒数: float = 30.0) -> Path:
    rate = wan.SAMPLE_RATE
    t = np.arange(int(rate * 秒数), dtype=np.float32) / rate
    samples = (0.3 * np.sin(2 * np.pi * 220 * t) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(samples.tobytes())
    return path


def test_extract_video_url_from_results():
    assert (
        wan._extract_video_url(
            {"task_status": "SUCCEEDED", "results": {"video_url": "https://a/b.mp4"}}
        )
        == "https://a/b.mp4"
    )
    assert (
        wan._extract_video_url(
            {"task_status": "SUCCEEDED", "video_url": "https://c/d.mp4"}
        )
        == "https://c/d.mp4"
    )
    assert (
        wan._extract_video_url(
            {"task_status": "SUCCEEDED", "results": [{"video_url": "https://e/f.mp4"}]}
        )
        == "https://e/f.mp4"
    )
    assert wan._extract_video_url({"task_status": "SUCCEEDED"}) is None


def test_friendly_error_translates_free_tier_quota():
    提示 = wan._friendly_error(
        '{"code":"AllocationQuota.FreeTierOnly","message":"Free quota exhausted"}'
    )
    assert "免费额度" in 提示
    assert "仅使用免费额度" in 提示


def test_available_reports_missing_config(临时数据目录):
    ok, reason = wan.available()
    assert ok is False
    assert "DASHSCOPE_API_KEY" in reason


def test_available_with_key_only(临时数据目录, monkeypatch):
    """只有 Key 也应可用：素材会自动上传到 DashScope 临时 OSS。"""
    monkeypatch.setenv("DASHSCOPE_API_KEY", "测试密钥")
    ok, reason = wan.available()
    assert ok is True
    assert reason == ""


def test_asset_url_uploads_to_dashscope(临时数据目录, monkeypatch):
    path = 临时数据目录 / "assets" / "a.jpg"
    写照片(path)

    def 假上传(model, content, api_key, upload_certificate=None, **kwargs):
        assert model == wan.MODEL
        assert Path(content) == path
        assert api_key == "测试密钥"
        return True, "oss://dashscope-instant/a.jpg", {"cert": 1}

    from dashscope.utils import oss_utils

    monkeypatch.setattr(oss_utils, "check_and_upload_local", 假上传)
    url, cert = wan._asset_url(
        path, {"public_base_url": "", "api_key": "测试密钥"}, None
    )
    assert url == "oss://dashscope-instant/a.jpg"
    assert cert == {"cert": 1}


def test_asset_url_refreshes_expired_certificate(临时数据目录, monkeypatch):
    """旧凭证过期（Policy expired）时应换新凭证重试一次。"""
    path = 临时数据目录 / "assets" / "a.jpg"
    写照片(path)
    calls = []

    def 过期凭证上传(model, content, api_key, upload_certificate=None, **kwargs):
        calls.append(upload_certificate)
        if upload_certificate is not None:
            raise RuntimeError("Invalid according to Policy: Policy expired.")
        return True, "oss://dashscope-instant/a.jpg", {"cert": "new"}

    from dashscope.utils import oss_utils

    monkeypatch.setattr(oss_utils, "check_and_upload_local", 过期凭证上传)
    url, cert = wan._asset_url(
        path,
        {"public_base_url": "", "api_key": "测试密钥"},
        {"cert": "old"},
    )
    assert url == "oss://dashscope-instant/a.jpg"
    assert cert == {"cert": "new"}
    assert calls == [{"cert": "old"}, None]


def test_asset_url_reports_failure_without_retry(临时数据目录, monkeypatch):
    """没有旧凭证可换时只尝试一次，并给出中文错误。"""
    path = 临时数据目录 / "assets" / "a.jpg"
    写照片(path)
    calls = []

    def 上传失败(model, content, api_key, upload_certificate=None, **kwargs):
        calls.append(upload_certificate)
        raise RuntimeError("网络中断")

    from dashscope.utils import oss_utils

    monkeypatch.setattr(oss_utils, "check_and_upload_local", 上传失败)
    with pytest.raises(wan.WanError, match="上传素材到 DashScope 失败"):
        wan._asset_url(path, {"public_base_url": "", "api_key": "测试密钥"}, None)
    assert calls == [None]


def test_create_task_adds_oss_header(临时数据目录, monkeypatch):
    calls = {}

    def 假请求(url, **kwargs):
        calls.update(kwargs)
        return {"output": {"task_id": "task-1"}}

    monkeypatch.setattr(wan, "_request_json", 假请求)
    task_id = wan._create_task(
        "oss://image.jpg",
        "oss://audio.wav",
        "480P",
        {"api_key": "测试密钥", "workspace_id": ""},
    )
    assert task_id == "task-1"
    assert calls["extra_headers"]["X-DashScope-OssResourceResolve"] == "enable"


def test_pad_video_to_extends_tail(tmp_path):
    """万相视频比音频短时，应补尾帧到目标时长。"""
    video = tmp_path / "short.mp4"
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-y",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=0x4a90d9:s=512x640:r=16:d=1",
        "-an",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(video),
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    原长 = wan._video_seconds(video)
    assert 原长 is not None and 0.9 <= 原长 <= 1.1

    wan._pad_video_to(video, 1.5)

    新长 = wan._video_seconds(video)
    assert 新长 is not None
    assert 1.4 <= 新长 <= 1.5


def test_chunk_bounds_cover_audio_and_limit_length():
    audio = np.zeros(wan.SAMPLE_RATE * 50, dtype=np.float32)
    chunks = wan._chunk_bounds(audio)
    assert len(chunks) >= 3
    assert chunks[0][0] == 0
    assert chunks[-1][1] == audio.size
    for start, end in chunks:
        assert 0 < end - start <= int(wan.MAX_CHUNK_SECONDS * wan.SAMPLE_RATE) + 1
    for i in range(len(chunks) - 1):
        assert chunks[i][1] == chunks[i + 1][0]


def test_public_url_maps_data_file(临时数据目录):
    path = 临时数据目录 / "assets" / "图片 A.jpg"
    写照片(path)
    url = wan._public_url(
        path, {"public_base_url": "https://example.com/base/"}
    )
    assert url.startswith("https://example.com/base/files/assets/")
    assert "%20" in url


def test_make_duo_segments_and_concatenates(
    临时数据目录, monkeypatch
):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "测试密钥")
    monkeypatch.setenv("WAN_PUBLIC_BASE_URL", "https://example.com")
    photo_a = 写照片(临时数据目录 / "assets" / "a.jpg")
    photo_b = 写照片(临时数据目录 / "assets" / "b.jpg")
    speech = 写语音(临时数据目录 / "duo_speech.wav", 30.0)
    cues = [
        {"speaker": "A", "text": "A", "start": 0.0, "end": 8.0},
        {"speaker": "B", "text": "B", "start": 10.0, "end": 18.0},
    ]
    calls = []

    def 假生成(image_url, audio_url, output_path, resolution, config):
        calls.append((image_url, audio_url, resolution))
        command = [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x4a90d9:s=512x640:r=25:d=1",
            "-an",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(output_path),
        ]
        result = subprocess.run(command, capture_output=True, text=True)
        assert result.returncode == 0, result.stderr

    monkeypatch.setattr(wan, "_generate_one", 假生成)
    # 假视频只有 1 秒，跳过按真实分段时长补尾帧，避免测试里反复转码
    monkeypatch.setattr(wan, "_pad_video_to", lambda *args: None)

    result = wan.make_duo(photo_a, photo_b, speech, cues)

    assert result["engine"] == "wan"
    assert result["seconds"] == 30.0
    assert (临时数据目录 / "duo_avatar_a.mp4").is_file()
    assert (临时数据目录 / "duo_avatar_b.mp4").is_file()
    assert len(calls) >= 4
    assert all(item[0].startswith("https://example.com/files/assets/") for item in calls)
    assert all(item[1].startswith("https://example.com/files/duo_wan/") for item in calls)
    assert all(item[2] == "480P" for item in calls)


def test_avatar_wan_without_key_gives_chinese_error(临时数据目录):
    photo_a = 写照片(临时数据目录 / "a.jpg")
    photo_b = 写照片(临时数据目录 / "b.jpg")
    speech = 写语音(临时数据目录 / "speech.wav", 1.0)

    with pytest.raises(avatar.AvatarError, match="DASHSCOPE_API_KEY"):
        avatar.make_duo(
            photo_a,
            photo_b,
            speech,
            [{"speaker": "A", "text": "A", "start": 0.0, "end": 1.0}],
            engine="wan",
        )


def test_avatar_delegates_wan_engine(临时数据目录, monkeypatch):
    monkeypatch.setattr(
        wan,
        "make_duo",
        lambda *args, **kwargs: {
            "a": {"video": "duo_avatar_a.mp4", "engine": "wan", "seconds": 1.0},
            "b": {"video": "duo_avatar_b.mp4", "engine": "wan", "seconds": 1.0},
            "seconds": 1.0,
            "engine": "wan",
            "warnings": [],
        },
    )
    photo_a = 写照片(临时数据目录 / "a.jpg")
    photo_b = 写照片(临时数据目录 / "b.jpg")
    speech = 写语音(临时数据目录 / "speech.wav", 1.0)

    result = avatar.make_duo(
        photo_a,
        photo_b,
        speech,
        [{"speaker": "A", "text": "A", "start": 0.0, "end": 1.0}],
        engine="wan",
    )
    assert result["engine"] == "wan"
