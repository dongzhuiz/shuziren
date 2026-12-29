"""课堂编排：SCC 双师课堂的课题、立场卡、五拍时间轴与投票分支。"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime


def _seconds_or_none(value) -> float | None:
    """把环节在成片中的时间点转成秒数；无效时返回 None。"""
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number < 0:
        return None
    return round(number, 2)


def _empty_project() -> dict:
    """空白编排项目。"""
    return {
        "topic": "",
        "subject": "",
        "conflict_point": "",
        "must_know": "",
        "open_question": "",
        "stance_a": {
            "name": "过程派",
            "claim": "",
            "evidence": "",
            "boundary": "",
            "revision": "",
            "style": "",
        },
        "stance_b": {
            "name": "对象派",
            "claim": "",
            "evidence": "",
            "boundary": "",
            "revision": "",
            "style": "",
        },
        "beats": [],
        "branches": [],
        "updated_at": None,
    }


DEFAULT_PROJECT = _empty_project()


def preset_project() -> dict:
    """设计文档中的“0.999…”示例编排。"""
    project = _empty_project()
    project.update(
        {
            "topic": "0.999… 等不等于 1",
            "subject": "七年级数学拓展课",
            "conflict_point": (
                "过程派认为它无限接近 1 但永远差一点；"
                "对象派认为它是一个确定的实数，等于 1。"
            ),
            "must_know": (
                "0.999…=1；至少两种说明；它是一个数，不是动作。"
            ),
            "open_question": "那个差去哪了？0.000…01 存在吗？",
            "stance_a": {
                "name": "过程派",
                "claim": "0.999… 是一个不断逼近的过程，永远还差一点。",
                "evidence": "无限添 9 的过程没有终点，过程不等于结果。",
                "boundary": "能解释为什么觉得差一点，说不清差是多少。",
                "revision": "承认它是数轴上的一个位置，不是动作。",
                "style": "温和、口语、追问、承认“我想不通”。",
            },
            "stance_b": {
                "name": "对象派",
                "claim": "0.999… 是一个确定的实数，就是 1。",
                "evidence": "设 x=0.999…，10x=9.999…，相减得 9x=9。",
                "boundary": "证明依赖无限小数可以运算这一前提。",
                "revision": "承认证明跳过了无限小数如何定义与运算。",
                "style": "严谨、克制、愿意说“我需要修正”。",
            },
            "beats": [
                {
                    "title": "立场对置",
                    "seconds": 90,
                    "teacher_action": "组织投票，记录等于/不等于/说不清",
                    "prompt": "你先别选边。你告诉我，哪一步是你愿意签字的？",
                },
                {
                    "title": "钢人化",
                    "seconds": 90,
                    "teacher_action": "要求学生先复述双方最强理由",
                    "prompt": "你能替对方说出最强的一条理由吗？",
                },
                {
                    "title": "三条路径",
                    "seconds": 300,
                    "teacher_action": "分组研究分数、代数、数轴路径",
                    "prompt": "如果他说得对，你的证明哪一步会失效？",
                },
                {
                    "title": "公开修正",
                    "seconds": 240,
                    "teacher_action": "两位教师各做一次局部修正",
                    "prompt": "哪一步变了？为什么变？哪一步没变？",
                },
                {
                    "title": "裁决与收敛",
                    "seconds": 240,
                    "teacher_action": "学生用裁决句式发言，教师澄清定义",
                    "prompt": "你用的是哪把尺子？为什么用这把？",
                },
                {
                    "title": "留白",
                    "seconds": 60,
                    "teacher_action": "留下未解问题作为下次入口",
                    "prompt": "找不到第三个数，就等于不存在吗？",
                },
            ],
            "branches": [
                {
                    "condition": "多数选“不等于”",
                    "response": "对象派放低姿态，过程派获得更强话语权",
                },
                {
                    "condition": "多数选“等于”",
                    "response": "过程派替少数派说话，对象派要求说出理由",
                },
                {
                    "condition": "多数选“说不清”",
                    "response": "对象派转入定义之争：0.999… 到底是什么",
                },
                {
                    "condition": "三派接近",
                    "response": "两位教师各请一位学生复述对方理由",
                },
            ],
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
    )
    return project


def duo_preset() -> dict:
    """与示例编排配套的双师对话，可直接用于双人成片。"""
    return {
        "mode": "teachers",
        "name_a": "过程派",
        "name_b": "对象派",
        # 一男一女，但立场与性别不绑定：过程派用男声，对象派用女声
        "voices": {
            "A": "qwen:Ethan",
            "B": "qwen:Serena",
        },
        "script": {
            "title": "0.999…双师辨析",
            "bullets": [
                "过程派守住直觉",
                "对象派给出代数证明",
                "追问相减的前提",
                "局部修正后收敛",
            ],
            "lines": [
                {
                    "speaker": "A",
                    "text": "0.999…一直在靠近 1，可它到了吗？既然没到，怎么能等于 1？",
                },
                {
                    "speaker": "B",
                    "text": "它是一个确定的实数。设 x=0.999…，10x=9.999…，相减得 x=1。",
                },
                {
                    "speaker": "A",
                    "text": "你这一步相减很快。可无限小数真的能这样减吗？我先不认。",
                },
                {
                    "speaker": "B",
                    "text": "这个质疑合理。我的证明依赖无限小数的运算，这一步需要说明。",
                },
                {
                    "speaker": "A",
                    "text": "如果 0.999… 与 1 之间找不到第三个数，它是不是同一个数？",
                },
                {
                    "speaker": "B",
                    "text": "对。数轴上两个不同的数之间必有别的数；找不到，就只能是同一个点。",
                },
                {
                    "speaker": "A",
                    "text": "我修正一点：它确实是一个位置，不是一个动作。但那个差去哪了？",
                },
                {
                    "speaker": "B",
                    "text": "结论是 0.999…=1；那个差，留作下一次的问题。",
                },
            ],
            "warnings": [],
        },
    }


def validate(raw) -> dict:
    """校验并清洗课堂编排，返回可保存的项目。"""
    if not isinstance(raw, dict):
        raise ValueError("课堂编排格式不正确")

    project = _empty_project()
    for field in ("topic", "subject", "conflict_point", "must_know", "open_question"):
        value = raw.get(field, "")
        if value is None:
            value = ""
        if not isinstance(value, str):
            raise ValueError("课堂编排的文字字段必须是字符串")
        project[field] = value.strip()

    if not project["topic"]:
        raise ValueError("请填写课题")
    if len(project["topic"]) > 60:
        raise ValueError("课题不能超过 60 个字")

    for key, label in (("stance_a", "A"), ("stance_b", "B")):
        stance_raw = raw.get(key)
        if not isinstance(stance_raw, dict):
            raise ValueError(f"角色 {label} 的立场卡格式不正确")
        stance = project[key]
        for field in ("name", "claim", "evidence", "boundary", "revision", "style"):
            value = stance_raw.get(field, "")
            if value is None:
                value = ""
            if not isinstance(value, str):
                raise ValueError(f"角色 {label} 的立场卡文字必须是字符串")
            stance[field] = value.strip()
        if not stance["name"]:
            raise ValueError(f"角色 {label} 的名字不能为空")
        if len(stance["name"]) > 12:
            raise ValueError(f"角色 {label} 的名字不能超过 12 个字")

    beats_raw = raw.get("beats", [])
    if beats_raw is None:
        beats_raw = []
    if not isinstance(beats_raw, list):
        raise ValueError("时间轴必须是列表")
    if len(beats_raw) > 20:
        raise ValueError("时间轴不能超过 20 个环节")
    beats = []
    for i, item in enumerate(beats_raw, 1):
        if not isinstance(item, dict):
            raise ValueError(f"第 {i} 个环节格式不正确")
        title = str(item.get("title") or "").strip()
        if not title:
            raise ValueError(f"第 {i} 个环节缺少标题")
        try:
            seconds = int(item.get("seconds", 0))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"第 {i} 个环节的时长必须是整数") from exc
        if seconds <= 0 or seconds > 3600:
            raise ValueError(f"第 {i} 个环节的时长必须在 1 到 3600 秒之间")
        beats.append(
            {
                "title": title[:30],
                "seconds": seconds,
                "teacher_action": str(item.get("teacher_action") or "").strip()[:200],
                "prompt": str(item.get("prompt") or "").strip()[:200],
                "clip_start": _seconds_or_none(item.get("clip_start")),
                "clip_end": _seconds_or_none(item.get("clip_end")),
            }
        )
    project["beats"] = beats

    branches_raw = raw.get("branches", [])
    if branches_raw is None:
        branches_raw = []
    if not isinstance(branches_raw, list):
        raise ValueError("投票分支必须是列表")
    if len(branches_raw) > 10:
        raise ValueError("投票分支不能超过 10 条")
    branches = []
    for i, item in enumerate(branches_raw, 1):
        if not isinstance(item, dict):
            raise ValueError(f"第 {i} 条投票分支格式不正确")
        condition = str(item.get("condition") or "").strip()
        response = str(item.get("response") or "").strip()
        if not condition:
            raise ValueError(f"第 {i} 条投票分支缺少条件")
        branches.append(
            {
                "condition": condition[:100],
                "response": response[:200],
            }
        )
    project["branches"] = branches
    project["updated_at"] = datetime.now().isoformat(timespec="seconds")
    return project


def empty() -> dict:
    """返回空白课堂编排的深拷贝。"""
    return deepcopy(DEFAULT_PROJECT)


CUBIC_QUIZ = {"quiz1": "B", "quiz2": "D", "quiz3": "A", "quiz4": "C"}


def validate_cubic_answers(answers: dict) -> None:
    """检查三次函数课的作答顺序与选项，开放题保留原话。"""
    steps = ["first", "transfer", "correction", "why", *CUBIC_QUIZ]
    first = answers.get("first")
    if first != {"count": 2, "reason": "same_x"}:
        steps.insert(1, "retry")
    if not answers or set(answers) != set(steps[:len(answers)]):
        raise ValueError("请按课堂顺序作答，首答与提示后作答分开提交")
    for key in ("first", "retry"):
        if key not in answers:
            continue
        item = answers[key]
        if not isinstance(item, dict) or set(item) != {"count", "reason"}:
            raise ValueError("请同时选择实根个数和理由")
        if type(item["count"]) is not int or item["count"] not in (1, 2, 3):
            raise ValueError("实根个数选项无效")
        if item["reason"] not in ("same_x", "only_touch", "double", "turns"):
            raise ValueError("请从给出的理由中选择一项")
    if "transfer" in answers:
        choices = answers["transfer"]
        options = ("method", "derivative", "stationary", "values")
        if not isinstance(choices, list) or not 1 <= len(choices) <= len(options):
            raise ValueError("请勾选需要重算的项目")
        if any(choice not in options for choice in choices) or len(set(choices)) != len(choices):
            raise ValueError("变式选项重复或无效")
    for key in ("correction", "why"):
        if key in answers:
            text = answers[key]
            if not isinstance(text, str) or not text.strip() or len(text) > 600:
                raise ValueError("请用 1 到 600 个字写下解释")
    for key in CUBIC_QUIZ:
        if key in answers and answers[key] not in ("A", "B", "C", "D"):
            raise ValueError("每道课末测验题只能选择一个有效选项")
