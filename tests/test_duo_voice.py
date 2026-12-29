"""双人语音测试：不联网，也不调用真实 TTS。"""

import wave
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import app as app_module
from talkingme import store, voice


@pytest.fixture
def 临时数据目录(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def client(临时数据目录):
    with TestClient(app_module.app) as test_client:
        yield test_client


def 写静音(path: Path, 秒数: float) -> Path:
    frames = int(voice.SAMPLE_RATE * 秒数)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(voice.SAMPLE_RATE)
        wf.writeframes(b"\x00\x00" * frames)
    return path


def 写语音(path: Path, 秒数: float = 2.0) -> Path:
    """生成一段 16kHz 单声道测试语音（非静音）。"""
    import numpy as np

    rate = voice.SAMPLE_RATE
    t = np.arange(int(rate * 秒数), dtype=np.float32) / rate
    samples = (0.3 * np.sin(2 * np.pi * 220 * t) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(samples.tobytes())
    return path


def test_speak_dialogue_builds_speaker_cues(临时数据目录, monkeypatch):
    """验收：A/B 台词分别合成，cues 带说话人，最后时间等于 wav 时长。"""

    def 假合成(lines, voices, voice_data, workdir, engine="auto"):
        paths = []
        for i, _ in enumerate(lines):
            paths.append(写静音(workdir / f"fake_{i}.wav", 0.5))
        return paths, "测试引擎", []

    monkeypatch.setattr(voice, "_synthesize_dialogue_segments", 假合成)

    script = {
        "lines": [
            {"speaker": "A", "text": "第一句。"},
            {"speaker": "B", "text": "第二句。"},
            {"speaker": "A", "text": "第三句。"},
        ]
    }
    结果 = voice.speak_dialogue(
        script,
        {
            "A": "zh-CN-XiaoxiaoNeural",
            "B": "zh-CN-YunxiNeural",
        },
    )

    cues = 结果["cues"]
    assert [cue["speaker"] for cue in cues] == ["A", "B", "A"]
    assert [cue["text"] for cue in cues] == ["第一句。", "第二句。", "第三句。"]
    assert 结果["path"] == "duo_speech.wav"
    assert 结果["engine"] == "测试引擎"
    assert cues[0]["start"] == 0.0
    assert cues[1]["start"] == 0.8
    assert cues[1]["end"] == 1.3
    assert (临时数据目录 / "duo_speech.wav").is_file()

    with wave.open(str(临时数据目录 / "duo_speech.wav"), "rb") as wf:
        duration = wf.getnframes() / wf.getframerate()
    assert cues[-1]["end"] == 2.1
    assert round(duration, 3) == 2.1


def test_dialogue_lines_get_their_own_voice(临时数据目录, monkeypatch):
    """每句应按说话人使用不同音色。"""
    调用记录 = {}
    monkeypatch.setattr(
        voice,
        "_convert_to_wav_16k",
        lambda source, target: Path(target).write_bytes(
            Path(source).read_bytes()
        ),
    )

    def 假边缘合成(texts, params_list, workdir):
        调用记录["voices"] = [params["voice"] for params in params_list]
        return [
            写静音(workdir / f"edge_{i}.mp3", 0.2)
            for i, _ in enumerate(texts)
        ]

    monkeypatch.setattr(voice, "_synthesize_edge_lines", 假边缘合成)

    lines = [
        {"speaker": "A", "text": "A 说。"},
        {"speaker": "B", "text": "B 说。"},
    ]
    结果 = voice.speak_dialogue(
        {"lines": lines},
        {
            "A": "zh-CN-XiaoxiaoNeural",
            "B": "zh-CN-YunjianNeural",
        },
        engine="edge",
    )

    assert 调用记录["voices"] == [
        "zh-CN-XiaoxiaoNeural",
        "zh-CN-YunjianNeural",
    ]
    assert 结果["voices"]["A"] == "zh-CN-XiaoxiaoNeural"
    assert 结果["voices"]["B"] == "zh-CN-YunjianNeural"


def test_shift_pitch_keeps_duration_close(tmp_path):
    """系统语音兜底变调后，时长应基本不变。"""
    source = 写语音(tmp_path / "source.wav", 1.0)
    target = tmp_path / "shifted.wav"
    voice._shift_pitch(source, target, 1.08)
    assert target.is_file() and target.stat().st_size > 0
    with wave.open(str(target), "rb") as wf:
        duration = wf.getnframes() / wf.getframerate()
    assert 0.85 <= duration <= 1.15


def test_qwen_synthesize_downloads_audio(临时数据目录, monkeypatch):
    """百炼返回音频地址后应下载到本地临时文件。"""
    import dashscope

    source = 写静音(临时数据目录 / "qwen_source.wav", 0.3)
    response = SimpleNamespace(
        status_code=200,
        message="",
        output=SimpleNamespace(
            audio=SimpleNamespace(url=source.as_uri())
        ),
    )
    monkeypatch.setattr(
        dashscope.MultiModalConversation,
        "call",
        lambda **kwargs: response,
    )
    monkeypatch.setenv("DASHSCOPE_API_KEY", "测试密钥")

    paths = voice._synthesize_qwen_lines(
        ["第一句。", "第二句。"],
        ["qwen:Ethan", "qwen:Serena"],
        临时数据目录,
    )
    assert len(paths) == 2
    assert all(path.is_file() and path.stat().st_size > 0 for path in paths)


def test_qwen_synthesize_reports_failure(临时数据目录, monkeypatch):
    import dashscope

    response = SimpleNamespace(
        status_code=401, message="InvalidApiKey", output=None
    )
    monkeypatch.setattr(
        dashscope.MultiModalConversation,
        "call",
        lambda **kwargs: response,
    )
    monkeypatch.setenv("DASHSCOPE_API_KEY", "测试密钥")

    with pytest.raises(voice.VoiceError, match="百炼语音合成失败"):
        voice._synthesize_qwen_lines(["你好。"], ["qwen:Ethan"], 临时数据目录)


def test_qwen_missing_key_gives_chinese_error(临时数据目录, monkeypatch):
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    with pytest.raises(voice.VoiceError, match="DASHSCOPE_API_KEY"):
        voice._qwen_api_key()


def test_speak_dialogue_uses_qwen_voices(临时数据目录, monkeypatch):
    """选中百炼音色时应走百炼合成，并给出费用提示。"""

    def 假百炼(texts, voice_ids, workdir):
        assert voice_ids == ["qwen:Ethan", "qwen:Serena"]
        return [
            写静音(workdir / f"qwen_{i}.wav", 0.4)
            for i, _ in enumerate(texts)
        ]

    monkeypatch.setattr(voice, "_synthesize_qwen_lines", 假百炼)
    monkeypatch.setattr(
        voice,
        "_convert_to_wav_16k",
        lambda source, target: Path(target).write_bytes(
            Path(source).read_bytes()
        ),
    )

    结果 = voice.speak_dialogue(
        {
            "lines": [
                {"speaker": "A", "text": "第一句。"},
                {"speaker": "B", "text": "第二句。"},
            ]
        },
        {"A": "qwen:Ethan", "B": "qwen:Serena"},
    )
    assert 结果["engine"] == "qwen3-tts-flash"
    assert 结果["voices"] == {"A": "qwen:Ethan", "B": "qwen:Serena"}
    assert any("百炼语音按字符计费" in item for item in 结果["warnings"])


def test_mixed_qwen_and_edge_voices_rejected(临时数据目录):
    with pytest.raises(ValueError, match="不能混用"):
        voice.speak_dialogue(
            {
                "lines": [
                    {"speaker": "A", "text": "你好。"},
                    {"speaker": "B", "text": "你好。"},
                ]
            },
            {"A": "qwen:Ethan", "B": "zh-CN-YunxiNeural"},
        )


def test_qwen_auto_falls_back_to_system(临时数据目录, monkeypatch):
    """auto 模式下百炼失败应退回系统语音，并保留中文提示。"""

    def 百炼失败(texts, voice_ids, workdir):
        raise voice.VoiceError("网络不通")

    def 假系统(texts, workdir):
        return [
            写静音(workdir / f"sys_{i}.wav", 0.3)
            for i, _ in enumerate(texts)
        ]

    monkeypatch.setattr(voice, "_synthesize_qwen_lines", 百炼失败)
    monkeypatch.setattr(voice, "_synthesize_pyttsx3", 假系统)
    monkeypatch.setattr(
        voice,
        "_shift_pitch",
        lambda source, target, factor: Path(target).write_bytes(
            Path(source).read_bytes()
        ),
    )
    monkeypatch.setattr(
        voice,
        "_convert_to_wav_16k",
        lambda source, target: Path(target).write_bytes(
            Path(source).read_bytes()
        ),
    )

    结果 = voice.speak_dialogue(
        {"lines": [{"speaker": "A", "text": "你好。"}]},
        {"A": "qwen:Ethan", "B": "qwen:Serena"},
    )
    assert 结果["engine"] == "pyttsx3"
    assert any("百炼语音不可用" in item for item in 结果["warnings"])


def test_qwen_cost_warning_counts_chinese_as_two():
    提示 = voice._qwen_cost_warning(["中文AB。"])
    # 中文 2 字 ×2 + 英文 2 字符 + 标点 1 = 7 字符
    assert "7 字符" in 提示
    assert "¥0.00" in 提示


def test_speak_dialogue_rejects_unknown_voice(临时数据目录):
    with pytest.raises(ValueError, match="音色"):
        voice.speak_dialogue(
            {"lines": [{"speaker": "A", "text": "你好。"}]},
            {"A": "unknown", "B": "zh-CN-YunxiNeural"},
        )


def test_run_duo_speech_endpoint_saves_cues(client, monkeypatch):
    store.update(
        duo={
            **store.default_state()["duo"],
            "script": {
                "title": "标题",
                "bullets": ["要点一", "要点二"],
                "lines": [
                    {"speaker": "A", "text": "第一句。"},
                    {"speaker": "B", "text": "第二句。"},
                ],
            },
        }
    )
    cues = [
        {"text": "第一句。", "speaker": "A", "start": 0.0, "end": 1.0},
        {"text": "第二句。", "speaker": "B", "start": 1.2, "end": 2.0},
    ]

    def 假合成(script, voices, engine="auto", voice_data=None):
        return {
            "path": "duo_speech.wav",
            "duration": 2.0,
            "cues": cues,
            "engine": "测试引擎",
            "voices": voices,
            "warnings": [],
        }

    monkeypatch.setattr(voice, "speak_dialogue", 假合成)

    响应 = client.post("/api/run/duo/speech")

    assert 响应.status_code == 200, 响应.text
    duo = store.read()["duo"]
    assert duo["cues"] == cues
    assert duo["speech_path"] == "duo_speech.wav"
    assert duo["avatar"] is None
