"""万相数字人（wan2.2-s2v）适配器。

官方接口要求图片和音频都能通过公网 HTTP(S) 访问，单段音频不超过 20 秒。
本模块把每人的台词轨按静音处切成不超过 19 秒的分段，逐段提交生成，
下载后拼接成与整段语音等长的无声形象视频。

没有配置 DASHSCOPE_API_KEY 或 WAN_PUBLIC_BASE_URL 时不会联网，
由 available() 返回中文原因。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import wave
from pathlib import Path

import imageio_ffmpeg
import numpy as np

from talkingme import store

MODEL = "wan2.2-s2v"
DEFAULT_HOST = "https://dashscope.aliyuncs.com"
MAX_CHUNK_SECONDS = 19.0
POLL_INTERVAL_SECONDS = 15
TASK_TIMEOUT_SECONDS = 1800
SAMPLE_RATE = 16000
FPS = 25


class WanError(Exception):
    """万相调用失败时抛出的异常，消息为中文。"""


class WanUnavailable(WanError):
    """缺少配置时抛出，可安全退回本地口型同步。"""


def load_config() -> dict:
    """读取万相配置：优先环境变量，其次 data/secrets.json。"""
    config = {
        "api_key": os.environ.get("DASHSCOPE_API_KEY", "").strip(),
        "public_base_url": os.environ.get("WAN_PUBLIC_BASE_URL", "").strip(),
        "workspace_id": os.environ.get("DASHSCOPE_WORKSPACE_ID", "").strip(),
        "resolution": os.environ.get("WAN_RESOLUTION", "480P").strip() or "480P",
    }
    path = store.data_dir() / "secrets.json"
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            raise WanError("data/secrets.json 格式错误，无法读取万相配置") from exc
        if isinstance(data, dict):
            for field, keys in (
                ("api_key", ("DASHSCOPE_API_KEY", "dashscope_api_key")),
                ("public_base_url", ("WAN_PUBLIC_BASE_URL", "wan_public_base_url")),
                ("workspace_id", ("DASHSCOPE_WORKSPACE_ID", "dashscope_workspace_id")),
                ("resolution", ("WAN_RESOLUTION", "wan_resolution")),
            ):
                if config[field]:
                    continue
                for key in keys:
                    value = data.get(key)
                    if isinstance(value, str) and value.strip():
                        config[field] = value.strip()
                        break
    return config


def available() -> tuple[bool, str]:
    """检查万相配置是否齐全。"""
    try:
        config = load_config()
    except WanError as exc:
        return False, str(exc)
    if not config["api_key"]:
        return False, "未配置 DASHSCOPE_API_KEY，无法调用万相数字人"
    try:
        import dashscope  # noqa: F401
    except ImportError:
        return False, "缺少 dashscope 依赖，请先安装 dashscope"
    return True, ""


def make_duo(
    photo_a: str | Path,
    photo_b: str | Path,
    speech_path: str | Path,
    cues: list[dict],
    resolution: str | None = None,
) -> dict:
    """用万相分别生成两位角色的整段形象视频。

    返回结构与 avatar.make_duo 一致，便于直接进入成片合成。
    """
    可用, 原因 = available()
    if not 可用:
        raise WanUnavailable(原因)
    config = load_config()
    resolution = resolution or config["resolution"]
    if resolution not in ("480P", "720P"):
        raise ValueError("万相分辨率只能是 480P 或 720P")

    audio = _read_wav(speech_path)
    total_seconds = audio.size / SAMPLE_RATE
    total_frames = max(1, round(total_seconds * FPS))
    if total_seconds <= 0:
        raise ValueError("双人语音为空，请重新生成")

    photos = {"A": Path(photo_a), "B": Path(photo_b)}
    for key, path in photos.items():
        if not path.is_file():
            raise ValueError(f"角色 {key} 的照片文件不存在")

    workdir = store.data_dir() / "duo_wan"
    workdir.mkdir(parents=True, exist_ok=True)

    results = {}
    warnings = []
    upload_certificate = None
    for speaker in ("A", "B"):
        speaker_cues = _speaker_cues(cues, speaker)
        if not speaker_cues:
            raise ValueError(f"角色 {speaker} 没有台词，无法调用万相")
        track = workdir / f"{speaker.lower()}_track.wav"
        masked = _mask_to_speaker(audio, speaker_cues)
        _write_wav(track, masked)
        public_photo, upload_certificate = _asset_url(
            photos[speaker], config, upload_certificate
        )

        chunks = _chunk_bounds(masked)
        chunk_paths = []
        for index, (start_sample, end_sample) in enumerate(chunks):
            chunk = workdir / f"{speaker.lower()}_{index}.wav"
            _write_wav(chunk, masked[start_sample:end_sample])
            public_chunk, upload_certificate = _asset_url(
                chunk, config, upload_certificate
            )
            video_path = workdir / f"{speaker.lower()}_{index}.mp4"
            _generate_one(public_photo, public_chunk, video_path, resolution, config)
            # 万相输出固定比输入音频短约 0.2 秒；按本段音频长度补尾帧，
            # 否则多段拼接后口型会逐段提前，越长越明显。
            _pad_video_to(video_path, (end_sample - start_sample) / SAMPLE_RATE)
            chunk_paths.append(video_path)

        output_name = f"duo_avatar_{speaker.lower()}.mp4"
        output = store.data_dir() / output_name
        _concat_videos(chunk_paths, output)
        # 拼接后再按整段语音补齐，避免成片末尾循环回第 0 帧
        _pad_video_to(output, total_seconds)
        results[speaker] = {
            "video": output_name,
            "engine": "wan",
            "model": MODEL,
            "seconds": round(total_frames / FPS, 3),
            "warnings": [],
        }
        warnings.append(
            f"角色{speaker}：万相生成 {len(chunks)} 段，云端耗时较长"
        )

    return {
        "a": results["A"],
        "b": results["B"],
        "seconds": round(total_frames / FPS, 3),
        "engine": "wan",
        "warnings": warnings,
    }


def _speaker_cues(cues: list[dict], speaker: str) -> list[dict]:
    result = []
    for cue in cues or []:
        if not isinstance(cue, dict):
            continue
        if str(cue.get("speaker") or "").upper() != speaker:
            continue
        try:
            start = float(cue.get("start", 0))
            end = float(cue.get("end", 0))
        except (TypeError, ValueError):
            continue
        if end > start:
            result.append({"start": start, "end": end})
    return sorted(result, key=lambda item: item["start"])


def _mask_to_speaker(audio: np.ndarray, cues: list[dict]) -> np.ndarray:
    masked = np.zeros_like(audio)
    for cue in cues:
        start = max(0, int(round(cue["start"] * SAMPLE_RATE)))
        end = min(len(audio), int(round(cue["end"] * SAMPLE_RATE)))
        if end > start:
            masked[start:end] = audio[start:end]
    return masked


def _chunk_bounds(
    audio: np.ndarray, cues: list[dict] | None = None
) -> list[tuple[int, int]]:
    """按不超过 19 秒切分音频，尽量在低能量处断开。"""
    total = audio.size
    if total <= 0:
        return []
    max_samples = int(MAX_CHUNK_SECONDS * SAMPLE_RATE)
    if total <= max_samples:
        return [(0, total)]

    bounds = []
    start = 0
    while total - start > max_samples:
        target = start + max_samples
        cut = _find_quiet_cut(audio, start, target)
        bounds.append((start, cut))
        start = cut
    bounds.append((start, total))
    return bounds


def _find_quiet_cut(
    audio: np.ndarray, start: int, target: int
) -> int:
    """在目标点前 2 秒内找能量最低的 100ms 窗口。"""
    search = int(2.0 * SAMPLE_RATE)
    search_start = max(start + int(1.0 * SAMPLE_RATE), target - search)
    window = int(0.1 * SAMPLE_RATE)
    best = target
    best_energy = None
    for cut in range(search_start, target + 1, window // 2):
        segment = audio[max(0, cut - window) : cut]
        if segment.size == 0:
            continue
        energy = float(np.mean(segment**2))
        if best_energy is None or energy < best_energy:
            best_energy = energy
            best = cut
    return max(start + 1, min(best, target))


def _asset_url(
    path: Path, config: dict, upload_certificate: dict | None
) -> tuple[str, dict | None]:
    """返回万相可访问的地址。

    配置了 WAN_PUBLIC_BASE_URL 时映射成应用的公网 /files/ 地址；
    否则用 DashScope 的临时 OSS 上传，返回 oss:// 地址。
    上传凭证（OSS Policy）几分钟后就会过期；带旧凭证上传失败时，
    换一张新凭证自动重试一次，避免长任务中途被迫中断。
    """
    if config["public_base_url"]:
        return _public_url(path, config), upload_certificate

    try:
        return _upload_to_oss(path, config, upload_certificate)
    except WanUnavailable:
        raise
    except Exception as exc:
        if upload_certificate is None:
            raise WanError(f"上传素材到 DashScope 失败：{exc}") from exc
        try:
            return _upload_to_oss(path, config, None)
        except Exception as retry_exc:
            raise WanError(
                f"上传素材到 DashScope 失败：{retry_exc}"
            ) from retry_exc


def _upload_to_oss(
    path: Path, config: dict, upload_certificate: dict | None
) -> tuple[str, dict | None]:
    """用给定凭证上传一次，失败时抛出原始异常供上层决定是否重试。"""
    try:
        from dashscope.utils.oss_utils import check_and_upload_local
    except ImportError as exc:
        raise WanUnavailable(
            "缺少 dashscope 依赖，请先安装 dashscope"
        ) from exc
    uploaded, url, certificate = check_and_upload_local(
        MODEL,
        str(path),
        config["api_key"],
        upload_certificate=upload_certificate,
    )
    if not uploaded or not isinstance(url, str) or not url:
        raise WanError("上传素材到 DashScope 失败")
    return url, certificate


def _public_url(path: Path, config: dict) -> str:
    """把 data/ 内的文件映射成公网可访问的 /files/ 地址。"""
    base = config["public_base_url"].rstrip("/")
    if not base.startswith(("http://", "https://")):
        raise WanUnavailable("WAN_PUBLIC_BASE_URL 必须是 http(s) 地址")
    try:
        relative = Path(path).resolve().relative_to(store.data_dir().resolve())
    except ValueError as exc:
        raise WanError("万相只支持 data/ 目录内的素材") from exc
    quoted = "/".join(
        urllib.parse.quote(part) for part in relative.parts
    )
    return f"{base}/files/{quoted}"


def _host(config: dict) -> str:
    workspace = config.get("workspace_id") or ""
    if workspace:
        return f"https://{workspace}.cn-beijing.maas.aliyuncs.com"
    return DEFAULT_HOST


def _generate_one(
    image_url: str,
    audio_url: str,
    output_path: Path,
    resolution: str,
    config: dict,
) -> None:
    """提交一个分段并等待结果，下载到 output_path。"""
    task_id = _create_task(image_url, audio_url, resolution, config)
    video_url = _wait_task(task_id, config)
    _download(video_url, output_path)


def _create_task(
    image_url: str, audio_url: str, resolution: str, config: dict
) -> str:
    url = (
        _host(config)
        + "/api/v1/services/aigc/image2video/video-synthesis"
    )
    payload = {
        "model": MODEL,
        "input": {"image_url": image_url, "audio_url": audio_url},
        "parameters": {"resolution": resolution},
    }
    headers = {"X-DashScope-Async": "enable"}
    if image_url.startswith("oss://") or audio_url.startswith("oss://"):
        headers["X-DashScope-OssResourceResolve"] = "enable"
    data = _request_json(
        url,
        method="POST",
        body=payload,
        config=config,
        extra_headers=headers,
    )
    output = data.get("output") if isinstance(data, dict) else None
    task_id = output.get("task_id") if isinstance(output, dict) else None
    if not isinstance(task_id, str) or not task_id:
        message = _error_message(data)
        raise WanError(f"万相没有返回任务编号：{message}")
    return task_id


def _extract_video_url(output) -> str | None:
    """兼容万相不同的结果结构：output.video_url 或 output.results.video_url。"""
    if not isinstance(output, dict):
        return None
    for key in ("video_url", "url"):
        value = output.get(key)
        if isinstance(value, str) and value:
            return value
    results = output.get("results")
    if isinstance(results, dict):
        for key in ("video_url", "url"):
            value = results.get(key)
            if isinstance(value, str) and value:
                return value
    if isinstance(results, list):
        for item in results:
            if isinstance(item, dict):
                for key in ("video_url", "url"):
                    value = item.get(key)
                    if isinstance(value, str) and value:
                        return value
    return None


def _wait_task(task_id: str, config: dict) -> str:
    url = f"{_host(config)}/api/v1/tasks/{task_id}"
    deadline = time.time() + TASK_TIMEOUT_SECONDS
    while time.time() < deadline:
        data = _request_json(url, method="GET", config=config)
        output = data.get("output") if isinstance(data, dict) else None
        status = output.get("task_status") if isinstance(output, dict) else None
        if status == "SUCCEEDED":
            video_url = _extract_video_url(output)
            if not video_url:
                raise WanError("万相任务成功但没有返回视频地址")
            return video_url
        if status in ("FAILED", "CANCELED", "UNKNOWN"):
            message = _error_message(data)
            raise WanError(f"万相任务失败：{message}")
        time.sleep(POLL_INTERVAL_SECONDS)
    raise WanError("等待万相生成超时，请稍后重试")


def _request_json(
    url: str,
    *,
    method: str,
    config: dict,
    body: dict | None = None,
    extra_headers: dict | None = None,
) -> dict:
    headers = {
        "Authorization": f"Bearer {config['api_key']}",
        "Content-Type": "application/json",
    }
    if extra_headers:
        headers.update(extra_headers)
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url, data=data, headers=headers, method=method
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")
        except Exception:
            pass
        raise WanError(
            f"万相接口返回 HTTP {exc.code}：{_friendly_error(detail)}"
        ) from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise WanError("无法连接万相接口，请检查网络或代理") from exc

    try:
        result = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise WanError("万相返回了无法解析的内容") from exc
    if not isinstance(result, dict):
        raise WanError("万相返回内容格式不正确")
    return result


def _friendly_error(detail: str) -> str:
    """把万相常见错误码翻译成可操作的中文提示。"""
    text = (detail or "").strip()
    if "AllocationQuota.FreeTierOnly" in text:
        return (
            "万相免费额度已用完，或账号处于“仅使用免费额度”模式。"
            "请到阿里云百炼控制台关闭“仅使用免费额度”并确认已开通付费，"
            "或改用本地口型同步。"
        )
    if "InvalidApiKey" in text or "Unauthorized" in text:
        return "DASHSCOPE_API_KEY 无效，请检查 Key 是否正确。"
    if "AccessDenied" in text or "Forbidden" in text:
        return "当前 Key 没有万相数字人权限，请确认使用北京地域的百炼 Key。"
    if "ModelNotFound" in text or "model not found" in text.lower():
        return "当前账号未开通 wan2.2-s2v，请先在百炼控制台开通模型。"
    return text[-400:] or "未知错误"


def _error_message(data) -> str:
    if isinstance(data, dict):
        for key in ("message", "code"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        output = data.get("output")
        if isinstance(output, dict):
            for key in ("message", "code", "task_status"):
                value = output.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
    return "未知错误"


def _download(url: str, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temp = output_path.with_suffix(".download")
    try:
        with urllib.request.urlopen(url, timeout=300) as response:
            temp.write_bytes(response.read())
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        temp.unlink(missing_ok=True)
        raise WanError("下载万相视频失败") from exc
    if not temp.is_file() or temp.stat().st_size == 0:
        temp.unlink(missing_ok=True)
        raise WanError("万相返回了空视频")
    temp.replace(output_path)


def _video_seconds(path: Path) -> float | None:
    """读取视频时长（秒）；读取失败时返回 None，不阻断生成。"""
    try:
        result = subprocess.run(
            [
                imageio_ffmpeg.get_ffmpeg_exe(),
                "-hide_banner",
                "-i",
                str(path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(
        r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", result.stderr or ""
    )
    if not match:
        return None
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def _pad_video_to(path: Path, target_seconds: float) -> None:
    """把视频尾帧延长到目标时长，并裁到目标时长。

    万相输出通常比输入音频短约 0.2 秒；不补齐的话，多段拼接会让
    后续分段的画面相对语音越来越提前。延长量不足半帧时视为已对齐。
    """
    actual = _video_seconds(path)
    if actual is None or target_seconds <= actual:
        return
    deficit = target_seconds - actual
    if deficit <= 0.02:
        return
    temp = path.with_suffix(".pad.mp4")
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-y",
        "-loglevel",
        "error",
        "-i",
        str(path),
        "-vf",
        (
            f"tpad=stop_mode=clone:stop_duration={deficit:.3f},"
            f"trim=duration={target_seconds:.3f}"
        ),
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        str(temp),
    ]
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=300
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        temp.unlink(missing_ok=True)
        raise WanError("补齐万相视频尾部失败") from exc
    if result.returncode != 0 or not temp.is_file() or temp.stat().st_size == 0:
        temp.unlink(missing_ok=True)
        detail = (result.stderr or "").strip().replace("\n", " ")[-200:]
        raise WanError(
            f"补齐万相视频尾部失败{('：' + detail) if detail else ''}"
        )
    temp.replace(path)


def _concat_videos(chunks: list[Path], output: Path) -> None:
    """把多个分段视频拼接成一个无声视频。"""
    if not chunks:
        raise WanError("没有可拼接的万相视频")
    if len(chunks) == 1:
        command = [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(chunks[0]),
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            str(output),
        ]
    else:
        inputs = []
        for chunk in chunks:
            inputs += ["-i", str(chunk)]
        filter_inputs = "".join(f"[{i}:v]" for i in range(len(chunks)))
        command = [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-y",
            "-loglevel",
            "error",
            *inputs,
            "-filter_complex",
            f"{filter_inputs}concat=n={len(chunks)}:v=1:a=0[v]",
            "-map",
            "[v]",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            str(output),
        ]
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=600
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise WanError("拼接万相视频失败") from exc
    if result.returncode != 0 or not output.is_file() or output.stat().st_size == 0:
        detail = (result.stderr or "").strip().replace("\n", " ")[-200:]
        raise WanError(f"拼接万相视频失败{('：' + detail) if detail else ''}")


def _read_wav(path: str | Path) -> np.ndarray:
    try:
        with wave.open(str(path), "rb") as wf:
            if (
                wf.getnchannels() != 1
                or wf.getsampwidth() != 2
                or wf.getframerate() != SAMPLE_RATE
            ):
                raise ValueError("语音必须是 16kHz 单声道 WAV")
            frames = wf.readframes(wf.getnframes())
    except (OSError, wave.Error) as exc:
        raise ValueError("无法读取双人语音") from exc
    return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0


def _write_wav(path: Path, audio: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm.tobytes())
