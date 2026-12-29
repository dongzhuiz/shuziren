"""口型同步模块：用 Wav2Lip ONNX 模型让照片跟着语音张嘴。"""

from __future__ import annotations

import threading
from functools import lru_cache
from pathlib import Path

import numpy as np

from talkingme import store

# 口型同步依赖只在生成视频时用到；缺失时由 available() 给出中文提示
try:
    import cv2
    import onnxruntime
except ImportError as exc:  # pragma: no cover - 由 available() 覆盖
    cv2 = None
    onnxruntime = None
    _IMPORT_ERROR = str(exc)
else:
    _IMPORT_ERROR = ""

# 模型文件：优先 256×256（清晰），没有时退回 96×96（更快）
MODEL_256 = "wav2lip_256.onnx"
MODEL_96 = "wav2lip_96.onnx"
FACE_MODEL = "face_detection_yunet_2023mar.onnx"

# 音频特征参数，与 Wav2Lip 训练时保持一致
SAMPLE_RATE = 16000
FPS = 25
N_FFT = 800
HOP_SIZE = 200
WIN_SIZE = 800
NUM_MELS = 80
MEL_STEP = 16
PREEMPHASIS = 0.97
FMIN = 55
FMAX = 7600
MIN_LEVEL_DB = -100.0
REF_LEVEL_DB = 20.0
MAX_ABS_VALUE = 4.0

# 人脸裁剪：以人脸框中心取正方形，略放大以保住下巴
CROP_SCALE = 1.06

# 自动取景：人物太小时围绕头部裁剪放大，保证嘴部在画面里看得清
# 目标人脸高度占画面的比例，以及人脸中心在取景框中的纵向位置
TARGET_FACE_RATIO = 0.30
FACE_CENTER_Y_RATIO = 0.38
# 数字人画面固定为 4:5（与 avatar.py 的 512×640 一致）
TALKING_ASPECT = 4.0 / 5.0

# 融合区域：只替换嘴唇和下巴，眼睛、头发和背景保持原图的清晰度
MASK_CENTER_Y = 0.72
MASK_RADIUS_X = 0.42
MASK_RADIUS_Y = 0.40
MASK_TOP_CUT = 0.50
MASK_BLUR_RATIO = 0.035


class LipSyncError(Exception):
    """口型同步失败时抛出的异常，消息为中文。"""


class LipSyncUnavailable(LipSyncError):
    """缺少依赖、模型或可用人脸时抛出，可安全退回照片轻微动态。"""


def models_dir() -> Path:
    """口型模型统一放在 data/models/，不进入版本库。"""
    return store.data_dir() / "models"


def available() -> tuple[bool, str]:
    """检查依赖和模型是否齐全，返回 (是否可用, 中文原因)。"""
    if cv2 is None or onnxruntime is None:
        detail = f"（{_IMPORT_ERROR}）" if _IMPORT_ERROR else ""
        return False, (
            "缺少口型同步依赖，请先安装 opencv-python-headless 和 "
            f"onnxruntime{detail}"
        )
    if _pick_model() is None:
        return False, "缺少 Wav2Lip 模型文件，请按 README 下载到 data/models/"
    if not (models_dir() / FACE_MODEL).is_file():
        return False, "缺少人脸检测模型，请按 README 下载到 data/models/"
    return True, ""


def _pick_model() -> tuple[Path, int] | None:
    """按 256、96 的顺序找可用的 Wav2Lip 模型。"""
    for name, size in ((MODEL_256, 256), (MODEL_96, 96)):
        path = models_dir() / name
        if path.is_file() and path.stat().st_size > 0:
            return path, size
    return None


# 同一个模型只加载一次；多个请求共用推理会话
_SESSIONS: dict[str, object] = {}
_SESSION_LOCK = threading.Lock()


def _load_session(model_path: Path):
    """加载并缓存 ONNX 推理会话，只使用 CPU。"""
    key = str(Path(model_path).resolve())
    with _SESSION_LOCK:
        session = _SESSIONS.get(key)
        if session is None:
            options = onnxruntime.SessionOptions()
            options.graph_optimization_level = (
                onnxruntime.GraphOptimizationLevel.ORT_ENABLE_ALL
            )
            session = onnxruntime.InferenceSession(
                key,
                sess_options=options,
                providers=["CPUExecutionProvider"],
            )
            _SESSIONS[key] = session
    return session


@lru_cache(maxsize=1)
def _mel_basis() -> np.ndarray:
    """80 维 mel 滤波器组（librosa 默认 Slaney 归一化）。"""
    import librosa

    return librosa.filters.mel(
        sr=SAMPLE_RATE,
        n_fft=N_FFT,
        n_mels=NUM_MELS,
        fmin=FMIN,
        fmax=FMAX,
    ).astype(np.float32)


def mel_spectrogram(audio: np.ndarray) -> np.ndarray:
    """按 Wav2Lip 的预处理提取 80 维 mel，数值落在 [-4, 4]。

    关键点是“对称归一化”：先算 dB，再映射到 [-4, 4]。
    如果只归一化到 [0, 1]，模型的嘴形几乎不会动。
    """
    try:
        import librosa
        from scipy.signal import lfilter
    except ImportError as exc:  # pragma: no cover - 依赖由 requirements 保证
        raise LipSyncUnavailable(
            "缺少 librosa 或 scipy，请先安装依赖"
        ) from exc

    samples = np.asarray(audio, dtype=np.float32).reshape(-1)
    if samples.size == 0:
        return np.full((NUM_MELS, 0), -MAX_ABS_VALUE, dtype=np.float32)

    # 预加重和短时傅里叶变换都使用 Wav2Lip 的训练参数
    emphasized = lfilter([1.0, -PREEMPHASIS], [1.0], samples)
    spectrum = np.abs(
        librosa.stft(
            y=emphasized,
            n_fft=N_FFT,
            hop_length=HOP_SIZE,
            win_length=WIN_SIZE,
        )
    )
    mel_power = np.maximum(1e-5, _mel_basis() @ spectrum)
    db = REF_LEVEL_DB * np.log10(mel_power) - REF_LEVEL_DB
    normalized = (
        (db - MIN_LEVEL_DB)
        / (-MIN_LEVEL_DB)
        * (2.0 * MAX_ABS_VALUE)
        - MAX_ABS_VALUE
    )
    return np.clip(
        normalized, -MAX_ABS_VALUE, MAX_ABS_VALUE
    ).astype(np.float32)


def _detect_face(photo_bgr: np.ndarray) -> tuple[float, float, float, float] | None:
    """用 OpenCV YuNet 找最大的一张脸，返回 (x, y, 宽, 高)。"""
    model_path = models_dir() / FACE_MODEL
    height, width = photo_bgr.shape[:2]
    try:
        detector = cv2.FaceDetectorYN.create(
            str(model_path), "", (width, height), 0.6, 0.3, 5000
        )
    except Exception as exc:
        raise LipSyncError("无法初始化人脸检测模型，请检查模型文件") from exc

    try:
        _, faces = detector.detect(photo_bgr)
    except Exception as exc:
        raise LipSyncError("人脸检测失败，请换一张照片重试") from exc

    if faces is None or len(faces) == 0:
        return None
    best = max(faces, key=lambda item: float(item[2]) * float(item[3]))
    x, y, w, h = (float(value) for value in best[:4])
    if w <= 1 or h <= 1:
        return None
    return x, y, w, h


def detect_largest_face(
    photo_bgr: np.ndarray,
) -> tuple[float, float, float, float] | None:
    """供取景使用的人脸检测：没有检测到或模型不可用时返回 None。"""
    try:
        return _detect_face(photo_bgr)
    except Exception:
        # 取景不是必需步骤；模型问题交给后面的 LipSync 给出明确提示
        return None


def _crop_box(
    rect: tuple[float, float, float, float],
    width: int,
    height: int,
    scale: float = CROP_SCALE,
) -> tuple[int, int, int, int]:
    """以人脸框中心取一个尽量大的正方形，并保证不越出画面。"""
    x, y, w, h = (float(value) for value in rect)
    if w <= 1 or h <= 1:
        raise LipSyncError("人脸检测结果无效，请换一张正脸照片")

    side = int(round(max(w, h) * scale))
    side = max(2, min(side, width, height))

    center_x = x + w / 2.0
    # 略向下偏移，给下巴和嘴部多留一点空间
    center_y = y + h / 2.0 + side * 0.02
    left = int(round(center_x - side / 2.0))
    top = int(round(center_y - side / 2.0))
    left = max(0, min(left, width - side))
    top = max(0, min(top, height - side))
    return left, top, left + side, top + side


def talking_crop_box(
    rect: tuple[float, float, float, float],
    width: int,
    height: int,
) -> tuple[int, int, int, int] | None:
    """为口型同步计算 4:5 取景框；人物已经够大时返回 None。

    全身照里人脸往往只有几十像素，直接沿用整张照片会让嘴部小到看不见。
    这里按目标人脸占比围绕头部取景，再交给 LipSync 放大处理。
    """
    x, y, w, h = (float(value) for value in rect)
    if w <= 1 or h <= 1 or width <= 0 or height <= 0:
        return None
    if h >= height * TARGET_FACE_RATIO:
        return None

    crop_h = h / TARGET_FACE_RATIO
    crop_w = crop_h * TALKING_ASPECT
    if crop_h > height:
        crop_h = float(height)
        crop_w = crop_h * TALKING_ASPECT
    if crop_w > width:
        crop_w = float(width)
        crop_h = crop_w / TALKING_ASPECT

    # 取景框已经接近整张图时，沿用原来的居中裁剪即可
    if crop_w >= width - 1 and crop_h >= height - 1:
        return None

    center_x = x + w / 2.0
    left = center_x - crop_w / 2.0
    top = y + h / 2.0 - crop_h * FACE_CENTER_Y_RATIO
    left = max(0.0, min(left, width - crop_w))
    top = max(0.0, min(top, height - crop_h))

    left_i = int(round(left))
    top_i = int(round(top))
    right_i = min(width, int(round(left + crop_w)))
    bottom_i = min(height, int(round(top + crop_h)))
    if right_i - left_i < 16 or bottom_i - top_i < 16:
        return None
    return left_i, top_i, right_i, bottom_i


def _blend_mask(height: int, width: int) -> np.ndarray:
    """生成下半张脸的羽化遮罩：只替换嘴和下巴，上半张脸不动。"""
    mask = np.zeros((height, width), dtype=np.float32)
    cv2.ellipse(
        mask,
        (width // 2, int(height * MASK_CENTER_Y)),
        (int(width * MASK_RADIUS_X), int(height * MASK_RADIUS_Y)),
        0,
        0,
        360,
        1.0,
        -1,
    )
    mask[: int(height * MASK_TOP_CUT), :] = 0.0
    sigma = max(2.0, width * MASK_BLUR_RATIO)
    return cv2.GaussianBlur(mask, (0, 0), sigmaX=sigma)


def _make_video_input(
    photo_bgr: np.ndarray,
    box: tuple[int, int, int, int],
    size: int,
) -> np.ndarray:
    """裁剪人脸，遮住下半张脸，与原图拼成模型需要的 6 通道输入。"""
    left, top, right, bottom = box
    crop = cv2.resize(
        photo_bgr[top:bottom, left:right],
        (size, size),
        interpolation=cv2.INTER_LINEAR,
    )
    masked = crop.copy()
    masked[size // 2 :] = 0
    stacked = np.concatenate((masked, crop), axis=2).astype(np.float32)
    stacked /= 255.0
    return stacked.transpose(2, 0, 1)[None, ...]


def _input_names(session) -> tuple[str, str]:
    """兼容不同导出的输入名：mel/mel_spectrogram、vid/video_frames。"""
    names = [item.name for item in session.get_inputs()]
    mel_name = next(
        (name for name in names if "mel" in name.lower()),
        names[0] if names else "mel",
    )
    video_name = next(
        (name for name in names if name != mel_name),
        names[1] if len(names) > 1 else "vid",
    )
    return mel_name, video_name


class LipSync:
    """一张照片 + 一段 16kHz 语音，逐帧生成带口型的 RGB 画面。"""

    def __init__(self, photo_bgr: np.ndarray):
        ok, reason = available()
        if not ok:
            raise LipSyncUnavailable(reason)

        if (
            photo_bgr.ndim != 3
            or photo_bgr.shape[2] != 3
            or photo_bgr.shape[0] < 64
            or photo_bgr.shape[1] < 64
        ):
            raise LipSyncError("照片格式不正确，请重新上传")

        model = _pick_model()
        assert model is not None
        self.model_path, self.size = model
        self.model_name = f"wav2lip_{self.size}"
        self.seconds = 0.0

        face = _detect_face(photo_bgr)
        if face is None:
            raise LipSyncUnavailable(
                "没有检测到清晰的人脸，请换一张正面照片，"
                "或改用“轻微动态”"
            )

        height, width = photo_bgr.shape[:2]
        self.box = _crop_box(face, width, height)
        try:
            self.session = _load_session(self.model_path)
        except Exception as exc:
            raise LipSyncUnavailable(
                "加载口型模型失败，请确认模型文件完整"
            ) from exc

        self._mel_name, self._video_name = _input_names(self.session)
        self._photo = photo_bgr.copy()
        self._video_input = _make_video_input(self._photo, self.box, self.size)
        left, top, right, bottom = self.box
        self._mask = _blend_mask(bottom - top, right - left)

    def frames(self, audio: np.ndarray):
        """按 25fps 生成与语音等长的 RGB 帧字节串。"""
        samples = np.asarray(audio, dtype=np.float32).reshape(-1)
        if samples.size == 0:
            raise LipSyncError("语音文件为空，请重新生成语音")

        mel = mel_spectrogram(samples)
        frame_count = max(1, round(samples.size / SAMPLE_RATE * FPS))
        self.seconds = round(frame_count / FPS, 3)
        left, top, right, bottom = self.box

        for index in range(frame_count):
            start = int(index * NUM_MELS / FPS)
            start = max(0, min(start, mel.shape[1] - MEL_STEP))
            chunk = mel[:, start : start + MEL_STEP]
            if chunk.shape[1] < MEL_STEP:
                # 语音太短时用最后一列补齐，保证输入尺寸固定
                pad = MEL_STEP - chunk.shape[1]
                chunk = np.pad(chunk, ((0, 0), (0, pad)), mode="edge")

            prediction = self._infer(chunk)
            frame = self._photo.copy()
            face_region = frame[top:bottom, left:right].astype(np.float32)
            prediction = cv2.resize(
                prediction,
                (right - left, bottom - top),
                interpolation=cv2.INTER_LINEAR,
            )
            alpha = self._mask[..., None]
            blended = face_region * (1.0 - alpha) + prediction * alpha
            frame[top:bottom, left:right] = np.clip(
                blended, 0, 255
            ).astype(np.uint8)
            yield cv2.cvtColor(frame, cv2.COLOR_BGR2RGB).tobytes()

    def _infer(self, chunk: np.ndarray) -> np.ndarray:
        """推理一帧，返回与模型尺寸一致的 BGR 图像（0～255）。"""
        feeds = {
            self._mel_name: chunk[None, None, :, :].astype(np.float32),
            self._video_name: self._video_input,
        }
        try:
            outputs = self.session.run(None, feeds)
        except Exception as exc:
            raise LipSyncError(
                "口型同步推理失败，请重试或改用“轻微动态”"
            ) from exc

        if not outputs:
            raise LipSyncError("口型模型没有输出画面")
        prediction = np.asarray(outputs[0])
        if prediction.ndim != 4 or prediction.shape[0] < 1:
            raise LipSyncError("口型模型输出格式不正确")

        # 模型输出为 BGR、0～1，转换为 HWC 的 0～255
        image = prediction[0].transpose(1, 2, 0)
        return np.clip(image, 0.0, 1.0) * 255.0
