"""FastAPI 入口：提供素材上传、状态查询和本地文件访问。"""

from __future__ import annotations

import io
import uuid
from datetime import datetime
from pathlib import Path

import uvicorn
from docx import Document
from fastapi import Body, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse

from talkingme import avatar as avatar_lib
from talkingme import classroom as classroom_lib
from talkingme import compose as compose_lib
from talkingme import sample as sample_lib
from talkingme import script as script_lib
from talkingme import store, courses
from talkingme import voice as voice_lib

# 前端页面所在目录
WEB_DIR = Path(__file__).resolve().parent / "web"

app = FastAPI(title="会讲课的『我』")
app.include_router(courses.router)

# 扩展名到素材类型的映射
PHOTO_EXTS = {".jpg", ".jpeg", ".png"}
AUDIO_EXTS = {".m4a", ".mp3", ".wav"}
TEXT_EXTS = {".txt", ".md", ".docx"}


def _kind_of(filename: str) -> str | None:
    """根据扩展名判断素材类型，无法识别时返回 None。"""
    suffix = Path(filename or "").suffix.lower()
    if suffix in PHOTO_EXTS:
        return "photo"
    if suffix in AUDIO_EXTS:
        return "audio"
    if suffix in TEXT_EXTS:
        return "text"
    return None


def _extract_text(filename: str, content: bytes) -> str:
    """从文本文件或 Word 文档中提取文字。"""
    suffix = Path(filename).suffix.lower()
    if suffix == ".docx":
        # 直接从内存读取，避免产生临时文件
        try:
            document = Document(io.BytesIO(content))
        except Exception as exc:  # python-docx 的异常类型较多，统一转成友好提示
            raise HTTPException(
                status_code=400, detail=f"无法读取 Word 文档：{filename}"
            ) from exc
        return "\n".join(paragraph.text for paragraph in document.paragraphs)

    # 纯文本：优先 UTF-8（含 BOM），再尝试 GBK
    for encoding in ("utf-8-sig", "gbk"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise HTTPException(status_code=400, detail=f"无法识别文本编码：{filename}")


def _read_duo(state: dict) -> dict:
    """读取双人状态，缺失字段用默认值补齐。"""
    duo = store.default_state()["duo"]
    current = state.get("duo")
    if isinstance(current, dict):
        for key, value in current.items():
            if key in duo:
                duo[key] = value
    voices = dict(duo["voices"])
    current_voices = duo.get("voices")
    if isinstance(current_voices, dict):
        for key in ("A", "B"):
            value = current_voices.get(key)
            if isinstance(value, str) and value.strip():
                voices[key] = value.strip()
    duo["voices"] = voices
    if not isinstance(duo.get("cues"), list):
        duo["cues"] = []
    if not isinstance(duo.get("works"), list):
        duo["works"] = []
    return duo


def _find_asset(state: dict, asset_id: str | None, kind: str):
    """按编号找素材，找不到时返回 None。"""
    if not asset_id:
        return None
    return next(
        (
            item
            for item in state.get("assets", [])
            if item.get("id") == asset_id and item.get("kind") == kind
        ),
        None,
    )


def _asset_path(asset: dict) -> Path:
    """把素材的相对路径解析成 data/ 内的绝对路径。"""
    base = store.data_dir().resolve()
    target = (base / str(asset.get("path") or "")).resolve()
    if not target.is_relative_to(base) or not target.is_file():
        raise HTTPException(status_code=400, detail="素材文件不存在，请重新上传")
    return target


def _duo_engine(payload: dict | None, allowed: tuple[str, ...], 名称: str) -> str:
    """读取请求里的引擎参数，默认 auto。"""
    engine = "auto"
    if payload is not None and payload.get("engine") is not None:
        requested = payload.get("engine")
        if requested not in allowed:
            raise HTTPException(
                status_code=400,
                detail=f"{名称}只能是 " + "、".join(allowed),
            )
        engine = requested
    return engine


@app.get("/")
def index():
    """返回素材上传页面。"""
    page = WEB_DIR / "index.html"
    if not page.is_file():
        raise HTTPException(status_code=404, detail="页面文件不存在")
    return FileResponse(page)


@app.get("/lesson")
def lesson_page():
    """互动播放器与离线课件共用页面。"""
    return FileResponse(WEB_DIR / "lesson.html")


@app.put("/api/lesson/records/{session}")
def save_lesson_record(session: str, answers: dict = Body(...)):
    """保存本机匿名试学进度。"""
    try:
        session = str(uuid.UUID(session))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="试学编号无效") from exc
    try:
        classroom_lib.validate_cubic_answers(answers)
        store.save_lesson_record(session, answers)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (RuntimeError, OSError) as exc:
        raise HTTPException(status_code=500, detail="学习记录写入失败，请检查数据目录") from exc
    return {"saved": True}


@app.get("/api/state")
def get_state():
    """返回全部状态。"""
    try:
        return store.read()
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/run/script")
def run_script(payload: dict | None = Body(default=None)):
    """调用 DeepSeek 根据原文生成讲稿，并保存到状态。"""
    minutes = 0.5
    if payload is not None and "minutes" in payload:
        try:
            minutes = float(payload["minutes"])
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="讲解时长必须是数字") from exc
    if not (0 < minutes <= 10):
        raise HTTPException(status_code=400, detail="讲解时长必须在 0 到 10 分钟之间")

    state = store.read()
    source_text = state.get("source_text", "")
    if not source_text.strip():
        raise HTTPException(status_code=400, detail="请先上传讲解文本")

    try:
        result = script_lib.make_script(source_text, minutes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except script_lib.ScriptError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    store.update(script=result)
    return result


@app.put("/api/script")
def save_script(payload: dict = Body(...)):
    """保存手工修改后的讲稿。"""
    state = store.read()
    try:
        result = script_lib.validate_script(
            payload, state.get("source_text", "")
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    store.update(script=result)
    return result


@app.post("/api/run/voice")
def run_voice(payload: dict | None = Body(default=None)):
    """分析选中录音的平均音高和语速。"""
    state = store.read()
    ref_id = state.get("ref_audio_id")
    asset = next(
        (
            item
            for item in state.get("assets", [])
            if item.get("id") == ref_id and item.get("kind") == "audio"
        ),
        None,
    )
    if asset is None:
        raise HTTPException(status_code=400, detail="请先上传并选择一段录音")

    base = store.data_dir().resolve()
    audio_path = (base / asset.get("path", "")).resolve()
    if not audio_path.is_relative_to(base) or not audio_path.is_file():
        raise HTTPException(status_code=400, detail="录音文件不存在")

    text = state.get("source_text", "")
    if payload is not None and payload.get("text") is not None:
        override = payload.get("text")
        if not isinstance(override, str):
            raise HTTPException(status_code=400, detail="朗读文字必须是字符串")
        text = override
    if not text.strip():
        raise HTTPException(status_code=400, detail="请先上传讲解文本")

    try:
        result = voice_lib.analyze(audio_path, text)
    except (ValueError, voice_lib.VoiceError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    store.update(voice=result)
    return result


@app.post("/api/run/speech")
def run_speech(payload: dict | None = Body(default=None)):
    """把当前讲稿合成为 data/speech.wav。"""
    state = store.read()
    if not state.get("script"):
        raise HTTPException(status_code=400, detail="请先生成讲稿")

    engine = "auto"
    if payload is not None and payload.get("engine") is not None:
        requested = payload.get("engine")
        if requested not in ("auto", "edge", "system"):
            raise HTTPException(
                status_code=400,
                detail="语音引擎只能是 auto、edge 或 system",
            )
        engine = requested

    # 系统语音不依赖音色分析；edge-tts 需要音高和语速来调整参数
    if engine != "system" and not state.get("voice"):
        raise HTTPException(status_code=400, detail="请先分析录音音色")

    try:
        result = voice_lib.speak(
            state.get("script"), state.get("voice"), engine=engine
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except voice_lib.VoiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    store.update(cues=result["cues"], speech_path=result["path"])
    return result


@app.post("/api/run/avatar")
def run_avatar(payload: dict | None = Body(default=None)):
    """把选中的照片和已合成的语音做成 data/avatar.mp4。"""
    engine = "auto"
    if payload is not None and payload.get("engine") is not None:
        requested = payload.get("engine")
        if requested not in avatar_lib.ENGINES:
            raise HTTPException(
                status_code=400,
                detail="数字人引擎只能是 auto、wav2lip 或 still",
            )
        engine = requested

    state = store.read()
    portrait_id = state.get("portrait_id")
    asset = next(
        (
            item
            for item in state.get("assets", [])
            if item.get("id") == portrait_id and item.get("kind") == "photo"
        ),
        None,
    )
    if asset is None:
        raise HTTPException(status_code=400, detail="请先上传并选择一张照片")

    base = store.data_dir().resolve()
    photo_path = (base / asset.get("path", "")).resolve()
    if not photo_path.is_relative_to(base) or not photo_path.is_file():
        raise HTTPException(status_code=400, detail="照片文件不存在")

    speech_rel = state.get("speech_path")
    if not isinstance(speech_rel, str) or not speech_rel:
        raise HTTPException(status_code=400, detail="请先生成语音")
    speech_path = (base / speech_rel).resolve()
    if not speech_path.is_relative_to(base) or not speech_path.is_file():
        raise HTTPException(
            status_code=400, detail="语音文件不存在，请重新生成"
        )

    try:
        result = avatar_lib.make_talking(photo_path, speech_path, engine)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except avatar_lib.AvatarError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    store.update(avatar=result)
    return result


@app.post("/api/run/compose")
def run_compose():
    """把形象视频、语音、讲稿和字幕合成独立的单人成片。"""
    state = store.read()
    script = state.get("script")
    if not isinstance(script, dict):
        raise HTTPException(status_code=400, detail="请先生成讲稿")

    avatar_data = state.get("avatar")
    avatar_rel = (
        avatar_data.get("video") if isinstance(avatar_data, dict) else None
    )
    if not isinstance(avatar_rel, str) or not avatar_rel:
        raise HTTPException(status_code=400, detail="请先生成形象视频")

    speech_rel = state.get("speech_path")
    if not isinstance(speech_rel, str) or not speech_rel:
        raise HTTPException(status_code=400, detail="请先生成语音")

    base = store.data_dir().resolve()
    avatar_path = (base / avatar_rel).resolve()
    if not avatar_path.is_relative_to(base) or not avatar_path.is_file():
        raise HTTPException(
            status_code=400, detail="形象视频文件不存在，请重新生成"
        )
    speech_path = (base / speech_rel).resolve()
    if not speech_path.is_relative_to(base) or not speech_path.is_file():
        raise HTTPException(
            status_code=400, detail="语音文件不存在，请重新生成"
        )

    try:
        result = compose_lib.compose(
            avatar_path,
            speech_path,
            script,
            state.get("cues") or [],
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except compose_lib.ComposeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    works = state.get("works")
    if not isinstance(works, list):
        works = []
    work = {
        "id": uuid.uuid4().hex[:12],
        "cues": state.get("cues", []),
        "video": result["video"],
        "title": result["title"],
        "seconds": result["seconds"],
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    store.update(works=works + [work])
    return work


@app.put("/api/classroom")
def save_classroom(payload: dict = Body(...)):
    """保存课堂编排：课题、双师立场卡、时间轴和投票分支。"""
    try:
        project = classroom_lib.validate(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return store.update(classroom=project)


@app.post("/api/run/classroom/dialogue")
def run_classroom_dialogue(payload: dict | None = Body(default=None)):
    """根据课堂编排生成双人对话，并同步到双人成片。"""
    minutes = 1.0
    if payload is not None and "minutes" in payload:
        try:
            minutes = float(payload["minutes"])
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="讲解时长必须是数字") from exc
    if not (0 < minutes <= 10):
        raise HTTPException(status_code=400, detail="讲解时长必须在 0 到 10 分钟之间")

    state = store.read()
    project = state.get("classroom")
    if not isinstance(project, dict) or not str(project.get("topic") or "").strip():
        raise HTTPException(status_code=400, detail="请先填写课堂编排")

    try:
        result = script_lib.make_scc_dialogue(project, minutes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except script_lib.ScriptError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    duo = _read_duo(state)
    stance_a = project.get("stance_a") or {}
    stance_b = project.get("stance_b") or {}
    duo["mode"] = "teachers"
    duo["name_a"] = str(stance_a.get("name") or "过程派")[:12]
    duo["name_b"] = str(stance_b.get("name") or "对象派")[:12]
    duo["script"] = result
    duo["cues"] = []
    duo["speech_path"] = None
    duo["avatar"] = None
    return store.update(duo=duo)


@app.post("/api/classroom/preset")
def load_classroom_preset():
    """载入文档里的 0.999… 示例，并同步到双人成片。"""
    state = store.read()
    project = classroom_lib.preset_project()
    duo = _read_duo(state)
    preset = classroom_lib.duo_preset()
    for key in ("mode", "name_a", "name_b", "voices", "script"):
        duo[key] = preset[key]
    duo["cues"] = []
    duo["speech_path"] = None
    duo["avatar"] = None
    store.update(classroom=project, duo=duo)
    return {"classroom": project, "duo": duo}


@app.get("/api/classroom/sample")
def get_classroom_sample():
    """返回 100 秒课堂样片的产物、流水线状态和分镜清单。"""
    return sample_lib.describe()


@app.post("/api/classroom/sample/render")
def render_classroom_sample():
    """用已有万相镜头重新合成课堂样片，不调用云端。"""
    try:
        return sample_lib.render()
    except sample_lib.SampleError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.put("/api/duo/config")
def update_duo_config(payload: dict = Body(...)):
    """保存双人模式、角色照片、名字和音色。"""
    state = store.read()
    duo = _read_duo(state)
    changed_mode = False
    changed_voices = False
    changed_photos = False

    if "mode" in payload:
        mode = payload.get("mode")
        if mode not in script_lib.DIALOGUE_MODES:
            raise HTTPException(
                status_code=400, detail="双人模式只能是双教师或一师一生"
            )
        changed_mode = mode != duo["mode"]
        duo["mode"] = mode

    for field, label in (("name_a", "A"), ("name_b", "B")):
        if field not in payload:
            continue
        value = payload.get(field)
        if not isinstance(value, str) or not value.strip():
            raise HTTPException(
                status_code=400, detail=f"角色 {label} 的名字不能为空"
            )
        name = value.replace("\n", " ").strip()
        if len(name) > 12:
            raise HTTPException(
                status_code=400, detail=f"角色 {label} 的名字不能超过 12 个字"
            )
        duo[field] = name

    for field, label in (("photo_a_id", "A"), ("photo_b_id", "B")):
        if field not in payload:
            continue
        value = payload.get(field)
        if value is None:
            duo[field] = None
            changed_photos = True
            continue
        if not isinstance(value, str) or not value:
            raise HTTPException(
                status_code=400, detail=f"角色 {label} 的照片编号不正确"
            )
        if _find_asset(state, value, "photo") is None:
            raise HTTPException(
                status_code=400, detail=f"角色 {label} 的照片不存在"
            )
        changed_photos = changed_photos or value != duo[field]
        duo[field] = value

    if "voices" in payload:
        voices = payload.get("voices")
        if not isinstance(voices, dict):
            raise HTTPException(status_code=400, detail="双人音色格式不正确")
        merged = dict(duo["voices"])
        for key in ("A", "B"):
            if key not in voices:
                continue
            value = voices.get(key)
            if not isinstance(value, str) or value not in voice_lib.DUO_VOICES:
                raise HTTPException(
                    status_code=400, detail=f"角色 {key} 的音色不在可选范围内"
                )
            changed_voices = changed_voices or value != merged[key]
            merged[key] = value
        duo["voices"] = merged

    # 修改脚本或音色后，旧语音和旧形象都失效；换照片只需要重做形象
    if changed_mode:
        duo["script"] = None
        duo["cues"] = []
        duo["speech_path"] = None
        duo["avatar"] = None
    if changed_voices:
        duo["cues"] = []
        duo["speech_path"] = None
        duo["avatar"] = None
    if changed_photos:
        duo["avatar"] = None

    return store.update(duo=duo)


@app.post("/api/run/duo/script")
def run_duo_script(payload: dict | None = Body(default=None)):
    """根据讲解原文生成双人对话。"""
    minutes = 0.5
    if payload is not None and "minutes" in payload:
        try:
            minutes = float(payload["minutes"])
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="讲解时长必须是数字") from exc
    if not (0 < minutes <= 10):
        raise HTTPException(status_code=400, detail="讲解时长必须在 0 到 10 分钟之间")

    state = store.read()
    duo = _read_duo(state)
    source_text = state.get("source_text", "")
    if not source_text.strip():
        raise HTTPException(status_code=400, detail="请先上传讲解文本")

    try:
        result = script_lib.make_dialogue(
            source_text, minutes, duo.get("mode", "teachers")
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except script_lib.ScriptError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    duo["script"] = result
    duo["cues"] = []
    duo["speech_path"] = None
    duo["avatar"] = None
    store.update(duo=duo)
    return result


@app.put("/api/duo/script")
def save_duo_script(payload: dict = Body(...)):
    """保存手工修改后的双人对话。"""
    state = store.read()
    duo = _read_duo(state)
    try:
        result = script_lib.validate_dialogue(
            payload, state.get("source_text", "")
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    duo["script"] = result
    duo["cues"] = []
    duo["speech_path"] = None
    duo["avatar"] = None
    store.update(duo=duo)
    return result


@app.post("/api/run/duo/speech")
def run_duo_speech(payload: dict | None = Body(default=None)):
    """把双人对话按角色音色合成为 data/duo_speech.wav。"""
    engine = _duo_engine(
        payload, ("auto", "edge", "system"), "语音引擎"
    )
    state = store.read()
    duo = _read_duo(state)
    if not isinstance(duo.get("script"), dict):
        raise HTTPException(status_code=400, detail="请先生成双人对话")

    try:
        result = voice_lib.speak_dialogue(
            duo["script"],
            duo.get("voices"),
            engine=engine,
            voice_data=state.get("voice"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except voice_lib.VoiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    duo["cues"] = result["cues"]
    duo["speech_path"] = result["path"]
    duo["avatar"] = None
    store.update(duo=duo)
    return result


@app.post("/api/run/duo/avatar")
def run_duo_avatar(payload: dict | None = Body(default=None)):
    """为两位角色分别生成形象视频，并保证只有说话者在动嘴。"""
    engine = _duo_engine(payload, avatar_lib.DUO_ENGINES, "数字人引擎")
    state = store.read()
    duo = _read_duo(state)

    photo_paths = {}
    for field, label in (("photo_a_id", "A"), ("photo_b_id", "B")):
        asset = _find_asset(state, duo.get(field), "photo")
        if asset is None:
            raise HTTPException(
                status_code=400, detail=f"请先为角色 {label} 选择照片"
            )
        photo_paths[label] = _asset_path(asset)

    speech_rel = duo.get("speech_path")
    if not isinstance(speech_rel, str) or not speech_rel:
        raise HTTPException(status_code=400, detail="请先生成双人语音")
    base = store.data_dir().resolve()
    speech_path = (base / speech_rel).resolve()
    if not speech_path.is_relative_to(base) or not speech_path.is_file():
        raise HTTPException(
            status_code=400, detail="双人语音文件不存在，请重新生成"
        )

    try:
        result = avatar_lib.make_duo(
            photo_paths["A"],
            photo_paths["B"],
            speech_path,
            duo.get("cues") or [],
            engine=engine,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except avatar_lib.AvatarError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    duo["avatar"] = result
    store.update(duo=duo)
    return result


@app.post("/api/run/duo/compose")
def run_duo_compose():
    """把两段形象视频、双人语音和字幕合成独立的双人成片。"""
    state = store.read()
    duo = _read_duo(state)
    script = duo.get("script")
    if not isinstance(script, dict):
        raise HTTPException(status_code=400, detail="请先生成双人对话")

    avatar_data = duo.get("avatar")
    if not isinstance(avatar_data, dict):
        raise HTTPException(status_code=400, detail="请先生成双人形象视频")
    avatar_rel = {}
    for key in ("a", "b"):
        item = avatar_data.get(key)
        rel = item.get("video") if isinstance(item, dict) else None
        if not isinstance(rel, str) or not rel:
            raise HTTPException(
                status_code=400, detail="请先生成双人形象视频"
            )
        avatar_rel[key] = rel

    speech_rel = duo.get("speech_path")
    if not isinstance(speech_rel, str) or not speech_rel:
        raise HTTPException(status_code=400, detail="请先生成双人语音")

    base = store.data_dir().resolve()
    paths = {}
    for key, rel in avatar_rel.items():
        target = (base / rel).resolve()
        if not target.is_relative_to(base) or not target.is_file():
            raise HTTPException(
                status_code=400, detail="双人形象视频不存在，请重新生成"
            )
        paths[key] = target
    speech_path = (base / speech_rel).resolve()
    if not speech_path.is_relative_to(base) or not speech_path.is_file():
        raise HTTPException(
            status_code=400, detail="双人语音文件不存在，请重新生成"
        )

    names = {"A": duo.get("name_a"), "B": duo.get("name_b")}
    try:
        result = compose_lib.compose_duo(
            paths["a"],
            paths["b"],
            speech_path,
            script,
            duo.get("cues") or [],
            names=names,
            mode=duo.get("mode", "teachers"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except compose_lib.ComposeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    work = {
        "id": uuid.uuid4().hex[:12],
        "video": result["video"],
        "title": result["title"],
        "seconds": result["seconds"],
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "kind": "duo",
        "cues": duo.get("cues", []),
        "mode": duo.get("mode", "teachers"),
        "role_a": duo.get("name_a"),
        "role_b": duo.get("name_b"),
    }
    works = duo.get("works")
    if not isinstance(works, list):
        works = []
    duo["works"] = works + [work]
    store.update(duo=duo)
    return work


@app.post("/api/upload")
async def upload(files: list[UploadFile] = File(...)):
    """接收素材文件，保存到 data/assets/ 并更新状态。"""
    if not files:
        raise HTTPException(status_code=400, detail="没有收到任何文件")

    # 第一步：校验全部扩展名，避免处理到一半才发现不支持的类型
    kinds: list[str] = []
    for item in files:
        kind = _kind_of(item.filename or "")
        if kind is None:
            raise HTTPException(
                status_code=400,
                detail=f"不支持的文件类型：{item.filename or '未命名文件'}",
            )
        kinds.append(kind)

    # 第二步：读取全部内容并提取文本，确认无误后再写磁盘
    contents: list[bytes] = []
    texts: dict[int, str] = {}
    for i, item in enumerate(files):
        content = await item.read()
        contents.append(content)
        if kinds[i] == "text":
            texts[i] = _extract_text(item.filename or "", content)

    # 第三步：保存文件并生成素材记录
    assets_dir = store.data_dir() / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    created_at = datetime.now().isoformat(timespec="seconds")
    new_assets = []
    for i, item in enumerate(files):
        asset_id = uuid.uuid4().hex[:12]
        suffix = Path(item.filename or "").suffix.lower()
        relative_path = f"assets/{asset_id}{suffix}"
        (store.data_dir() / relative_path).write_bytes(contents[i])
        new_assets.append(
            {
                "id": asset_id,
                "name": item.filename or f"未命名{suffix}",
                "kind": kinds[i],
                "path": relative_path,
                "size": len(contents[i]),
                "created_at": created_at,
            }
        )

    # 第四步：合并状态（第一张照片、第一段录音自动选中，最后一个文本覆盖原文）
    current = store.read()
    portrait_id = current.get("portrait_id")
    ref_audio_id = current.get("ref_audio_id")
    for asset in new_assets:
        if asset["kind"] == "photo" and not portrait_id:
            portrait_id = asset["id"]
        if asset["kind"] == "audio" and not ref_audio_id:
            ref_audio_id = asset["id"]

    source_text = current.get("source_text", "")
    text_id = current.get("text_id")
    for i in sorted(texts):
        source_text = texts[i]
        text_id = new_assets[i]["id"]

    # 双人模式下自动把前两张照片分给 A、B，之后可在双人页更换
    duo = _read_duo(current)
    for asset in new_assets:
        if asset["kind"] != "photo":
            continue
        if not duo.get("photo_a_id"):
            duo["photo_a_id"] = asset["id"]
            continue
        if (
            not duo.get("photo_b_id")
            and asset["id"] != duo.get("photo_a_id")
        ):
            duo["photo_b_id"] = asset["id"]

    return store.update(
        assets=current.get("assets", []) + new_assets,
        portrait_id=portrait_id,
        ref_audio_id=ref_audio_id,
        source_text=source_text,
        text_id=text_id,
        duo=duo,
    )


@app.post("/api/select")
def select_asset(payload: dict = Body(...)):
    """把已上传的照片、录音或文本切换为当前使用的素材。"""
    kind = payload.get("kind")
    asset_id = payload.get("id")
    if kind not in ("photo", "audio", "text"):
        raise HTTPException(status_code=400, detail="只能选择照片、录音或文本素材")
    if not isinstance(asset_id, str) or not asset_id:
        raise HTTPException(status_code=400, detail="缺少素材编号")

    state = store.read()
    asset = next(
        (
            item
            for item in state.get("assets", [])
            if item.get("id") == asset_id and item.get("kind") == kind
        ),
        None,
    )
    if asset is None:
        raise HTTPException(status_code=400, detail="素材不存在，请刷新页面后重试")

    base = store.data_dir().resolve()
    asset_path = (base / asset.get("path", "")).resolve()
    if not asset_path.is_relative_to(base) or not asset_path.is_file():
        raise HTTPException(status_code=400, detail="素材文件不存在，请重新上传")

    if kind == "photo":
        return store.update(portrait_id=asset_id)
    if kind == "audio":
        return store.update(ref_audio_id=asset_id)

    # 文本素材：切换后重新读取文件内容，作为讲稿原文
    try:
        content = asset_path.read_bytes()
    except OSError as exc:
        raise HTTPException(
            status_code=400, detail="无法读取文本素材，请重新上传"
        ) from exc
    text = _extract_text(asset.get("name") or asset_path.name, content)
    return store.update(source_text=text, text_id=asset_id)


@app.get("/files/{path:path}")
def get_file(path: str):
    """只允许访问 data/ 目录内的文件。"""
    base = store.data_dir().resolve()
    target = (base / path).resolve()
    # 路径穿越或目录一律拒绝
    if not target.is_relative_to(base) or not target.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    # 密钥与学习记录不作为媒体文件提供。
    if target.name.lower() in {"secrets.json", "state.json", "state.json.tmp"}:
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(target)


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8899)
