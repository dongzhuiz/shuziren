"""状态读写：用 data/state.json 保存项目状态。"""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
import threading
from copy import deepcopy
from datetime import datetime
from pathlib import Path

from talkingme import classroom

# 项目根目录（talkingme/ 的上一级）
ROOT = Path(__file__).resolve().parents[1]

# 数据目录；测试中会被替换成临时目录
DATA_DIR = ROOT / "data"
STATE_FILE_NAME = "state.json"

# 双人成片的默认配置：两位角色各自一张照片、一个名字和一种声音
DEFAULT_DUO: dict = {
    "mode": "teachers",  # teachers（双教师）或 teacher_student（一师一生）
    "photo_a_id": None,
    "photo_b_id": None,
    "name_a": "张老师",
    "name_b": "李老师",
    "voices": {
        "A": "qwen:Ethan",
        "B": "qwen:Serena",
    },
    "script": None,
    "cues": [],
    "speech_path": None,
    "avatar": None,
    "works": [],
}

# 状态文件缺失时使用的默认值
DEFAULT_STATE: dict = {
    "assets": [],
    "portrait_id": None,
    "ref_audio_id": None,
    "source_text": "",
    "text_id": None,
    "script": None,
    "voice": None,
    "cues": [],
    "speech_path": None,
    "avatar": None,
    "works": [],
    "duo": deepcopy(DEFAULT_DUO),
    "classroom": classroom.empty(),
}

# 允许通过 update() 修改的字段
_ALLOWED_FIELDS = set(DEFAULT_STATE)

# 保护状态文件的“读-改-写”过程，避免并发请求互相覆盖
_LOCK = threading.Lock()


def data_dir() -> Path:
    """返回当前数据目录（每次调用时读取，便于测试时替换）。"""
    return DATA_DIR


def state_file() -> Path:
    """返回状态文件路径。"""
    return data_dir() / STATE_FILE_NAME


def default_state() -> dict:
    """返回默认状态的深拷贝。"""
    return deepcopy(DEFAULT_STATE)


def _read_all() -> dict:
    """读取状态；状态文件不存在时返回默认状态。"""
    path = state_file()
    if not path.exists():
        return default_state()
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError) as exc:
        raise RuntimeError("状态文件损坏，请检查 data/state.json") from exc
    if not isinstance(data, dict):
        raise RuntimeError("状态文件损坏，请检查 data/state.json")
    # 兼容旧版本：缺失的字段用默认值补齐
    state = default_state()
    state.update(data)
    return state


def read() -> dict:
    """常规工作台接口只读取制作状态，避免附带学习者原话。"""
    state = _read_all()
    state.pop("lesson_records", None)
    state.pop("courses", None)
    state.pop("scripts_by_text", None)
    return state


def _write(state: dict) -> None:
    path = state_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    # 先写临时文件再原子替换，避免写到一半留下损坏的状态
    temp = path.with_suffix(".json.tmp")
    with temp.open("w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(temp, path)


def save_lesson_record(session: str, answers: dict) -> None:
    """一次试学只追加新的作答，网络重试和乱序请求都不能覆盖首答。"""
    with _LOCK:
        state = _read_all()
        records = state.setdefault("lesson_records", {})
        previous = records.get(session, {}).get("answers", {})
        for key in previous.keys() & answers.keys():
            if previous[key] != answers[key]:
                raise ValueError("这次试学已有不同的作答，请重新开始一次试学")
        if answers.keys() <= previous.keys():
            return
        if not previous.keys() <= answers.keys():
            raise ValueError("提交的作答不完整，请重新载入当前进度")
        records[session] = {
            "lesson": "cubic-100",
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "answers": answers,
        }
        if classroom.CUBIC_QUIZ.keys() <= answers.keys():
            records[session]["quiz_score"] = sum(
                25 for key, correct in classroom.CUBIC_QUIZ.items() if answers[key] == correct
            )
        _write(state)


def update(**fields) -> dict:
    """合并并持久化状态字段，返回更新后的完整状态。"""
    unknown = set(fields) - _ALLOWED_FIELDS
    if unknown:
        raise ValueError(f"未知的状态字段：{'、'.join(sorted(unknown))}")

    with _LOCK:
        state = _read_all()
        # 切换原文时保留各自的手工讲稿，避免一键生成为新原文配上旧台词。
        if "text_id" in fields and fields["text_id"] != state.get("text_id"):
            scripts = state.setdefault("scripts_by_text", {})
            if state.get("script"):
                scripts[state.get("text_id") or "manual"] = state["script"]
            fields.setdefault("script", scripts.get(fields["text_id"] or "manual"))
        if "script" in fields and (fields["script"] or {}).get("sentences") != (
                state.get("script") or {}).get("sentences"):
            fields.setdefault("cues", [])
            fields.setdefault("speech_path", None)
        if "speech_path" in fields or (
            "portrait_id" in fields and fields["portrait_id"] != state.get("portrait_id")
        ):
            fields.setdefault("avatar", None)
        if "ref_audio_id" in fields and fields["ref_audio_id"] != state.get("ref_audio_id"):
            fields.setdefault("voice", None)
        state.update(fields)
        _write(state)
        state.pop("courses", None)
        state.pop("scripts_by_text", None)
        state.pop("lesson_records", None)
        return state


@contextmanager
def course_state(write=False):
    """在同一把锁内处理课程、发布版本及其学习记录。"""
    with _LOCK:
        state = _read_all()
        yield state
        if write:
            _write(state)
