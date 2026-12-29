"""声音模块：分析录音音色，并把讲稿朗读成 data/speech.wav。"""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import tempfile
import urllib.error
import urllib.request
import wave
from pathlib import Path

import imageio_ffmpeg
import librosa
import numpy as np

from talkingme import store

# 合成音频的采样率、分析帧移和句间停顿
SAMPLE_RATE = 16000
HOP_LENGTH = 160
PAUSE_SECONDS = 0.3

# 音高和语速的基准值
PITCH_THRESHOLD_HZ = 165.0
BASE_SPEED_CPS = 4.2

# 可选的两把系统音色
VOICE_MALE = "zh-CN-YunxiNeural"
VOICE_FEMALE = "zh-CN-XiaoxiaoNeural"

# 百炼 Qwen3-TTS 模型与可选音色；qwen: 前缀用于和 edge-tts 音色区分
QWEN_TTS_MODEL = "qwen3-tts-flash"
QWEN_TTS_PRICE_PER_10K = 0.8  # 元/万字符，按输入文本计费
QWEN_VOICES = {
    "qwen:Ethan": "晨煦 · 男声（百炼）",
    "qwen:Serena": "苏瑶 · 女声（百炼）",
    "qwen:Neil": "新闻主播 · 男声（百炼）",
    "qwen:Cherry": "芊悦 · 女声（百炼）",
}

# 双人模式可选音色：两位角色应使用不同声音
DUO_VOICES = {
    **QWEN_VOICES,
    "zh-CN-XiaoxiaoNeural": "晓晓 · 女声（edge-tts）",
    "zh-CN-YunxiNeural": "云希 · 男声（edge-tts）",
    "zh-CN-YunjianNeural": "云健 · 男声（edge-tts）",
    "zh-CN-XiaoyiNeural": "晓伊 · 女声（edge-tts）",
}
DUO_DEFAULT_VOICES = {
    "A": "qwen:Ethan",
    "B": "qwen:Serena",
}

# 音高检测范围
FMIN_HZ = 65
FMAX_HZ = 400

# 中文字符、英文字母和数字计入朗读字数，标点和空白不计
_CHAR_RE = re.compile(r"[一-鿿A-Za-z0-9]")


class VoiceError(Exception):
    """声音处理失败时抛出的异常，消息为中文。"""


def count_chars(text: str) -> int:
    """统计真正读出来的字数（中文、英文、数字）。"""
    return len(_CHAR_RE.findall(text or ""))


def tts_params(voice: dict | None) -> dict:
    """根据音高和语速选择音色，并计算 rate / pitch 参数。"""
    data = voice or {}
    pitch = float(data.get("pitch_hz") or PITCH_THRESHOLD_HZ)
    speed = float(data.get("speed_cps") or BASE_SPEED_CPS)

    voice_name = VOICE_MALE if pitch < PITCH_THRESHOLD_HZ else VOICE_FEMALE

    # 语速比例，例如 4.62 字/秒相对 4.2 快 10%
    rate_pct = round((speed / BASE_SPEED_CPS - 1.0) * 100)
    rate_pct = max(-50, min(100, rate_pct))

    # 音高差相对 165Hz 基准，并限制在合理范围
    pitch_offset = round(pitch - PITCH_THRESHOLD_HZ)
    pitch_offset = max(-50, min(50, pitch_offset))

    return {
        "voice": voice_name,
        "rate": f"{rate_pct:+d}%",
        "pitch": f"{pitch_offset:+d}Hz",
    }


def analyze(audio_path: str | Path, text: str) -> dict:
    """分析录音的平均音高（Hz）和语速（字/秒）。"""
    path = Path(audio_path)
    if not path.is_file():
        raise ValueError("录音文件不存在")

    chars = count_chars(text)
    if chars == 0:
        raise ValueError("朗读文字为空")

    with tempfile.TemporaryDirectory(prefix="talkingme_voice_") as tmp:
        wav_path = Path(tmp) / "reference.wav"
        _convert_to_wav_16k(path, wav_path)
        try:
            samples, sr = librosa.load(
                str(wav_path), sr=SAMPLE_RATE, mono=True
            )
            f0, voiced_flag, _ = librosa.pyin(
                samples,
                fmin=FMIN_HZ,
                fmax=FMAX_HZ,
                sr=sr,
                hop_length=HOP_LENGTH,
            )
        except Exception as exc:
            raise VoiceError("无法分析录音，请确认文件是有效音频") from exc

    voiced = np.isfinite(f0) & voiced_flag
    if not np.any(voiced):
        raise VoiceError("录音中没有检测到人声")

    voiced_seconds = float(np.sum(voiced) * HOP_LENGTH / sr)
    if voiced_seconds <= 0:
        raise VoiceError("无法计算录音的有声时长")

    pitch = float(np.mean(f0[voiced]))
    speed = chars / voiced_seconds

    return {
        "pitch_hz": round(pitch, 1),
        "speed_cps": round(speed, 2),
        "voiced_sec": round(voiced_seconds, 2),
        "chars": chars,
    }


def speak(
    script: dict | None = None,
    voice: dict | None = None,
    engine: str = "auto",
) -> dict:
    """把讲稿逐句合成，拼成 data/speech.wav，并返回字幕时间轴。

    engine 可选 auto（优先 edge-tts，失败退回系统语音）、edge 或 system。
    """
    if engine not in ("auto", "edge", "system"):
        raise ValueError("语音引擎只能是 auto、edge 或 system")

    state = store.read()
    script_data = script if script is not None else state.get("script")
    voice_data = voice if voice is not None else state.get("voice")

    if not isinstance(script_data, dict):
        raise ValueError("请先生成讲稿")
    # 系统语音不需要音色参数，可以不先分析录音
    if not voice_data and engine != "system":
        raise ValueError("请先分析录音音色")

    sentences = [
        str(item).strip()
        for item in script_data.get("sentences", [])
        if str(item).strip()
    ]
    if not sentences:
        raise ValueError("讲稿没有可朗读的句子")

    output_path = store.data_dir() / "speech.wav"
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="talkingme_speech_") as tmp:
        workdir = Path(tmp)
        segment_paths, engine_name, warnings = _synthesize_segments(
            sentences, voice_data, workdir, engine
        )
        if len(segment_paths) != len(sentences):
            raise VoiceError("语音合成结果数量与讲稿句子不一致")

        segments = [_read_wav_16k_mono(path) for path in segment_paths]
        pause = np.zeros(int(SAMPLE_RATE * PAUSE_SECONDS), dtype=np.float32)

        pieces: list[np.ndarray] = []
        cues: list[dict] = []
        cursor = 0  # 当前采样点位置
        for i, samples in enumerate(segments):
            if len(samples) == 0:
                raise VoiceError(f"第 {i + 1} 句没有生成有效声音")
            start = cursor / SAMPLE_RATE
            end = (cursor + len(samples)) / SAMPLE_RATE
            cues.append(
                {
                    "text": sentences[i],
                    "start": round(start, 3),
                    "end": round(end, 3),
                }
            )
            pieces.append(samples)
            cursor += len(samples)
            if i < len(segments) - 1:
                pieces.append(pause)
                cursor += len(pause)

        audio = np.concatenate(pieces)
        duration = round(len(audio) / SAMPLE_RATE, 3)
        # 最后一句结束时没有额外停顿，这里再对齐一次，保证与 wav 时长一致
        cues[-1]["end"] = duration
        _write_wav_16k(output_path, audio)

    return {
        "path": "speech.wav",
        "duration": duration,
        "cues": cues,
        "engine": engine_name,
        "warnings": warnings,
    }


def speak_dialogue(
    script: dict,
    voices: dict | None = None,
    engine: str = "auto",
    voice_data: dict | None = None,
) -> dict:
    """把双人对话逐句合成到 data/duo_speech.wav，并返回带说话人的时间轴。

    A、B 两个角色分别使用 voices 里指定的音色；系统语音只有一种音色，
    因此使用系统语音时两位角色声音会相同，并在 warnings 中说明。
    """
    if engine not in ("auto", "edge", "system"):
        raise ValueError("语音引擎只能是 auto、edge 或 system")
    if not isinstance(script, dict):
        raise ValueError("请先生成双人对话")

    lines: list[dict] = []
    for item in script.get("lines") or []:
        if not isinstance(item, dict):
            continue
        speaker = str(item.get("speaker") or "").strip().upper()
        text = str(item.get("text") or "").strip()
        if speaker not in ("A", "B") or not text:
            continue
        lines.append({"speaker": speaker, "text": text})
    if not lines:
        raise ValueError("双人对话没有可朗读的台词")

    pair = dict(DUO_DEFAULT_VOICES)
    if isinstance(voices, dict):
        for key in ("A", "B"):
            value = voices.get(key)
            if isinstance(value, str) and value.strip():
                pair[key] = value.strip()
    for key, value in pair.items():
        if value not in DUO_VOICES:
            raise ValueError(f"角色 {key} 的音色不在可选范围内")

    output_path = store.data_dir() / "duo_speech.wav"
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="talkingme_dialogue_") as tmp:
        workdir = Path(tmp)
        segment_paths, engine_name, warnings = _synthesize_dialogue_segments(
            lines, pair, voice_data, workdir, engine
        )
        if len(segment_paths) != len(lines):
            raise VoiceError("语音合成结果数量与对话台词不一致")

        segments = [_read_wav_16k_mono(path) for path in segment_paths]
        pause = np.zeros(int(SAMPLE_RATE * PAUSE_SECONDS), dtype=np.float32)

        pieces: list[np.ndarray] = []
        cues: list[dict] = []
        cursor = 0
        for i, samples in enumerate(segments):
            if len(samples) == 0:
                raise VoiceError(f"第 {i + 1} 句没有生成有效声音")
            start = cursor / SAMPLE_RATE
            end = (cursor + len(samples)) / SAMPLE_RATE
            cues.append(
                {
                    "text": lines[i]["text"],
                    "speaker": lines[i]["speaker"],
                    "start": round(start, 3),
                    "end": round(end, 3),
                }
            )
            pieces.append(samples)
            cursor += len(samples)
            if i < len(segments) - 1:
                pieces.append(pause)
                cursor += len(pause)

        audio = np.concatenate(pieces)
        duration = round(len(audio) / SAMPLE_RATE, 3)
        cues[-1]["end"] = duration
        _write_wav_16k(output_path, audio)

    if pair["A"] == pair["B"]:
        warnings.append("两位角色使用了相同音色，建议换成不同声音。")
    if engine_name == "pyttsx3":
        warnings.append(
            "系统语音只有一种音色，两位角色的声音会相同；"
            "建议使用 edge-tts 生成双人语音。"
        )

    return {
        "path": "duo_speech.wav",
        "duration": duration,
        "cues": cues,
        "engine": engine_name,
        "voices": pair,
        "warnings": warnings,
    }


def _qwen_api_key() -> str:
    """读取百炼 Key：优先环境变量，其次 data/secrets.json。"""
    key = os.environ.get("DASHSCOPE_API_KEY", "").strip()
    if key:
        return key
    path = store.data_dir() / "secrets.json"
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            raise VoiceError("data/secrets.json 格式错误，无法读取百炼配置") from exc
        if isinstance(data, dict):
            for field in ("DASHSCOPE_API_KEY", "dashscope_api_key"):
                value = data.get(field)
                if isinstance(value, str) and value.strip():
                    return value.strip()
    raise VoiceError(
        "未配置 DASHSCOPE_API_KEY，无法使用百炼语音；"
        "请在环境变量或 data/secrets.json 中配置"
    )


def _qwen_cost_warning(texts: list[str]) -> str:
    """按官方计费规则估算本次字符数和费用：汉字 2 字符，其余 1 字符。"""
    chars = 0
    for text in texts:
        for ch in text:
            chars += 2 if "一" <= ch <= "鿿" else 1
    fee = chars / 10000 * QWEN_TTS_PRICE_PER_10K
    return f"百炼语音按字符计费：本次约 {chars} 字符，约 ¥{fee:.2f}。"


def _synthesize_qwen_lines(
    texts: list[str], voice_ids: list[str], workdir: Path
) -> list[Path]:
    """逐句调用百炼 Qwen3-TTS，下载音频到临时目录。"""
    try:
        import dashscope
    except ImportError as exc:
        raise VoiceError("缺少 dashscope 依赖，请先安装 dashscope") from exc
    api_key = _qwen_api_key()
    paths: list[Path] = []
    for i, (text, voice_id) in enumerate(zip(texts, voice_ids)):
        voice_name = voice_id.split(":", 1)[1] if ":" in voice_id else voice_id
        try:
            response = dashscope.MultiModalConversation.call(
                api_key=api_key,
                model=QWEN_TTS_MODEL,
                text=text,
                voice=voice_name,
                language_type="Chinese",
                stream=False,
            )
        except Exception as exc:
            raise VoiceError(f"百炼语音调用失败：{str(exc)[:200]}") from exc
        status = getattr(response, "status_code", None)
        output = getattr(response, "output", None)
        audio = getattr(output, "audio", None) if output is not None else None
        url = getattr(audio, "url", None) if audio is not None else None
        if status != 200 or not isinstance(url, str) or not url:
            message = getattr(response, "message", "") or "未知错误"
            raise VoiceError(f"百炼语音合成失败：{message}")
        raw = workdir / f"qwen_{i}.wav"
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": "Mozilla/5.0"}
            )
            with urllib.request.urlopen(request, timeout=120) as stream:
                raw.write_bytes(stream.read())
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise VoiceError("下载百炼语音失败，请检查网络后重试") from exc
        if not raw.is_file() or raw.stat().st_size == 0:
            raise VoiceError("百炼语音返回了空音频")
        paths.append(raw)
    return paths


def _synthesize_dialogue_segments(
    lines: list[dict],
    voices: dict,
    voice_data: dict | None,
    workdir: Path,
    engine: str = "auto",
) -> tuple[list[Path], str, list[str]]:
    """按每句的说话人选择音色，合成双人对话。"""
    texts = [line["text"] for line in lines]
    voice_ids = [str(voices[line["speaker"]]) for line in lines]
    qwen_flags = [voice_id.startswith("qwen:") for voice_id in voice_ids]
    if any(qwen_flags) and not all(qwen_flags):
        raise ValueError("两位角色不能混用百炼和 edge-tts 音色")
    base_params = tts_params(voice_data)
    params_list = []
    for line in lines:
        params_list.append(
            {
                "voice": voices[line["speaker"]],
                "rate": base_params["rate"],
                # B 角色回到基准音高，避免两个角色都用录音人的音高
                "pitch": base_params["pitch"]
                if line["speaker"] == "A"
                else "+0Hz",
            }
        )

    if engine == "system":
        try:
            raw_paths = _synthesize_pyttsx3(texts, workdir)
        except Exception as exc:
            raise VoiceError(
                "系统语音合成失败，请检查 Windows 语音是否可用"
            ) from exc
        engine_name = "pyttsx3"
        warnings: list[str] = []
    elif all(qwen_flags):
        try:
            raw_paths = _synthesize_qwen_lines(texts, voice_ids, workdir)
            engine_name = "qwen3-tts-flash"
            warnings = [_qwen_cost_warning(texts)]
        except Exception as exc:
            if engine != "auto":
                raise VoiceError(f"百炼语音合成失败：{exc}") from exc
            # 没有 Key 或网络失败时，auto 模式退回系统语音，保证功能可用
            try:
                raw_paths = _synthesize_pyttsx3(texts, workdir)
            except Exception as fallback_exc:
                raise VoiceError(
                    "语音合成失败：百炼语音与系统语音均不可用"
                ) from fallback_exc
            engine_name = "pyttsx3"
            warnings = [
                f"百炼语音不可用，已改用 Windows 系统语音：{str(exc)[:200]}"
            ]
    elif engine == "edge":
        try:
            raw_paths = _synthesize_edge_lines(
                texts, params_list, workdir
            )
        except Exception as exc:
            raise VoiceError("edge-tts 合成失败，请检查网络后重试") from exc
        engine_name = "edge-tts"
        warnings = []
    else:
        try:
            raw_paths = _synthesize_edge_lines(
                texts, params_list, workdir
            )
            engine_name = "edge-tts"
            warnings = []
        except Exception:
            try:
                raw_paths = _synthesize_pyttsx3(texts, workdir)
            except Exception as exc:
                raise VoiceError(
                    "语音合成失败：edge-tts 与系统语音均不可用"
                ) from exc
            engine_name = "pyttsx3"
            warnings = ["edge-tts 联网失败，已改用 Windows 系统语音。"]

    converted: list[Path] = []
    for i, raw_path in enumerate(raw_paths):
        target = workdir / f"dialogue_{i}.wav"
        _convert_to_wav_16k(raw_path, target)
        converted.append(target)

    # 系统语音只有一把中文音色：用音高变换让 A、B 至少能听出区别
    if engine_name == "pyttsx3":
        for i, line in enumerate(lines):
            factor = _system_pitch_factor(
                voices.get(line["speaker"], ""), line["speaker"]
            )
            if abs(factor - 1.0) < 1e-6:
                continue
            shifted = workdir / f"dialogue_{i}_shift.wav"
            _shift_pitch(converted[i], shifted, factor)
            converted[i] = shifted
        warnings.append(
            "edge-tts 不可用，已用系统语音并通过音高变化区分 A/B；"
            "音色自然度有限，联网后可重新生成。"
        )
    return converted, engine_name, warnings


def _system_pitch_factor(voice_name: str, speaker: str) -> float:
    """系统语音兜底时，按所选音色的性别倾向给出音高倍率。"""
    if "Yun" in voice_name or "yun" in voice_name:
        return 0.90
    if "Xiao" in voice_name or "xiao" in voice_name:
        return 1.08
    return 0.95 if speaker == "A" else 1.05


def _shift_pitch(source: Path, target: Path, factor: float) -> None:
    """用 FFmpeg 改变音高并尽量保持时长不变。"""
    factor = max(0.5, min(2.0, float(factor)))
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-y",
        "-loglevel",
        "error",
        "-i",
        str(source),
        "-af",
        (
            f"asetrate={SAMPLE_RATE}*{factor:.4f},"
            f"aresample={SAMPLE_RATE},atempo={1.0 / factor:.4f}"
        ),
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "-c:a",
        "pcm_s16le",
        str(target),
    ]
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=120
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise VoiceError("系统语音变调失败") from exc
    if result.returncode != 0 or not target.is_file():
        raise VoiceError("系统语音变调失败")


def _synthesize_edge_lines(
    texts: list[str], params_list: list[dict], workdir: Path
) -> list[Path]:
    """用 edge-tts 逐句合成，每句可指定不同音色。"""
    return asyncio.run(_edge_save_lines(texts, params_list, workdir))


async def _edge_save_lines(
    texts: list[str], params_list: list[dict], workdir: Path
) -> list[Path]:
    import edge_tts

    paths: list[Path] = []
    for i, (text, params) in enumerate(zip(texts, params_list)):
        path = workdir / f"edge_dialogue_{i}.mp3"
        communicate = edge_tts.Communicate(
            text,
            params["voice"],
            rate=params["rate"],
            pitch=params["pitch"],
        )
        await asyncio.wait_for(communicate.save(str(path)), timeout=30)
        if not path.is_file() or path.stat().st_size == 0:
            raise VoiceError(f"edge-tts 没有生成第 {i + 1} 句的音频")
        paths.append(path)
    return paths


def _synthesize_segments(
    sentences: list[str],
    voice_data: dict | None,
    workdir: Path,
    engine: str = "auto",
) -> tuple[list[Path], str, list[str]]:
    """按指定引擎合成；auto 时优先 edge-tts，失败退回系统语音。"""
    params = tts_params(voice_data)

    if engine == "system":
        try:
            raw_paths = _synthesize_pyttsx3(sentences, workdir)
        except Exception as exc:
            raise VoiceError(
                "系统语音合成失败，请检查 Windows 语音是否可用"
            ) from exc
        engine_name = "pyttsx3"
        warnings: list[str] = []
    elif engine == "edge":
        try:
            raw_paths = _synthesize_edge(sentences, params, workdir)
        except Exception as exc:
            raise VoiceError("edge-tts 合成失败，请检查网络后重试") from exc
        engine_name = "edge-tts"
        warnings = []
    else:
        try:
            raw_paths = _synthesize_edge(sentences, params, workdir)
            engine_name = "edge-tts"
            warnings = []
        except Exception:
            try:
                raw_paths = _synthesize_pyttsx3(sentences, workdir)
            except Exception as exc:
                raise VoiceError(
                    "语音合成失败：edge-tts 与系统语音均不可用"
                ) from exc
            engine_name = "pyttsx3"
            warnings = ["edge-tts 联网失败，已改用 Windows 系统语音。"]

    converted: list[Path] = []
    for i, raw_path in enumerate(raw_paths):
        target = workdir / f"segment_{i}.wav"
        _convert_to_wav_16k(raw_path, target)
        converted.append(target)
    return converted, engine_name, warnings


def _synthesize_edge(
    sentences: list[str], params: dict, workdir: Path
) -> list[Path]:
    """用 edge-tts 逐句合成 MP3。"""
    return asyncio.run(_edge_save_all(sentences, params, workdir))


async def _edge_save_all(
    sentences: list[str], params: dict, workdir: Path
) -> list[Path]:
    import edge_tts

    paths: list[Path] = []
    for i, sentence in enumerate(sentences):
        path = workdir / f"edge_{i}.mp3"
        communicate = edge_tts.Communicate(
            sentence,
            params["voice"],
            rate=params["rate"],
            pitch=params["pitch"],
        )
        await asyncio.wait_for(communicate.save(str(path)), timeout=30)
        if not path.is_file() or path.stat().st_size == 0:
            raise VoiceError(f"edge-tts 没有生成第 {i + 1} 句的音频")
        paths.append(path)
    return paths


def _synthesize_pyttsx3(sentences: list[str], workdir: Path) -> list[Path]:
    """用 Windows 系统语音逐句合成 WAV。"""
    import pyttsx3

    engine = pyttsx3.init()
    paths: list[Path] = []
    try:
        for i, sentence in enumerate(sentences):
            path = workdir / f"system_{i}.wav"
            engine.save_to_file(sentence, str(path))
            paths.append(path)
        engine.runAndWait()
    finally:
        engine.stop()

    for i, path in enumerate(paths):
        if not path.is_file() or path.stat().st_size == 0:
            raise VoiceError(f"系统语音没有生成第 {i + 1} 句的音频")
    return paths


def _convert_to_wav_16k(source: str | Path, target: str | Path) -> None:
    """用 FFmpeg 把音频转成 16kHz 单声道 PCM WAV。"""
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-y",
        "-loglevel",
        "error",
        "-i",
        str(source),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "-c:a",
        "pcm_s16le",
        str(target),
    ]
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=120
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise VoiceError("FFmpeg 转换音频失败") from exc
    if result.returncode != 0 or not Path(target).is_file():
        raise VoiceError("FFmpeg 转换音频失败")


def _read_wav_16k_mono(path: str | Path) -> np.ndarray:
    """读取 16kHz 单声道 PCM WAV，返回 [-1, 1] 的浮点采样。"""
    try:
        with wave.open(str(path), "rb") as wf:
            if (
                wf.getnchannels() != 1
                or wf.getsampwidth() != 2
                or wf.getframerate() != SAMPLE_RATE
            ):
                raise VoiceError("合成音频不是 16kHz 单声道")
            frames = wf.readframes(wf.getnframes())
    except (OSError, wave.Error) as exc:
        raise VoiceError("无法读取合成音频") from exc
    return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0


def _write_wav_16k(path: str | Path, audio: np.ndarray) -> None:
    """把浮点采样写成 16kHz 单声道 PCM WAV。"""
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)
    try:
        with wave.open(str(path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(SAMPLE_RATE)
            wf.writeframes(pcm.tobytes())
    except OSError as exc:
        raise VoiceError("写入 speech.wav 失败") from exc
