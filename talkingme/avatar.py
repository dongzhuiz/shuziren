"""形象模块：still 引擎做轻微动态，wav2lip 引擎按语音对口型。"""

from __future__ import annotations

import os
import subprocess
import tempfile
import wave
from pathlib import Path

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageOps

from talkingme import lipsync, store

# 成片画面尺寸（4:5）和帧率
FRAME_WIDTH = 512
FRAME_HEIGHT = 640
FPS = 25

# 语音固定为 16kHz 单声道，与 voice.py 的输出一致
SAMPLE_RATE = 16000

# 整体缓慢推近：从 1.0 倍到 1.04 倍
BASE_ZOOM_START = 1.0
BASE_ZOOM_END = 1.04

# 说话时的额外放大范围，以及判定“在说话”的音量阈值
SPEECH_ZOOM_MIN = 0.01
SPEECH_ZOOM_MAX = 0.03
SPEECH_LEVEL_THRESHOLD = 0.08

# 音量平滑窗口（帧），避免画面一抖一抖
SMOOTHING_FRAMES = 5

# 可用的数字人引擎：auto 优先口型同步，不可用时退回轻微动态
ENGINES = ("auto", "wav2lip", "still")
# 双人模式额外支持万相云端数字人
DUO_ENGINES = ENGINES + ("wan",)

# 双人成片的两个角色和输出文件
SPEAKERS = ("A", "B")
DUO_OUTPUTS = {
    "A": "duo_avatar_a.mp4",
    "B": "duo_avatar_b.mp4",
}


class AvatarError(Exception):
    """形象处理失败时抛出的异常，消息为中文。"""


def make_talking(
    photo_path: str | Path,
    speech_path: str | Path,
    engine: str = "auto",
) -> dict:
    """按引擎生成形象视频；auto 在口型同步不可用时退回轻微动态。"""
    if engine not in ENGINES:
        raise ValueError("数字人引擎只能是 auto、wav2lip 或 still")

    photo = Path(photo_path)
    speech = Path(speech_path)
    if not photo.is_file():
        raise ValueError("照片文件不存在")
    if not speech.is_file():
        raise ValueError("请先生成语音")

    if engine == "still":
        return make_still(photo, speech)

    base, auto_framed = _prepare_talking_photo(photo)
    audio = _read_speech(speech)
    photo_bgr = np.ascontiguousarray(
        np.asarray(base, dtype=np.uint8)[:, :, ::-1]
    )

    try:
        sync = lipsync.LipSync(photo_bgr)
    except lipsync.LipSyncUnavailable as exc:
        if engine == "wav2lip":
            raise AvatarError(str(exc)) from exc
        # auto：退回照片轻微动态，并把原因带回前端
        result = make_still(photo, speech)
        result["warnings"] = [f"口型同步不可用，已退回轻微动态：{exc}"]
        return result
    except lipsync.LipSyncError as exc:
        raise AvatarError(str(exc)) from exc

    output = store.data_dir() / "avatar.mp4"
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.parent / "avatar.tmp.mp4"
    try:
        _encode(sync.frames(audio), temp)
        os.replace(temp, output)
    except lipsync.LipSyncError as exc:
        temp.unlink(missing_ok=True)
        raise AvatarError(str(exc)) from exc
    except AvatarError:
        temp.unlink(missing_ok=True)
        raise

    warnings = []
    if auto_framed:
        warnings.append(
            "照片中人物较小，已自动放大头部区域，让嘴部更清楚"
        )
    return {
        "video": "avatar.mp4",
        "engine": "wav2lip",
        "model": sync.model_name,
        "seconds": sync.seconds,
        "warnings": warnings,
    }


def make_still(photo_path: str | Path, speech_path: str | Path) -> dict:
    """把照片和语音合成为等长的 512×640 无声视频。"""
    photo = Path(photo_path)
    speech = Path(speech_path)
    if not photo.is_file():
        raise ValueError("照片文件不存在")
    if not speech.is_file():
        raise ValueError("请先生成语音")

    base = _prepare_photo(photo)
    audio = _read_speech(speech)

    output = store.data_dir() / "avatar.mp4"
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.parent / "avatar.tmp.mp4"
    frame_count = _write_still_video(base, audio, temp)
    try:
        os.replace(temp, output)
    except OSError as exc:
        temp.unlink(missing_ok=True)
        raise AvatarError("保存形象视频失败") from exc

    return {
        "video": "avatar.mp4",
        "engine": "still",
        "seconds": round(frame_count / FPS, 3),
        "warnings": [],
    }


def make_duo(
    photo_a: str | Path,
    photo_b: str | Path,
    speech_path: str | Path,
    cues: list[dict],
    engine: str = "auto",
) -> dict:
    """生成双人形象视频：一人说话时动嘴，另一人保持安静倾听。

    返回 A、B 两段等长的 512×640 无声视频。两人的口型只在自己
    的台词时间窗内变化，其余时间使用静态照片。
    """
    if engine not in DUO_ENGINES:
        raise ValueError("双人数字人引擎只能是 auto、wav2lip、still 或 wan")

    photo_paths = {"A": Path(photo_a), "B": Path(photo_b)}
    for key, path in photo_paths.items():
        if not path.is_file():
            raise ValueError(f"角色 {key} 的照片文件不存在")
    speech = Path(speech_path)
    if not speech.is_file():
        raise ValueError("请先生成双人语音")

    if engine == "wan":
        from talkingme import wan as wan_lib

        try:
            return wan_lib.make_duo(
                photo_paths["A"], photo_paths["B"], speech, cues
            )
        except wan_lib.WanError as exc:
            raise AvatarError(str(exc)) from exc

    audio = _read_speech(speech)
    total_seconds = audio.size / SAMPLE_RATE
    total_frames = max(1, round(total_seconds * FPS))

    active: dict[str, list[dict]] = {"A": [], "B": []}
    for cue in cues or []:
        if not isinstance(cue, dict):
            continue
        speaker = str(cue.get("speaker") or "").upper()
        if speaker not in active:
            continue
        try:
            start = float(cue.get("start", 0))
            end = float(cue.get("end", 0))
        except (TypeError, ValueError):
            continue
        start = max(0.0, start)
        end = min(total_seconds, max(start, end))
        if end - start <= 0.01:
            continue
        active[speaker].append(
            {"start": start, "end": end, "text": str(cue.get("text") or "")}
        )
    if not active["A"] and not active["B"]:
        raise ValueError("双人语音时间轴为空，请重新生成语音")

    results: dict[str, dict] = {}
    warnings: list[str] = []
    for speaker in SPEAKERS:
        result = _make_speaker_video(
            photo_paths[speaker],
            audio,
            active[speaker],
            total_frames,
            engine,
            DUO_OUTPUTS[speaker],
        )
        results[speaker] = result
        for warning in result.get("warnings", []):
            warnings.append(f"角色{speaker}：{warning}")

    if photo_paths["A"].resolve() == photo_paths["B"].resolve():
        warnings.append("两个角色使用了同一张照片，画面里会像同一个人。")

    engines = {results["A"]["engine"], results["B"]["engine"]}
    if engines == {"wav2lip"}:
        overall = "wav2lip"
    elif engines == {"still"}:
        overall = "still"
    else:
        overall = "mixed"

    return {
        "a": results["A"],
        "b": results["B"],
        "seconds": round(total_frames / FPS, 3),
        "engine": overall,
        "warnings": warnings,
    }


def _make_speaker_video(
    photo_path: Path,
    audio: np.ndarray,
    cues: list[dict],
    total_frames: int,
    engine: str,
    output_name: str,
) -> dict:
    """为一位角色生成与整段语音等长的形象视频。"""
    output = store.data_dir() / output_name
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.parent / output_name.replace(".mp4", ".tmp.mp4")
    warnings: list[str] = []

    if not cues:
        base = _prepare_photo(photo_path)
        _encode_still(
            base, np.zeros_like(audio), temp, total_frames
        )
        _replace(temp, output)
        return {
            "video": output_name,
            "engine": "still",
            "seconds": round(total_frames / FPS, 3),
            "warnings": ["没有台词，画面保持静止倾听"],
        }

    if engine == "still":
        base = _prepare_photo(photo_path)
        _encode_still(
            base, _mask_audio(audio, cues), temp, total_frames
        )
        _replace(temp, output)
        return {
            "video": output_name,
            "engine": "still",
            "seconds": round(total_frames / FPS, 3),
            "warnings": warnings,
        }

    base, auto_framed = _prepare_talking_photo(photo_path)
    if auto_framed:
        warnings.append("照片中人物较小，已自动放大头部区域，让嘴部更清楚")
    photo_bgr = np.ascontiguousarray(
        np.asarray(base, dtype=np.uint8)[:, :, ::-1]
    )

    try:
        sync = lipsync.LipSync(photo_bgr)
    except lipsync.LipSyncUnavailable as exc:
        if engine == "wav2lip":
            raise AvatarError(str(exc)) from exc
        # auto：这个角色退回轻微动态，另一位角色仍可正常对口型
        _encode_still(
            _prepare_photo(photo_path),
            _mask_audio(audio, cues),
            temp,
            total_frames,
        )
        _replace(temp, output)
        warnings.append(f"口型同步不可用，已退回轻微动态：{exc}")
        return {
            "video": output_name,
            "engine": "still",
            "seconds": round(total_frames / FPS, 3),
            "warnings": warnings,
        }
    except lipsync.LipSyncError as exc:
        raise AvatarError(str(exc)) from exc

    try:
        _encode(
            _talking_duo_frames(sync, base, audio, cues, total_frames),
            temp,
        )
        _replace(temp, output)
    except lipsync.LipSyncError as exc:
        temp.unlink(missing_ok=True)
        raise AvatarError(str(exc)) from exc
    except AvatarError:
        temp.unlink(missing_ok=True)
        raise

    return {
        "video": output_name,
        "engine": "wav2lip",
        "model": sync.model_name,
        "seconds": round(total_frames / FPS, 3),
        "warnings": warnings,
    }


def _mask_audio(audio: np.ndarray, cues: list[dict]) -> np.ndarray:
    """只保留角色自己说话的音频，用来驱动轻微动态的缩放。"""
    masked = np.zeros_like(audio)
    for cue in cues:
        start = max(0, int(round(float(cue["start"]) * SAMPLE_RATE)))
        end = min(len(audio), int(round(float(cue["end"]) * SAMPLE_RATE)))
        if end > start:
            masked[start:end] = audio[start:end]
    return masked


def _cue_frame_bounds(
    cue: dict, total_frames: int
) -> tuple[int, int]:
    """把一句台词的起止时间换算成视频帧范围。"""
    start_frame = int(round(float(cue["start"]) * FPS))
    end_frame = int(round(float(cue["end"]) * FPS))
    start_frame = max(0, min(total_frames, start_frame))
    end_frame = max(start_frame, min(total_frames, end_frame))
    return start_frame, end_frame


def _talking_duo_frames(
    sync: "lipsync.LipSync",
    base: Image.Image,
    audio: np.ndarray,
    cues: list[dict],
    total_frames: int,
):
    """逐帧产出双人形象：说话段用口型帧，其余时间用静态照片。"""
    base_bytes = base.tobytes()
    cursor = 0

    for cue in sorted(cues, key=lambda item: float(item["start"])):
        start_frame, end_frame = _cue_frame_bounds(cue, total_frames)
        if end_frame <= cursor:
            continue
        start_frame = max(start_frame, cursor)
        while cursor < start_frame:
            yield base_bytes
            cursor += 1

        start_sample = max(
            0, int(round(float(cue["start"]) * SAMPLE_RATE))
        )
        end_sample = min(
            len(audio), int(round(float(cue["end"]) * SAMPLE_RATE))
        )
        segment = audio[start_sample:end_sample]
        target = end_frame - start_frame
        produced = 0
        last_frame = None
        if segment.size:
            for frame in sync.frames(segment):
                if produced >= target:
                    break
                yield frame
                last_frame = frame
                produced += 1
                cursor += 1
        while produced < target:
            yield last_frame if last_frame is not None else base_bytes
            produced += 1
            cursor += 1

    while cursor < total_frames:
        yield base_bytes
        cursor += 1


def _encode_still(
    base: Image.Image,
    audio: np.ndarray,
    output: Path,
    total_frames: int | None = None,
) -> int:
    """把照片和（可掩码的）音频编码成轻微动态视频。"""
    if total_frames is None:
        total_frames = max(1, round(audio.size / SAMPLE_RATE * FPS))
    levels = _frame_levels(audio, total_frames)
    zooms = _frame_zooms(levels)
    _encode(_render_frames(base, zooms), output)
    return total_frames


def _write_still_video(
    base: Image.Image, audio: np.ndarray, output: Path
) -> int:
    """单人轻微动态视频：返回帧数。"""
    return _encode_still(base, audio, output)


def _replace(temp: Path, output: Path) -> None:
    """把临时视频原子替换成最终文件。"""
    try:
        os.replace(temp, output)
    except OSError as exc:
        temp.unlink(missing_ok=True)
        raise AvatarError("保存形象视频失败") from exc


def _load_photo(photo_path: str | Path) -> Image.Image:
    """按 EXIF 方向转正照片，返回完整的 RGB 图。"""
    try:
        with Image.open(photo_path) as raw:
            return ImageOps.exif_transpose(raw).convert("RGB")
    except (OSError, ValueError) as exc:
        raise AvatarError("无法读取照片，请确认是有效的图片文件") from exc


def _fit_image(image: Image.Image) -> Image.Image:
    """居中裁成 4:5 并缩放，作为 512×640 的成片画面。"""
    width, height = image.size
    if width <= 0 or height <= 0:
        raise AvatarError("照片尺寸无效")

    target_ratio = FRAME_WIDTH / FRAME_HEIGHT
    if width / height > target_ratio:
        crop_width = max(1, round(height * target_ratio))
        left = (width - crop_width) // 2
        image = image.crop((left, 0, left + crop_width, height))
    else:
        crop_height = max(1, round(width / target_ratio))
        top = (height - crop_height) // 2
        image = image.crop((0, top, width, top + crop_height))

    return image.resize(
        (FRAME_WIDTH, FRAME_HEIGHT), Image.Resampling.LANCZOS
    )


def _prepare_photo(photo_path: str | Path) -> Image.Image:
    """按 EXIF 转正照片，居中裁成 4:5，再缩放到 512×640。"""
    return _fit_image(_load_photo(photo_path))


def _prepare_talking_photo(
    photo_path: str | Path,
) -> tuple[Image.Image, bool]:
    """为口型同步准备画面；人物太小时自动放大头部。

    返回 (画面, 是否自动放大)。自动放大直接从原图裁剪，
    避免先把整张照片缩小到 512×640 再放大人脸造成额外损失。
    """
    image = _load_photo(photo_path)
    width, height = image.size
    if width <= 0 or height <= 0:
        raise AvatarError("照片尺寸无效")

    photo_bgr = np.ascontiguousarray(
        np.asarray(image, dtype=np.uint8)[:, :, ::-1]
    )
    face = lipsync.detect_largest_face(photo_bgr)
    if face is not None:
        box = lipsync.talking_crop_box(face, width, height)
        if box is not None:
            cropped = image.crop(box)
            return (
                cropped.resize(
                    (FRAME_WIDTH, FRAME_HEIGHT),
                    Image.Resampling.LANCZOS,
                ),
                True,
            )

    return _fit_image(image), False


def _read_speech(speech_path: str | Path) -> np.ndarray:
    """读取 16kHz 单声道 PCM WAV，返回 [-1, 1] 的浮点采样。"""
    try:
        with wave.open(str(speech_path), "rb") as wf:
            channels = wf.getnchannels()
            sample_width = wf.getsampwidth()
            sample_rate = wf.getframerate()
            frames = wf.readframes(wf.getnframes())
    except (OSError, wave.Error) as exc:
        raise AvatarError("无法读取语音文件") from exc

    if channels != 1 or sample_width != 2 or sample_rate != SAMPLE_RATE:
        raise AvatarError("语音必须是 16kHz 单声道 WAV，请重新生成语音")

    audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if audio.size == 0:
        raise AvatarError("语音文件为空，请重新生成语音")
    return audio


def _frame_levels(audio: np.ndarray, frame_count: int) -> np.ndarray:
    """按 25fps 切分语音，计算每一帧归一化后的音量。"""
    hop = SAMPLE_RATE // FPS
    needed = frame_count * hop
    if audio.size < needed:
        audio = np.pad(audio, (0, needed - audio.size))
    else:
        audio = audio[:needed]

    frames = audio.reshape(frame_count, hop)
    rms = np.sqrt(np.mean(frames**2, axis=1))
    peak = float(np.max(rms))
    if peak < 1e-6:
        return np.zeros(frame_count, dtype=np.float32)
    return np.clip(rms / peak, 0.0, 1.0).astype(np.float32)


def _smooth(values: np.ndarray) -> np.ndarray:
    """用移动平均平滑一维数组，边缘按最近值延展。"""
    window = min(SMOOTHING_FRAMES, len(values))
    if window <= 1:
        return values
    kernel = np.ones(window, dtype=np.float32) / window
    left = window // 2
    right = window - 1 - left
    padded = np.pad(values, (left, right), mode="edge")
    return np.convolve(padded, kernel, mode="valid")


def _frame_zooms(levels: np.ndarray) -> np.ndarray:
    """计算每帧的缩放倍数：整体慢推，说话时额外放大 1%～3%。"""
    count = len(levels)
    base = np.linspace(BASE_ZOOM_START, BASE_ZOOM_END, count, dtype=np.float32)
    speaking = levels >= SPEECH_LEVEL_THRESHOLD
    extra = np.where(
        speaking,
        SPEECH_ZOOM_MIN + (SPEECH_ZOOM_MAX - SPEECH_ZOOM_MIN) * levels,
        0.0,
    ).astype(np.float32)
    # 平滑后再限制一次范围，保证放大不超过 3%
    extra = np.clip(_smooth(extra), 0.0, SPEECH_ZOOM_MAX)
    return base + extra


def _render_frames(base: Image.Image, zooms: np.ndarray):
    """按每帧缩放倍数裁出 512×640 画面，逐帧产出 RGB 字节。"""
    for zoom in zooms:
        scaled_w = max(FRAME_WIDTH, int(round(FRAME_WIDTH * float(zoom))))
        scaled_h = max(
            FRAME_HEIGHT,
            int(round(scaled_w * FRAME_HEIGHT / FRAME_WIDTH)),
        )
        resized = base.resize(
            (scaled_w, scaled_h), Image.Resampling.BILINEAR
        )
        left = (scaled_w - FRAME_WIDTH) // 2
        top = (scaled_h - FRAME_HEIGHT) // 2
        frame = resized.crop(
            (left, top, left + FRAME_WIDTH, top + FRAME_HEIGHT)
        )
        yield frame.tobytes()


def _encode(frames, output_path: str | Path) -> None:
    """把 RGB 帧通过管道送给 FFmpeg，编码成 H.264 MP4（无声音）。"""
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-y",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{FRAME_WIDTH}x{FRAME_HEIGHT}",
        "-r",
        str(FPS),
        "-i",
        "-",
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(output_path),
    ]

    # stderr 写临时文件，避免 FFmpeg 输出占满管道导致编码卡死
    with tempfile.TemporaryFile() as error_file:
        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=error_file,
            )
        except OSError as exc:
            raise AvatarError("无法启动 FFmpeg 编码视频") from exc

        assert process.stdin is not None
        try:
            for frame in frames:
                process.stdin.write(frame)
        except (BrokenPipeError, OSError) as exc:
            process.kill()
            process.wait()
            raise AvatarError("FFmpeg 编码视频失败") from exc
        except Exception:
            # 逐帧生成出错时也要结束 FFmpeg，避免留下孤儿进程
            process.kill()
            process.wait()
            raise
        finally:
            try:
                process.stdin.close()
            except OSError:
                pass

        try:
            returncode = process.wait(timeout=300)
        except subprocess.TimeoutExpired as exc:
            process.kill()
            process.wait()
            raise AvatarError("FFmpeg 编码视频超时") from exc

        if returncode != 0:
            error_file.seek(0)
            detail = error_file.read().decode("utf-8", "replace").strip()
            suffix = f"：{detail[-200:]}" if detail else ""
            raise AvatarError(f"FFmpeg 编码视频失败{suffix}")

    if not Path(output_path).is_file() or Path(output_path).stat().st_size == 0:
        raise AvatarError("FFmpeg 没有生成视频文件")
