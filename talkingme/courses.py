"""从平台成片编课，独立保存草稿、发布内容和各版本的作答。"""
import json
import shutil
import tempfile
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.background import BackgroundTask

from talkingme import script, store

router = APIRouter()
WEB = Path(__file__).resolve().parents[1] / "web"


class Question(BaseModel):
    model_config = ConfigDict(strict=True, str_max_length=1000, allow_inf_nan=False)
    at: float = 0
    kind: Literal["single", "multi", "open"]
    text: str
    options: list[str] = Field(max_length=6)
    correct: list[int] = Field(max_length=6)
    hint: str = ""
    explanation: str = ""
    follow: str = ""


class Draft(BaseModel):
    model_config = ConfigDict(strict=True)
    title: str = Field(max_length=120)
    stops: list[Question] = Field(max_length=30)
    quiz: list[Question] = Field(max_length=5)


def require(condition, message, code=400):
    if not condition:
        raise HTTPException(code, message)


def validate(draft, seconds):
    require(draft.title.strip(), "请填写课程名称")
    require(draft.stops, "请至少添加一道随堂互动")
    require(len(draft.quiz) in (0, 3, 4, 5), "课末测验请设置 3 至 5 题，或移除测验")
    validate_questions(draft, seconds)


def validate_questions(draft, seconds):
    last = 0
    for group, questions in (("随堂互动", draft.stops), ("课末测验", draft.quiz)):
        for i, q in enumerate(questions, 1):
            prefix = f"{group}第 {i} 题："
            if group == "随堂互动":
                require(last < q.at <= seconds, prefix + "时间须在片内、晚于 0 秒且不能重复")
                last = q.at
            else:
                require(q.kind == "single", prefix + "请使用单选题")
            require(q.text.strip(), prefix + "请填写题目")
            require(q.explanation.strip(), prefix + "请填写解析或参考答案")
            if q.kind == "open":
                continue
            choices = [v.strip() for v in q.options]
            require(len(choices) >= 2 and all(choices) and len(set(choices)) == len(choices),
                    prefix + "至少两个选项，不能留空或重复")
            require(set(q.correct) <= set(range(len(choices))) and
                    len(set(q.correct)) == len(q.correct) and
                    (len(q.correct) == 1 if q.kind == "single" else len(q.correct) >= 2),
                    prefix + "单选请标记一个正确答案，多选至少两个")


def with_transcript(work):
    """旧课堂工程按剪辑时使用的原始字幕范围恢复句末时间。"""
    if work.get("cues"):
        return work
    wid = work["id"]
    seconds = work["seconds"]
    duo_clips = {"m4boardduo0001", "m4boardduoclean0001", "m4boardduolight0001"}
    try:
        if wid == "cubic-100":
            path = store.data_dir() / "board/lesson100/script.json"
            rows = json.loads(path.read_text(encoding="utf8"))
            cues = []
            for i, row in enumerate(rows):
                next_time = rows[i + 1]["at"] if i + 1 < len(rows) else seconds
                cues.append(dict(text=row["text"].replace("|", ""), start=row["at"],
                                 end=min(row.get("end", next_time), seconds)))
        elif wid in duo_clips or wid in {"cls100s000001", "m4board30s0001"}:
            path = store.data_dir() / "classroom_sample_100/timeline.json"
            timeline = json.loads(path.read_text(encoding="utf8"))
            rows = timeline["timeline"]
            offset = -timeline.get("intro", 0)
            if wid in duo_clips:
                rows = rows[11:18]
                offset = rows[0]["speech_start"]
            elif wid == "m4board30s0001":
                rows = rows[12:19]
                offset = 60.91
            cues = [dict(text=row["text"], start=max(0, round(row["speech_start"] - offset, 3)),
                         end=min(seconds, round(row["speech_end"] - offset, 3))) for row in rows]
        else:
            return work
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        # 旧工程文件缺失时仍可手工提供讲稿。
        return work
    return dict(work, cues=cues)


def works(state):
    items = state["works"] + state["duo"]["works"]
    unique = {}
    for w in sorted(items, key=lambda w: w.get("created_at") or ""):
        if w.get("video") and w.get("id") and w.get("seconds"):
            unique[w["video"]] = with_transcript(w)
    return sorted(unique.values(), key=lambda w: w.get("created_at") or "", reverse=True)


def video(path):
    root = store.data_dir().resolve()
    file = (root / path).resolve()
    require(file.is_relative_to(root) and file.suffix.lower() == ".mp4" and file.is_file(),
            "成片文件不存在，请重新合成", 404)
    return file


def find(state, cid):
    course = state.get("courses", {}).get(cid)
    require(course, "找不到该课程", 404)
    return course


@router.get("/courses")
def editor():
    return FileResponse(WEB / "courses.html")


@router.get("/api/courses")
def catalog():
    with store.course_state() as state:
        rows = [{"id": c["id"], "title": c["draft"]["title"], "updated": c["updated"],
                 "published": c.get("published", {}).get("title"),
                 "changed": c["draft"] != c.get("published"),
                 "count": len(c["draft"]["stops"]), "quiz": len(c["draft"]["quiz"])}
                for c in state.get("courses", {}).values()]
        return {"works": works(state), "courses": sorted(rows, key=lambda c: c["updated"], reverse=True)}


@router.get("/api/courses/{cid}")
def read_course(cid: str):
    with store.course_state() as state:
        course = find(state, cid)
        return dict(course, work=with_transcript(course["work"]))


class QuestionRequest(BaseModel):
    model_config = ConfigDict(strict=True)
    id: str = ""
    work: str
    material: str = Field(max_length=12000)
    focus: str = Field(default="", max_length=300)
    stops: int = Field(ge=0, le=5)
    quiz: int = Field(ge=0, le=5)


@router.post("/api/courses/questions")
def suggest_questions(payload: dict):
    """出题与保存分开，模型调用期间释放状态锁。"""
    try:
        params = QuestionRequest.model_validate(payload)
    except ValidationError as exc:
        raise HTTPException(400, "请检查题量，讲稿限 12000 字，命题要求限 300 字") from exc
    require(params.stops + params.quiz, "请至少选择一道题")
    require(params.material.strip(), "请填写讲稿或课程知识点")
    with store.course_state() as state:
        if params.id:
            work = find(state, params.id)["work"]
        else:
            work = next((w for w in works(state) if w["id"] == params.work), None)
        require(work and work["id"] == params.work, "找不到所选成片，请刷新后重试", 404)
        seconds = work["seconds"]
    try:
        result = script.generate_questions(params.material.strip(), params.focus.strip(),
                                           seconds, params.stops, params.quiz)
    except script.ScriptError as exc:
        raise HTTPException(502, str(exc)) from exc
    require(isinstance(result, dict), "AI 返回的题目格式有误，请重新生成", 502)
    try:
        draft = Draft(title="候选题", stops=result.get("stops"), quiz=result.get("quiz"))
    except ValidationError as exc:
        raise HTTPException(502, "AI 返回的题目字段不完整，请重新生成") from exc
    require(len(draft.stops) == params.stops and len(draft.quiz) == params.quiz,
            "AI 返回的题量与要求不符，请重新生成", 502)
    draft.stops.sort(key=lambda q: q.at)
    try:
        validate_questions(draft, seconds)
    except HTTPException as exc:
        raise HTTPException(502, f"AI 题目校验失败，{exc.detail}，请重新生成") from exc
    seen = set()
    for question in draft.stops + draft.quiz:
        text = question.text.strip()
        require(text not in seen, "AI 生成了重复的题目，请重新生成", 502)
        seen.add(text)
        if question.kind == "open":
            question.options = []
            question.correct = []
        if question.kind == "multi":
            require(len(question.correct) < len(question.options), "多选题缺少干扰项，请重新生成", 502)
    return {"stops": draft.stops, "quiz": draft.quiz}


@router.post("/api/courses")
def save(payload: dict):
    try:
        draft = Draft.model_validate(payload.get("draft"))
    except ValidationError as exc:
        raise HTTPException(400, "请检查题型、时间和字数。最多 30 道互动、5 道测验，每项限千字") from exc
    draft.stops.sort(key=lambda q: q.at)
    action = payload.get("action", "save")
    require(action in ("save", "preview", "publish"), "操作无效")
    with store.course_state(write=True) as state:
        cid = payload.get("id")
        require(isinstance(cid, str), "课程编号无效")
        if cid:
            c = find(state, cid)
            require(c["revision"] == payload.get("revision"), "课程已在其他窗口修改，请刷新后再编辑", 409)
            video(c["work"]["video"])
        else:
            work = next((w for w in works(state) if w["id"] == payload.get("work")), None)
            require(work, "请选择平台中的成片")
            source = video(work["video"])
            cid = uuid.uuid4().hex
            c = {"id": cid, "work": dict(work, video=f"courses/{cid}.mp4"), "revision": 0}
        if action != "save":
            validate(draft, c["work"]["seconds"])
        if not c["revision"]:
            target = store.data_dir() / c["work"]["video"]
            target.parent.mkdir(parents=True, exist_ok=True)
            require(target.resolve().is_relative_to(store.data_dir().resolve()), "课程目录无效")
            shutil.copyfile(source, target)
        c.update(draft=draft.model_dump(), revision=c["revision"] + 1,
                 updated=datetime.now().isoformat(timespec="microseconds"))
        if action == "publish" and c.get("published") != c["draft"]:
            c.update(published=c["draft"], version=c["revision"])
        state.setdefault("courses", {})[cid] = c
        return c


def player(c, preview=False, offline=False):
    content = c["draft"] if preview else c.get("published")
    require(content, "课程尚未发布", 404)
    if preview:
        validate(Draft.model_validate(content), c["work"]["seconds"])
    data = dict(content, id=c["id"], version=c["revision"] if preview else c["version"],
                preview=preview, video="lesson.mp4" if offline else "/files/" + c["work"]["video"])
    template = (WEB / "player.html").read_text(encoding="utf-8")
    return template.replace("__COURSE__", json.dumps(data, ensure_ascii=False).replace("<", r"\u003c"))


@router.get("/courses/{cid}/play")
def play(cid: str, preview: bool = False):
    return HTMLResponse(player(read_course(cid), preview), headers={"Cache-Control": "no-store"})


@router.get("/courses/{cid}/export")
def export(cid: str):
    c = read_course(cid)
    html = player(c, offline=True)
    file = video(c["work"]["video"])
    with tempfile.NamedTemporaryFile(dir=store.data_dir(), suffix=".zip", delete=False) as tmp:
        path = Path(tmp.name)
    try:
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("index.html", html)
            archive.write(file, "lesson.mp4")
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return FileResponse(path, filename=c["published"]["title"][:60].translate(
        str.maketrans({x: "_" for x in '/\\:*?"<>|\r\n'})) + ".zip",
        background=BackgroundTask(path.unlink, missing_ok=True))


def score_answers(course, answers):
    stops, quiz = course["stops"], course["quiz"]
    total = 0
    require(0 < len(answers) <= len(stops) + len(quiz), "作答数量无效")
    for i, record in enumerate(answers):
        q = (stops + quiz)[i]
        require(isinstance(record, dict), "作答格式无效")
        for key, value in record.items():
            if q["kind"] == "open":
                require(isinstance(value, str) and value.strip() and len(value) <= 2000, "请填写回答")
            else:
                require(isinstance(value, list) and value and
                        all(type(v) is int and 0 <= v < len(q["options"]) for v in value) and
                        sorted(set(value)) == value and (q["kind"] == "multi" or len(value) == 1),
                        "选项无效")
        keys = {"first"}
        if q["kind"] == "open":
            if q["follow"].strip():
                keys.add("follow")
        elif record.get("first") == sorted(q["correct"]):
            if i >= len(stops):
                total += 1
        elif i < len(stops) and q["hint"].strip():
            keys.add("retry")
        require(record.keys() == keys, "请按顺序完成作答")
    if quiz and len(answers) == len(stops) + len(quiz):
        return round(100 * total / len(quiz))


@router.put("/api/courses/{cid}/records/{session}")
def record(cid: str, session: str, payload: dict):
    try:
        key = cid + ":" + str(uuid.UUID(session))
    except ValueError as exc:
        raise HTTPException(400, "学习编号无效") from exc
    with store.course_state(write=True) as state:
        c = find(state, cid)
        require(c.get("published") and payload.get("version") == c["version"], "课程已更新，请刷新", 409)
        key += ":" + str(c["version"])
        answers = payload.get("answers")
        require(isinstance(answers, list), "作答格式无效")
        score = score_answers(c["published"], answers)
        records = state.setdefault("lesson_records", {})
        old = records.get(key, {}).get("answers", [])
        require(all(a == b for a, b in zip(old, answers)), "已有不同的作答，请重新开始", 409)
        if len(answers) > len(old):
            records[key] = dict(lesson=cid, version=c["version"], answers=answers,
                                quiz_score=score, updated_at=datetime.now().isoformat(timespec="seconds"))
        return {"saved": True}
