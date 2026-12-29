"""合成模块：把形象视频、语音、讲稿和字幕合成 1280×720 成片。"""

from __future__ import annotations

import os
import subprocess
import tempfile
import uuid
import wave
from functools import lru_cache
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

from talkingme import store

# 成片尺寸和帧率
WIDTH = 1280
HEIGHT = 720
FPS = 25

# 左侧白色圆角卡片与数字人位置
CARD_X, CARD_Y, CARD_W, CARD_H = 56, 54, 420, 512
AVATAR_X, AVATAR_Y, AVATAR_W, AVATAR_H = 78, 75, 376, 470

# 右侧标题和要点区域
RIGHT_X = 520
RIGHT_W = WIDTH - RIGHT_X - 56  # 704
TITLE_Y = 78
BULLET_START_Y = 170
BULLET_H = 80
BULLET_GAP = 18

# 双人版式：两张 4:5 人物卡片并排，右侧放标题和要点
DUO_CARD_W, DUO_CARD_H = 360, 450
DUO_CARD_Y = 54
DUO_A_X = 44
DUO_B_X = 444
DUO_NAME_Y = 520
DUO_RIGHT_X = 836
DUO_RIGHT_W = WIDTH - DUO_RIGHT_X - 56  # 388
DUO_BULLET_START_Y = 150
DUO_BULLET_H = 78
DUO_BULLET_GAP = 14
DUO_ACCENT_A = (47, 111, 235)
DUO_ACCENT_B = (27, 158, 90)
DUO_SUB_PREFIX_A = (147, 197, 253, 255)
DUO_SUB_PREFIX_B = (167, 243, 208, 255)

# 底部字幕条
SUB_X, SUB_Y, SUB_W, SUB_H = 56, 610, 1168, 76
SUB_ALPHA = 0.78

# 配色
BG_COLOR = (242, 242, 247)
CARD_COLOR = (255, 255, 255)
TEXT_COLOR = (31, 41, 55)
MUTED_COLOR = (107, 114, 128)
ACCENT_COLOR = (47, 111, 235)
BORDER_COLOR = (229, 231, 235)
BAR_COLOR = (17, 24, 39)

# 中文字体：Windows 用微软雅黑，macOS 用苹方
WINDOWS_FONT = Path("C:/Windows/Fonts/msyh.ttc")
WINDOWS_FONT_BOLD = Path("C:/Windows/Fonts/msyhbd.ttc")
MAC_FONTS = (
    Path("/System/Library/Fonts/PingFang.ttc"),
    Path("/System/Library/Fonts/STHeiti Medium.ttc"),
)


class ComposeError(Exception):
    """合成失败时抛出的异常，消息为中文。"""


def compose(
    avatar_path: str | Path,
    speech_path: str | Path,
    script: dict,
    cues: list[dict],
) -> dict:
    """合成 独立的 MP4 文件，返回成品信息。"""
    avatar = Path(avatar_path)
    speech = Path(speech_path)
    if not avatar.is_file():
        raise ValueError("请先生成形象视频")
    if not speech.is_file():
        raise ValueError("请先生成语音")

    title, bullets = _validate_script(script)
    duration = _speech_duration(speech)
    timeline = _prepare_cues(cues, duration)
    if not timeline:
        raise ValueError("字幕时间轴为空，请先生成语音")

    output = store.data_dir() / "works" / f"final_{uuid.uuid4().hex}.mp4"
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_suffix(".tmp.mp4")

    with tempfile.TemporaryDirectory(prefix="talkingme_compose_") as tmp:
        workdir = Path(tmp)
        background = workdir / "background.png"
        _render_background(title, bullets, background)

        subtitle_paths: list[Path] = []
        for i, (text, _, _) in enumerate(timeline):
            subtitle = workdir / f"subtitle_{i}.png"
            _render_subtitle(text, subtitle)
            subtitle_paths.append(subtitle)

        command = _build_command(
            background,
            avatar,
            speech,
            subtitle_paths,
            timeline,
            duration,
            temp,
        )
        try:
            _run_ffmpeg(command, temp)
            os.replace(temp, output)
        except OSError as exc:
            temp.unlink(missing_ok=True)
            raise ComposeError("保存成片失败") from exc
        except ComposeError:
            temp.unlink(missing_ok=True)
            raise

    return {
        "video": output.relative_to(store.data_dir()).as_posix(),
        "title": title,
        "seconds": round(duration, 3),
    }


def compose_duo(
    avatar_a: str | Path,
    avatar_b: str | Path,
    speech_path: str | Path,
    script: dict,
    cues: list[dict],
    names: dict | None = None,
    mode: str = "teachers",
) -> dict:
    """合成双人成片 独立的 MP4 文件。"""
    avatars = {"A": Path(avatar_a), "B": Path(avatar_b)}
    for key, path in avatars.items():
        if not path.is_file():
            raise ValueError(f"角色 {key} 的形象视频不存在，请先生成形象视频")
    speech = Path(speech_path)
    if not speech.is_file():
        raise ValueError("请先生成双人语音")

    title, bullets = _validate_script(script)
    duration = _speech_duration(speech)
    timeline = _prepare_duo_cues(cues, duration)
    if not timeline:
        raise ValueError("字幕时间轴为空，请先生成双人语音")

    safe_names = _clean_names(names)
    role_mode = mode if mode in ("teachers", "teacher_student") else "teachers"
    output = store.data_dir() / "works" / f"duo_final_{uuid.uuid4().hex}.mp4"
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_suffix(".tmp.mp4")

    with tempfile.TemporaryDirectory(prefix="talkingme_duo_") as tmp:
        workdir = Path(tmp)
        background = workdir / "duo_background.png"
        _render_duo_background(
            title, bullets, safe_names, role_mode, background
        )

        subtitle_paths: list[Path] = []
        for i, (text, speaker, _, _) in enumerate(timeline):
            subtitle = workdir / f"duo_subtitle_{i}.png"
            prefix = f"{safe_names[speaker]}："
            color = (
                DUO_SUB_PREFIX_A
                if speaker == "A"
                else DUO_SUB_PREFIX_B
            )
            _render_subtitle(
                text,
                subtitle,
                prefix=prefix,
                prefix_color=color,
            )
            subtitle_paths.append(subtitle)

        border_a = workdir / "border_a.png"
        border_b = workdir / "border_b.png"
        _render_speaker_border(border_a, DUO_ACCENT_A)
        _render_speaker_border(border_b, DUO_ACCENT_B)

        command = _build_duo_command(
            background,
            avatars["A"],
            avatars["B"],
            speech,
            subtitle_paths,
            timeline,
            border_a,
            border_b,
            duration,
            temp,
        )
        try:
            _run_ffmpeg(command, temp)
            os.replace(temp, output)
        except OSError as exc:
            temp.unlink(missing_ok=True)
            raise ComposeError("保存双人成片失败") from exc
        except ComposeError:
            temp.unlink(missing_ok=True)
            raise

    return {
        "video": output.relative_to(store.data_dir()).as_posix(),
        "title": title,
        "seconds": round(duration, 3),
    }


def _clean_names(names: dict | None) -> dict[str, str]:
    """清洗两位角色的显示名。"""
    result = {"A": "老师A", "B": "老师B"}
    if isinstance(names, dict):
        for key in ("A", "B"):
            value = str(names.get(key) or "").replace("\n", " ").strip()
            if value:
                result[key] = value[:12]
    return result


def _prepare_duo_cues(
    cues: list[dict], duration: float
) -> list[tuple[str, str, float, float]]:
    """清洗双人字幕时间轴，保留说话人。"""
    if not isinstance(cues, list):
        return []

    timeline: list[tuple[str, str, float, float]] = []
    for cue in cues:
        if not isinstance(cue, dict):
            continue
        text = str(cue.get("text") or "").strip()
        if not text:
            continue
        speaker = str(cue.get("speaker") or "A").strip().upper()
        if speaker not in ("A", "B"):
            speaker = "A"
        try:
            start = float(cue.get("start", 0))
            end = float(cue.get("end", 0))
        except (TypeError, ValueError):
            continue
        start = max(0.0, min(start, duration))
        end = max(start, min(end, duration))
        if end - start > 0.01:
            timeline.append((text, speaker, start, end))
    return timeline


def _render_duo_background(
    title: str,
    bullets: list[str],
    names: dict[str, str],
    mode: str,
    path: Path,
) -> None:
    """画双人版式的背景：两张人物卡、角色名、右侧标题和要点。"""
    image = Image.new("RGB", (WIDTH, HEIGHT), BG_COLOR)
    draw = ImageDraw.Draw(image)

    for x in (DUO_A_X, DUO_B_X):
        draw.rounded_rectangle(
            (
                x + 3,
                DUO_CARD_Y + 6,
                x + DUO_CARD_W + 3,
                DUO_CARD_Y + DUO_CARD_H + 6,
            ),
            radius=28,
            fill=(228, 230, 237),
        )
        draw.rounded_rectangle(
            (x, DUO_CARD_Y, x + DUO_CARD_W, DUO_CARD_Y + DUO_CARD_H),
            radius=28,
            fill=CARD_COLOR,
        )

    title_font = _fit_font(
        title, max_size=38, max_width=DUO_RIGHT_W, bold=True
    )
    draw.text(
        (DUO_RIGHT_X, TITLE_Y),
        title,
        font=title_font,
        fill=TEXT_COLOR,
        anchor="la",
    )

    number_font = _load_font(20, bold=True)
    y = DUO_BULLET_START_Y
    for index, bullet in enumerate(bullets, start=1):
        draw.rounded_rectangle(
            (DUO_RIGHT_X, y, DUO_RIGHT_X + DUO_RIGHT_W, y + DUO_BULLET_H),
            radius=16,
            fill=CARD_COLOR,
            outline=BORDER_COLOR,
            width=1,
        )
        center_y = y + DUO_BULLET_H // 2
        draw.ellipse(
            (DUO_RIGHT_X + 18, center_y - 18, DUO_RIGHT_X + 54, center_y + 18),
            fill=(232, 240, 254),
        )
        draw.text(
            (DUO_RIGHT_X + 36, center_y),
            str(index),
            font=number_font,
            fill=ACCENT_COLOR,
            anchor="mm",
        )
        bullet_font = _fit_font(
            bullet, max_size=23, max_width=DUO_RIGHT_W - 84
        )
        draw.text(
            (DUO_RIGHT_X + 68, center_y),
            bullet,
            font=bullet_font,
            fill=TEXT_COLOR,
            anchor="lm",
        )
        y += DUO_BULLET_H + DUO_BULLET_GAP

    # 人物卡片下方的角色名
    name_font = _load_font(17, bold=True)
    role_font = _load_font(12)
    roles = (
        {"A": "教师", "B": "学生"}
        if mode == "teacher_student"
        else {"A": "教师", "B": "教师"}
    )
    for key, x in (("A", DUO_A_X), ("B", DUO_B_X)):
        center_x = x + DUO_CARD_W // 2
        draw.text(
            (center_x, DUO_NAME_Y),
            names[key],
            font=name_font,
            fill=TEXT_COLOR,
            anchor="ma",
        )
        draw.text(
            (center_x, DUO_NAME_Y + 24),
            roles[key],
            font=role_font,
            fill=MUTED_COLOR,
            anchor="ma",
        )

    # 右上角“AI 生成 · 本人授权”
    mark = "AI 生成 · 本人授权"
    mark_font = _load_font(17)
    bbox = draw.textbbox((0, 0), mark, font=mark_font)
    text_width = bbox[2] - bbox[0]
    text_height = bbox[3] - bbox[1]
    pill_right = DUO_RIGHT_X + DUO_RIGHT_W
    pill_top = 22
    pill_height = text_height + 14
    pill_left = pill_right - text_width - 28
    draw.rounded_rectangle(
        (pill_left, pill_top, pill_right, pill_top + pill_height),
        radius=pill_height // 2,
        fill=CARD_COLOR,
        outline=BORDER_COLOR,
        width=1,
    )
    draw.text(
        ((pill_left + pill_right) // 2, pill_top + pill_height // 2),
        mark,
        font=mark_font,
        fill=MUTED_COLOR,
        anchor="mm",
    )

    bar_fill = _blend(BAR_COLOR, BG_COLOR, SUB_ALPHA)
    draw.rounded_rectangle(
        (SUB_X, SUB_Y, SUB_X + SUB_W, SUB_Y + SUB_H),
        radius=18,
        fill=bar_fill,
    )

    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, format="PNG")


def _render_speaker_border(path: Path, color: tuple[int, int, int]) -> None:
    """画一张透明的高亮边框 PNG，叠加在正在说话的角色卡片上。"""
    image = Image.new("RGBA", (DUO_CARD_W, DUO_CARD_H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        (2, 2, DUO_CARD_W - 3, DUO_CARD_H - 3),
        radius=26,
        outline=(*color, 255),
        width=5,
    )
    image.save(path, format="PNG")


def _enable_expression(
    timeline: list[tuple[str, str, float, float]], speaker: str
) -> str:
    """生成 FFmpeg 的 enable 表达式，只在对应角色说话时显示边框。"""
    parts = [
        f"between(t,{start:.3f},{end:.3f})"
        for _, item_speaker, start, end in timeline
        if item_speaker == speaker
    ]
    return "+".join(parts) if parts else "0"


def _validate_script(script: dict) -> tuple[str, list[str]]:
    """取出标题和要点，并检查数量是否适合版面。"""
    if not isinstance(script, dict):
        raise ValueError("请先生成讲稿")

    title = str(script.get("title") or "").replace("\n", " ").strip()
    bullets = [
        str(item).replace("\n", " ").strip()
        for item in (script.get("bullets") or [])
        if item is not None
    ]
    bullets = [item for item in bullets if item]

    if not title:
        raise ValueError("讲稿缺少标题")
    if not (2 <= len(bullets) <= 4):
        raise ValueError("要点需要 2 到 4 条")
    return title, bullets


def _speech_duration(speech_path: str | Path) -> float:
    """读取 16kHz 单声道 WAV 的时长（秒）。"""
    try:
        with wave.open(str(speech_path), "rb") as wf:
            channels = wf.getnchannels()
            sample_width = wf.getsampwidth()
            sample_rate = wf.getframerate()
            frame_count = wf.getnframes()
    except (OSError, wave.Error) as exc:
        raise ComposeError("无法读取语音文件") from exc

    if channels != 1 or sample_width != 2 or sample_rate != 16000:
        raise ComposeError("语音必须是 16kHz 单声道 WAV，请重新生成语音")

    duration = frame_count / sample_rate
    if duration <= 0:
        raise ComposeError("语音文件为空，请重新生成语音")
    return duration


def _prepare_cues(
    cues: list[dict], duration: float
) -> list[tuple[str, float, float]]:
    """清洗字幕时间轴，并裁剪到语音时长范围内。"""
    if not isinstance(cues, list):
        return []

    timeline: list[tuple[str, float, float]] = []
    for cue in cues:
        if not isinstance(cue, dict):
            continue
        text = str(cue.get("text") or "").strip()
        if not text:
            continue
        try:
            start = float(cue.get("start", 0))
            end = float(cue.get("end", 0))
        except (TypeError, ValueError):
            continue
        start = max(0.0, min(start, duration))
        end = max(start, min(end, duration))
        if end - start > 0.01:
            timeline.append((text, start, end))
    return timeline


def _render_background(title: str, bullets: list[str], path: Path) -> None:
    """用 Pillow 画浅灰背景、白色卡片、标题、要点卡片和字幕条。"""
    image = Image.new("RGB", (WIDTH, HEIGHT), BG_COLOR)
    draw = ImageDraw.Draw(image)

    # 左侧卡片加一层很浅的投影
    draw.rounded_rectangle(
        (CARD_X + 3, CARD_Y + 6, CARD_X + CARD_W + 3, CARD_Y + CARD_H + 6),
        radius=28,
        fill=(228, 230, 237),
    )
    draw.rounded_rectangle(
        (CARD_X, CARD_Y, CARD_X + CARD_W, CARD_Y + CARD_H),
        radius=28,
        fill=CARD_COLOR,
    )

    # 右侧标题
    title_font = _fit_font(
        title, max_size=40, max_width=RIGHT_W, bold=True
    )
    draw.text(
        (RIGHT_X, TITLE_Y), title, font=title_font, fill=TEXT_COLOR, anchor="la"
    )

    # 带序号的要点卡片
    number_font = _load_font(22, bold=True)
    y = BULLET_START_Y
    for index, bullet in enumerate(bullets, start=1):
        draw.rounded_rectangle(
            (RIGHT_X, y, RIGHT_X + RIGHT_W, y + BULLET_H),
            radius=18,
            fill=CARD_COLOR,
            outline=BORDER_COLOR,
            width=1,
        )
        center_y = y + BULLET_H // 2
        draw.ellipse(
            (RIGHT_X + 22, center_y - 20, RIGHT_X + 62, center_y + 20),
            fill=(232, 240, 254),
        )
        draw.text(
            (RIGHT_X + 42, center_y),
            str(index),
            font=number_font,
            fill=ACCENT_COLOR,
            anchor="mm",
        )
        bullet_font = _fit_font(
            bullet, max_size=27, max_width=RIGHT_W - 96
        )
        draw.text(
            (RIGHT_X + 80, center_y),
            bullet,
            font=bullet_font,
            fill=TEXT_COLOR,
            anchor="lm",
        )
        y += BULLET_H + BULLET_GAP

    # 右上角“AI 生成 · 本人授权”
    mark = "AI 生成 · 本人授权"
    mark_font = _load_font(17)
    bbox = draw.textbbox((0, 0), mark, font=mark_font)
    text_width = bbox[2] - bbox[0]
    text_height = bbox[3] - bbox[1]
    pill_right = RIGHT_X + RIGHT_W
    pill_top = 22
    pill_height = text_height + 14
    pill_left = pill_right - text_width - 28
    draw.rounded_rectangle(
        (pill_left, pill_top, pill_right, pill_top + pill_height),
        radius=pill_height // 2,
        fill=CARD_COLOR,
        outline=BORDER_COLOR,
        width=1,
    )
    draw.text(
        ((pill_left + pill_right) // 2, pill_top + pill_height // 2),
        mark,
        font=mark_font,
        fill=MUTED_COLOR,
        anchor="mm",
    )

    # 半透明深色字幕条：预先与浅灰背景混合，视觉上就是半透明
    bar_fill = _blend(BAR_COLOR, BG_COLOR, SUB_ALPHA)
    draw.rounded_rectangle(
        (SUB_X, SUB_Y, SUB_X + SUB_W, SUB_Y + SUB_H),
        radius=18,
        fill=bar_fill,
    )

    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, format="PNG")


def _render_subtitle(
    text: str,
    path: Path,
    prefix: str = "",
    prefix_color: tuple[int, int, int, int] | None = None,
) -> None:
    """把一句字幕画成透明 PNG，供 FFmpeg 叠加。

    prefix 用于双人模式的“名字：”，画成角色对应的颜色。
    """
    image = Image.new("RGBA", (SUB_W, SUB_H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    full_text = prefix + text
    font = _fit_font(full_text, max_size=34, max_width=SUB_W - 80)
    stroke = {"stroke_width": 1, "stroke_fill": (0, 0, 0, 140)}
    if not prefix:
        draw.text(
            (SUB_W // 2, SUB_H // 2),
            text,
            font=font,
            fill=(255, 255, 255, 255),
            anchor="mm",
            **stroke,
        )
    else:
        total_width = font.getlength(full_text)
        left = (SUB_W - total_width) / 2
        center_y = SUB_H // 2
        draw.text(
            (left, center_y),
            prefix,
            font=font,
            fill=prefix_color or (255, 255, 255, 255),
            anchor="lm",
            **stroke,
        )
        draw.text(
            (left + font.getlength(prefix), center_y),
            text,
            font=font,
            fill=(255, 255, 255, 255),
            anchor="lm",
            **stroke,
        )
    image.save(path, format="PNG")


@lru_cache(maxsize=None)
def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    """加载中文字体，Windows 优先微软雅黑，macOS 用苹方。"""
    candidates = []
    if bold:
        candidates.append(WINDOWS_FONT_BOLD)
    candidates.append(WINDOWS_FONT)
    candidates.extend(MAC_FONTS)

    for candidate in candidates:
        if candidate.is_file():
            return ImageFont.truetype(str(candidate), size=size)
    raise ComposeError("找不到中文字体，请安装微软雅黑或苹方")


def _fit_font(
    text: str,
    *,
    max_size: int,
    max_width: int,
    bold: bool = False,
    min_size: int = 20,
) -> ImageFont.FreeTypeFont:
    """从大到小选一个能放下的字号。"""
    for size in range(max_size, min_size - 1, -1):
        font = _load_font(size, bold=bold)
        if font.getlength(text) <= max_width:
            return font
    return _load_font(min_size, bold=bold)


def _blend(
    foreground: tuple[int, int, int],
    background: tuple[int, int, int],
    alpha: float,
) -> tuple[int, int, int]:
    """把带透明度的前景色混合到不透明背景色上。"""
    return tuple(
        round(f * alpha + b * (1 - alpha))
        for f, b in zip(foreground, background)
    )


def _build_command(
    background: Path,
    avatar: Path,
    speech: Path,
    subtitles: list[Path],
    timeline: list[tuple[str, float, float]],
    duration: float,
    output: Path,
) -> list[str]:
    """组装 FFmpeg 命令：背景 + 数字人 + 每句字幕 + 语音。"""
    seconds = f"{duration:.3f}"
    filters = [
        (
            f"[0:v]scale={WIDTH}:{HEIGHT},fps={FPS},setsar=1,"
            f"trim=duration={seconds},setpts=PTS-STARTPTS[bg]"
        ),
        (
            f"[1:v]scale={AVATAR_W}:{AVATAR_H}:force_original_aspect_ratio=decrease,"
            f"pad={AVATAR_W}:{AVATAR_H}:(ow-iw)/2:(oh-ih)/2:color=white,"
            f"setsar=1,fps={FPS},trim=duration={seconds},"
            "setpts=PTS-STARTPTS[avatar]"
        ),
        f"[bg][avatar]overlay=x={AVATAR_X}:y={AVATAR_Y}:format=auto[base0]",
    ]

    last = "base0"
    for i, (_, start, end) in enumerate(timeline):
        label = f"base{i + 1}"
        filters.append(
            f"[{last}][{3 + i}:v]overlay=x={SUB_X}:y={SUB_Y}:format=auto:"
            f"enable='between(t,{start:.3f},{end:.3f})'[{label}]"
        )
        last = label

    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-y",
        "-loglevel",
        "error",
        "-loop",
        "1",
        "-framerate",
        str(FPS),
        "-i",
        str(background),
        "-stream_loop",
        "-1",
        "-i",
        str(avatar),
        "-i",
        str(speech),
    ]
    for subtitle in subtitles:
        command += [
            "-loop",
            "1",
            "-framerate",
            str(FPS),
            "-i",
            str(subtitle),
        ]

    command += [
        "-filter_complex",
        ";".join(filters),
        "-map",
        f"[{last}]",
        "-map",
        "2:a",
        "-t",
        seconds,
        "-r",
        str(FPS),
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-ar",
        "44100",
        "-movflags",
        "+faststart",
        str(output),
    ]
    return command


def _build_duo_command(
    background: Path,
    avatar_a: Path,
    avatar_b: Path,
    speech: Path,
    subtitles: list[Path],
    timeline: list[tuple[str, str, float, float]],
    border_a: Path,
    border_b: Path,
    duration: float,
    output: Path,
) -> list[str]:
    """组装双人 FFmpeg 命令：两张人物卡 + 说话高亮 + 字幕 + 语音。"""
    seconds = f"{duration:.3f}"
    avatar_filter = (
        f"scale={DUO_CARD_W}:{DUO_CARD_H}:"
        "force_original_aspect_ratio=decrease,"
        f"pad={DUO_CARD_W}:{DUO_CARD_H}:(ow-iw)/2:(oh-ih)/2:color=white,"
        f"setsar=1,fps={FPS},trim=duration={seconds},"
        "setpts=PTS-STARTPTS"
    )
    filters = [
        (
            f"[0:v]scale={WIDTH}:{HEIGHT},fps={FPS},setsar=1,"
            f"trim=duration={seconds},setpts=PTS-STARTPTS[bg]"
        ),
        f"[1:v]{avatar_filter}[avatarA]",
        f"[2:v]{avatar_filter}[avatarB]",
        f"[bg][avatarA]overlay=x={DUO_A_X}:y={DUO_CARD_Y}:format=auto[base1]",
        f"[base1][avatarB]overlay=x={DUO_B_X}:y={DUO_CARD_Y}:format=auto[base2]",
    ]

    border_a_index = 4 + len(subtitles)
    border_b_index = border_a_index + 1
    expr_a = _enable_expression(timeline, "A")
    expr_b = _enable_expression(timeline, "B")
    filters.append(
        f"[base2][{border_a_index}:v]overlay=x={DUO_A_X}:y={DUO_CARD_Y}:"
        f"format=auto:enable='{expr_a}'[base3]"
    )
    filters.append(
        f"[base3][{border_b_index}:v]overlay=x={DUO_B_X}:y={DUO_CARD_Y}:"
        f"format=auto:enable='{expr_b}'[base4]"
    )

    last = "base4"
    for i, (_, _, start, end) in enumerate(timeline):
        label = f"duo_base{i + 1}"
        filters.append(
            f"[{last}][{4 + i}:v]overlay=x={SUB_X}:y={SUB_Y}:format=auto:"
            f"enable='between(t,{start:.3f},{end:.3f})'[{label}]"
        )
        last = label

    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-y",
        "-loglevel",
        "error",
        "-loop",
        "1",
        "-framerate",
        str(FPS),
        "-i",
        str(background),
        "-stream_loop",
        "-1",
        "-i",
        str(avatar_a),
        "-stream_loop",
        "-1",
        "-i",
        str(avatar_b),
        "-i",
        str(speech),
    ]
    for subtitle in subtitles:
        command += [
            "-loop",
            "1",
            "-framerate",
            str(FPS),
            "-i",
            str(subtitle),
        ]
    for border in (border_a, border_b):
        command += [
            "-loop",
            "1",
            "-framerate",
            str(FPS),
            "-i",
            str(border),
        ]

    command += [
        "-filter_complex",
        ";".join(filters),
        "-map",
        f"[{last}]",
        "-map",
        "3:a",
        "-t",
        seconds,
        "-r",
        str(FPS),
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-ar",
        "44100",
        "-movflags",
        "+faststart",
        str(output),
    ]
    return command


def _run_ffmpeg(command: list[str], output: Path) -> None:
    """运行 FFmpeg，失败时给出中文错误和少量原始信息。"""
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=300
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ComposeError("FFmpeg 合成视频失败") from exc

    if result.returncode != 0:
        detail = (result.stderr or "").strip().replace("\n", " ")[-300:]
        suffix = f"：{detail}" if detail else ""
        raise ComposeError(f"FFmpeg 合成视频失败{suffix}")

    if not output.is_file() or output.stat().st_size == 0:
        raise ComposeError("FFmpeg 没有生成成片")
