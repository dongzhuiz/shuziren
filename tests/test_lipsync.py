"""lipsync.py 的单元测试：不加载真实 Wav2Lip 模型。"""

import numpy as np
import pytest

from talkingme import lipsync, store


@pytest.fixture
def 临时数据目录(tmp_path, monkeypatch):
    """把数据目录指向临时目录，避免读取真实模型。"""
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    return tmp_path


class 假输入:
    def __init__(self, name, shape):
        self.name = name
        self.shape = shape


class 假会话:
    """模拟 ONNX 会话，只返回固定尺寸的全黑画面。"""

    def __init__(self, mel_name="mel_spectrogram", video_name="video_frames"):
        self.mel_name = mel_name
        self.video_name = video_name
        self.输入记录 = []

    def get_inputs(self):
        return [
            假输入(self.mel_name, [1, 1, 80, 16]),
            假输入(self.video_name, [1, 6, 256, 256]),
        ]

    def run(self, output_names, feeds):
        self.输入记录.append(
            (feeds[self.mel_name].shape, feeds[self.video_name].shape)
        )
        return [np.zeros((1, 3, 256, 256), dtype=np.float32)]


def 准备模型文件(临时数据目录):
    models = 临时数据目录 / "models"
    models.mkdir(parents=True)
    (models / lipsync.MODEL_256).write_bytes(b"fake-wav2lip")
    (models / lipsync.FACE_MODEL).write_bytes(b"fake-yunet")


def test_available_reports_missing_models(临时数据目录):
    ok, reason = lipsync.available()
    assert not ok
    assert "Wav2Lip" in reason

    准备模型文件(临时数据目录)
    ok, reason = lipsync.available()
    assert ok and reason == ""


def test_available_reports_missing_dependency(临时数据目录, monkeypatch):
    准备模型文件(临时数据目录)
    monkeypatch.setattr(lipsync, "cv2", None)
    ok, reason = lipsync.available()
    assert not ok
    assert "依赖" in reason


def test_mel_spectrogram_shape_and_range():
    rate = 16000
    t = np.arange(rate, dtype=np.float32) / rate
    audio = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)

    mel = lipsync.mel_spectrogram(audio)

    assert mel.shape[0] == 80
    assert mel.shape[1] > 70
    assert np.isfinite(mel).all()
    assert float(mel.min()) >= -4.0
    assert float(mel.max()) <= 4.0


def test_mel_spectrogram_silence_is_minus_four():
    silent = np.zeros(8000, dtype=np.float32)
    mel = lipsync.mel_spectrogram(silent)
    assert mel.shape == (80, 41)
    assert np.allclose(mel, -4.0)


def test_pick_model_prefers_256(临时数据目录):
    准备模型文件(临时数据目录)
    (临时数据目录 / "models" / lipsync.MODEL_96).write_bytes(b"fake-96")
    model = lipsync._pick_model()
    assert model is not None
    assert model[1] == 256


def test_crop_box_is_square_and_inside_frame():
    left, top, right, bottom = lipsync._crop_box((186, 8, 167, 235), 512, 640)
    assert right - left == bottom - top
    assert 0 <= left < right <= 512
    assert 0 <= top < bottom <= 640

    # 人脸贴着左上角时也不能越界
    left, top, right, bottom = lipsync._crop_box((0, 0, 50, 50), 512, 640)
    assert right - left == bottom - top
    assert left == 0 and top == 0
    assert right <= 512 and bottom <= 640


def test_talking_crop_box_zooms_small_face():
    """人物太小时，取景框应围绕头部放大到目标占比。"""
    box = lipsync.talking_crop_box((250, 200, 50, 64), 512, 640)
    assert box is not None
    left, top, right, bottom = box
    assert 0 <= left < right <= 512
    assert 0 <= top < bottom <= 640
    # 4:5 画面比例
    assert abs((right - left) / (bottom - top) - 0.8) < 0.02
    # 人脸高度约占裁剪框的 30%
    assert 0.27 <= 64 / (bottom - top) <= 0.33
    # 人脸中心大约在画面纵向 38% 处
    assert 0.30 <= (232 - top) / (bottom - top) <= 0.46


def test_talking_crop_box_keeps_large_face():
    """人脸已经够大时不改变原有构图。"""
    assert lipsync.talking_crop_box((150, 20, 200, 260), 512, 640) is None


def test_talking_crop_box_clamps_to_frame():
    """人脸贴着画面边缘时，取景框也不能越界。"""
    box = lipsync.talking_crop_box((0, 0, 50, 64), 512, 640)
    assert box is not None
    left, top, right, bottom = box
    assert left == 0 and top == 0
    assert right <= 512 and bottom <= 640


def test_blend_mask_only_covers_lower_face():
    mask = lipsync._blend_mask(200, 200)
    assert mask.shape == (200, 200)
    assert float(mask[:60].max()) == 0.0
    assert float(mask[160:190, 60:140].mean()) > 0.5
    assert float(mask.max()) <= 1.0


def test_lipsync_generates_frames_with_fake_session(
    临时数据目录, monkeypatch
):
    """用假会话跑完整预处理和融合，不调用真实模型。"""
    准备模型文件(临时数据目录)
    session = 假会话()
    monkeypatch.setattr(lipsync, "_detect_face", lambda photo: (100, 90, 80, 80))
    monkeypatch.setattr(lipsync, "_load_session", lambda path: session)

    photo = np.zeros((640, 512, 3), dtype=np.uint8)
    sync = lipsync.LipSync(photo)
    assert sync.model_name == "wav2lip_256"

    audio = np.zeros(16000, dtype=np.float32)
    frames = list(sync.frames(audio))

    assert len(frames) == 25
    assert sync.seconds == 1.0
    assert len(frames[0]) == 512 * 640 * 3
    assert session.输入记录
    mel_shape, video_shape = session.输入记录[0]
    assert mel_shape == (1, 1, 80, 16)
    assert video_shape == (1, 6, 256, 256)


def test_lipsync_accepts_96_model_input_names(临时数据目录, monkeypatch):
    """96 模型的输入名是 mel/vid，也应能正确识别。"""
    models = 临时数据目录 / "models"
    models.mkdir(parents=True)
    (models / lipsync.MODEL_96).write_bytes(b"fake-96")
    (models / lipsync.FACE_MODEL).write_bytes(b"fake-yunet")

    class 小会话(假会话):
        def run(self, output_names, feeds):
            return [np.zeros((1, 3, 96, 96), dtype=np.float32)]

    session = 小会话(mel_name="mel", video_name="vid")
    monkeypatch.setattr(lipsync, "_detect_face", lambda photo: (100, 90, 80, 80))
    monkeypatch.setattr(lipsync, "_load_session", lambda path: session)

    sync = lipsync.LipSync(np.zeros((640, 512, 3), dtype=np.uint8))
    assert sync.model_name == "wav2lip_96"
    frames = list(sync.frames(np.zeros(4000, dtype=np.float32)))
    assert len(frames) == 6  # round(0.25 秒 × 25fps)


def test_lipsync_rejects_missing_face(临时数据目录, monkeypatch):
    准备模型文件(临时数据目录)
    monkeypatch.setattr(lipsync, "_detect_face", lambda photo: None)

    with pytest.raises(lipsync.LipSyncUnavailable, match="人脸"):
        lipsync.LipSync(np.zeros((640, 512, 3), dtype=np.uint8))


def test_lipsync_rejects_short_audio(临时数据目录, monkeypatch):
    准备模型文件(临时数据目录)
    session = 假会话()
    monkeypatch.setattr(lipsync, "_detect_face", lambda photo: (100, 90, 80, 80))
    monkeypatch.setattr(lipsync, "_load_session", lambda path: session)

    sync = lipsync.LipSync(np.zeros((640, 512, 3), dtype=np.uint8))
    frames = list(sync.frames(np.zeros(200, dtype=np.float32)))
    assert len(frames) == 1
