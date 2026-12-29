"""课堂样片工程：读取 100 秒成片的脚本、语音、舞台图和万相任务。"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path

from talkingme import store

# 课堂样片工程目录（相对 data/）
SAMPLE_REL = "classroom_sample_100"

# 五步流水线的固定顺序，前端按这个顺序展示
STEPS = [
    ("script", "脚本分镜"),
    ("voice", "双人语音"),
    ("stage", "教室舞台图"),
    ("wan", "万相数字人"),
    ("render", "合成成片"),
]

# 同一时间只允许一个合成任务，避免并发写同一个输出文件
_RENDER_LOCK = threading.Lock()


class SampleError(RuntimeError):
    """课堂样片无法读取或合成时抛出。"""


def sample_dir() -> Path:
    """返回课堂样片工程目录。"""
    return store.data_dir() / SAMPLE_REL


def _load_json(path: Path) -> dict:
    """读取 JSON；文件缺失或损坏时返回空字典，不阻塞页面。"""
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def _rel(path: Path) -> str:
    """转成相对 data/ 的路径，前端用 /files/ 访问。"""
    base = store.data_dir().resolve()
    try:
        return path.resolve().relative_to(base).as_posix()
    except ValueError:
        return path.name


def _count(directory: Path, pattern: str) -> int:
    """统计目录下匹配的文件数量。"""
    if not directory.is_dir():
        return 0
    return len(list(directory.glob(pattern)))


def describe() -> dict:
    """汇总课堂样片的产物、流水线状态和分镜清单。"""
    work = sample_dir()
    timeline_data = _load_json(work / "timeline.json")
    report = _load_json(work / "wan_batch_report.json")

    video = work / "classroom_demo_100s.mp4"
    poster = work / "poster.jpg"
    speech = work / "audio" / "speech_100s.wav"

    lines_raw = timeline_data.get("timeline")
    lines: list[dict] = []
    if isinstance(lines_raw, list):
        for item in lines_raw:
            if not isinstance(item, dict):
                continue
            lines.append(
                {
                    "index": item.get("index"),
                    "speaker": item.get("speaker"),
                    "text": item.get("text") or "",
                    "stage": item.get("stage") or "",
                    "seconds": round(float(item.get("shot_duration") or 0), 2),
                }
            )

    items = report.get("items")
    tasks: dict[str, dict] = {}
    if isinstance(items, dict):
        for key, value in items.items():
            if isinstance(value, dict):
                tasks[str(key)] = value
    for line in lines:
        task = tasks.get(str(line.get("index")))
        line["task_id"] = (task or {}).get("task_id")
        line["status"] = (task or {}).get("status")
        line["generated"] = (task or {}).get("final_seconds")

    ok_tasks = [t for t in tasks.values() if t.get("status") == "success"]
    clips = _count(work / "clips" / "wan", "line_*.mp4")
    stages = _count(work / "shots", "*.png")

    total = float(timeline_data.get("total") or 0)
    audio_total = float(timeline_data.get("audio_total") or 0)
    wan_seconds = sum(float(t.get("generate_seconds") or 0) for t in ok_tasks)

    steps = [
        {
            "key": "script",
            "title": "脚本分镜",
            "detail": f"{len(lines)} 句双师对话 · {total:.1f} 秒" if lines else "尚未生成",
            "ready": bool(lines),
            "path": _rel(work / "timeline.json") if lines else "",
        },
        {
            "key": "voice",
            "title": "双人语音",
            "detail": (
                f"百炼 Ethan + Serena · {audio_total:.1f} 秒"
                if speech.is_file() and audio_total
                else ("语音已生成" if speech.is_file() else "尚未生成")
            ),
            "ready": speech.is_file(),
            "path": _rel(speech) if speech.is_file() else "",
        },
        {
            "key": "stage",
            "title": "教室舞台图",
            "detail": f"{stages} 张 · 同一间教室多机位" if stages else "尚未生成",
            "ready": stages > 0,
            "path": _rel(work / "shots") if stages else "",
        },
        {
            "key": "wan",
            "title": "万相数字人",
            "detail": (
                f"{len(ok_tasks)}/{len(tasks)} 个任务成功 · 720P"
                if tasks
                else ("已有镜头素材" if clips else "尚未生成")
            ),
            "ready": clips > 0,
            "path": _rel(work / "clips" / "wan") if clips else "",
        },
        {
            "key": "render",
            "title": "合成成片",
            "detail": "FFmpeg 硬切 + 字幕 + 音轨" if video.is_file() else "尚未合成",
            "ready": video.is_file(),
            "path": _rel(video) if video.is_file() else "",
        },
    ]

    return {
        "ready": video.is_file(),
        "title": "三次函数零点个数 · 双师课堂",
        "video": _rel(video) if video.is_file() else "",
        "poster": _rel(poster) if poster.is_file() else "",
        "seconds": round(total, 2),
        "bytes": video.stat().st_size if video.is_file() else 0,
        "width": 1280,
        "height": 720,
        "fps": 25,
        "directory": f"data/{SAMPLE_REL}",
        "steps": steps,
        "lines": lines,
        "stats": {
            "lines": len(lines),
            "tasks": len(tasks),
            "tasks_ok": len(ok_tasks),
            "clips": clips,
            "stages": stages,
            "wan_seconds": round(wan_seconds, 1),
        },
    }


def render() -> dict:
    """用已有镜头重新合成成片，不调用云端。"""
    work = sample_dir()
    script = work / "render_100s.py"
    if not script.is_file():
        raise SampleError("缺少合成脚本 render_100s.py")
    if not (work / "clips" / "wan").is_dir():
        raise SampleError("缺少万相镜头，无法重新合成")

    with _RENDER_LOCK:
        result = subprocess.run(
            [sys.executable, str(script)],
            capture_output=True,
            text=True,
            timeout=900,
            cwd=str(work),
        )
    if result.returncode != 0:
        message = (result.stderr or result.stdout or "").strip()
        raise SampleError(message[-500:] or "合成失败")

    info = describe()
    if not info["ready"]:
        raise SampleError("合成结束但没有找到成片文件")
    return info
