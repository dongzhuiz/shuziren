"""voice.py 与声音接口的测试：不联网，也不调用真实 TTS。"""

import wave
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

import app as app_module
from talkingme import store, voice


@pytest.fixture
def 临时数据目录(tmp_path, monkeypatch):
    """把数据目录指向临时目录，避免污染真实 data/。"""
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def client(临时数据目录):
    with TestClient(app_module.app) as test_client:
        yield test_client


def 写静音(path: Path, 秒数: float, 采样率: int = voice.SAMPLE_RATE) -> Path:
    """写一段 16kHz 单声道静音 wav。"""
    frames = int(采样率 * 秒数)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(采样率)
        wf.writeframes(b"\x00\x00" * frames)
    return path


def 读取时长(path: Path) -> float:
    with wave.open(str(path), "rb") as wf:
        return wf.getnframes() / wf.getframerate()


def test_count_chars_ignores_punctuation():
    assert voice.count_chars("你好，world 123。") == 10


def test_tts_params_selects_voice_rate_and_pitch():
    """低于 165Hz 选云希，否则选晓晓；rate/pitch 按差值生成。"""
    男声 = voice.tts_params({"pitch_hz": 150.0, "speed_cps": 4.62})
    assert 男声 == {
        "voice": "zh-CN-YunxiNeural",
        "rate": "+10%",
        "pitch": "-15Hz",
    }

    女声 = voice.tts_params({"pitch_hz": 170.0, "speed_cps": 3.78})
    assert 女声 == {
        "voice": "zh-CN-XiaoxiaoNeural",
        "rate": "-10%",
        "pitch": "+5Hz",
    }

    # 正好 165Hz 归到女声
    assert (
        voice.tts_params({"pitch_hz": 165.0, "speed_cps": 4.2})["voice"]
        == "zh-CN-XiaoxiaoNeural"
    )


def test_analyze_computes_pitch_and_speed(临时数据目录, monkeypatch, tmp_path):
    """用模拟的 pyin 结果验证平均音高和语速计算。"""
    音频 = tmp_path / "reference.wav"
    音频.write_bytes(b"fake-audio")

    monkeypatch.setattr(voice, "_convert_to_wav_16k", lambda source, target: None)
    monkeypatch.setattr(
        voice.librosa,
        "load",
        lambda path, sr=None, mono=True: (
            np.zeros(16000, dtype=np.float32),
            sr,
        ),
    )

    f0 = np.array([160.0] * 100, dtype=np.float32)
    voiced_flag = np.array([True] * 50 + [False] * 50)
    monkeypatch.setattr(
        voice.librosa,
        "pyin",
        lambda y, **kwargs: (
            f0,
            voiced_flag,
            np.ones(100, dtype=np.float32),
        ),
    )

    结果 = voice.analyze(音频, "一二三四五。")

    assert 结果["pitch_hz"] == 160.0
    assert 结果["chars"] == 5
    assert 结果["voiced_sec"] == 0.5
    assert 结果["speed_cps"] == 10.0


def test_speak_builds_cues_and_matches_wav_duration(临时数据目录, monkeypatch):
    """验收：假合成生成静音，检查 cues 递增且最后结束时间等于 wav 时长。"""

    def 假合成(sentences, voice_data, workdir, engine="auto"):
        paths = []
        for i, 秒数 in enumerate([0.5, 0.4]):
            paths.append(写静音(workdir / f"fake_{i}.wav", 秒数))
        return paths, "测试引擎", []

    monkeypatch.setattr(voice, "_synthesize_segments", 假合成)

    script = {"sentences": ["第一句。", "第二句。"]}
    结果 = voice.speak(script, {"pitch_hz": 170.0, "speed_cps": 4.2})

    cues = 结果["cues"]
    assert [cue["text"] for cue in cues] == ["第一句。", "第二句。"]
    assert cues[0] == {"text": "第一句。", "start": 0.0, "end": 0.5}
    assert cues[1]["start"] == 0.8
    assert cues[1]["end"] == 1.2
    assert cues[0]["start"] < cues[0]["end"] < cues[1]["start"] < cues[1]["end"]
    assert 结果["duration"] == 1.2

    speech_path = 临时数据目录 / "speech.wav"
    assert speech_path.is_file()
    assert cues[-1]["end"] == round(读取时长(speech_path), 3)
    assert 结果["engine"] == "测试引擎"


def test_edge_failure_falls_back_to_system_voice(tmp_path, monkeypatch):
    """edge-tts 失败时应改用 pyttsx3，并给出中文提醒。"""

    def 假的联网合成(*args, **kwargs):
        raise voice.VoiceError("模拟网络失败")

    def 假的系统合成(sentences, workdir):
        return [
            写静音(workdir / f"system_{i}.wav", 0.2)
            for i, _ in enumerate(sentences)
        ]

    def 假冒转换(source, target):
        Path(target).write_bytes(Path(source).read_bytes())

    monkeypatch.setattr(voice, "_synthesize_edge", 假的联网合成)
    monkeypatch.setattr(voice, "_synthesize_pyttsx3", 假的系统合成)
    monkeypatch.setattr(voice, "_convert_to_wav_16k", 假冒转换)

    paths, engine, warnings = voice._synthesize_segments(
        ["第一句。", "第二句。"],
        {"pitch_hz": 170.0, "speed_cps": 4.2},
        tmp_path,
    )

    assert engine == "pyttsx3"
    assert len(paths) == 2
    assert any("系统语音" in warning for warning in warnings)


def test_run_voice_endpoint_saves_result(client, 临时数据目录, monkeypatch):
    """POST /api/run/voice 应分析选中录音并写入 voice 字段。"""
    音频 = 临时数据目录 / "assets" / "ref.wav"
    音频.parent.mkdir(parents=True)
    音频.write_bytes(b"fake-audio")
    store.update(
        assets=[
            {
                "id": "audio1",
                "name": "录音.wav",
                "kind": "audio",
                "path": "assets/ref.wav",
                "size": 10,
            }
        ],
        ref_audio_id="audio1",
        source_text="一二三",
    )

    调用记录 = {}

    def 假分析(audio_path, text):
        调用记录["audio_path"] = audio_path
        调用记录["text"] = text
        return {"pitch_hz": 170.0, "speed_cps": 4.6}

    monkeypatch.setattr(voice, "analyze", 假分析)

    响应 = client.post("/api/run/voice")

    assert 响应.status_code == 200, 响应.text
    assert 调用记录["audio_path"] == 音频.resolve()
    assert 调用记录["text"] == "一二三"
    assert store.read()["voice"] == {"pitch_hz": 170.0, "speed_cps": 4.6}


def test_run_voice_requires_audio(client):
    """没有选中录音时应返回中文提示。"""
    响应 = client.post("/api/run/voice")
    assert 响应.status_code == 400
    assert "录音" in 响应.json()["detail"]


def test_run_speech_endpoint_saves_cues(client, monkeypatch):
    """POST /api/run/speech 应保存 cues 和 speech.wav 路径。"""
    store.update(
        script={
            "title": "标题",
            "sentences": ["第一句。"],
            "bullets": ["要点一", "要点二"],
        },
        voice={"pitch_hz": 170.0, "speed_cps": 4.2},
    )
    cues = [{"text": "第一句。", "start": 0.0, "end": 1.0}]

    monkeypatch.setattr(
        voice,
        "speak",
        lambda script, voice_data, engine="auto": {
            "path": "speech.wav",
            "duration": 1.0,
            "cues": cues,
            "engine": "测试引擎",
            "warnings": [],
        },
    )

    响应 = client.post("/api/run/speech")

    assert 响应.status_code == 200, 响应.text
    state = store.read()
    assert state["cues"] == cues
    assert state["speech_path"] == "speech.wav"


def test_run_speech_requires_voice(client):
    """没有 voice 分析结果时应提示先分析录音。"""
    store.update(
        script={
            "title": "标题",
            "sentences": ["第一句。"],
            "bullets": ["要点一", "要点二"],
        }
    )
    响应 = client.post("/api/run/speech")
    assert 响应.status_code == 400
    assert "音色" in 响应.json()["detail"]


def test_speak_system_voice_without_analysis(临时数据目录, monkeypatch):
    """选择 system 引擎时不需要音色分析，也不调用 edge-tts。"""

    def 不应该调用(*args, **kwargs):
        raise AssertionError("选择系统语音时不应调用 edge-tts")

    def 假系统合成(sentences, workdir):
        return [
            写静音(workdir / f"system_{i}.wav", 0.2)
            for i, _ in enumerate(sentences)
        ]

    def 假冒转换(source, target):
        Path(target).write_bytes(Path(source).read_bytes())

    monkeypatch.setattr(voice, "_synthesize_edge", 不应该调用)
    monkeypatch.setattr(voice, "_synthesize_pyttsx3", 假系统合成)
    monkeypatch.setattr(voice, "_convert_to_wav_16k", 假冒转换)

    结果 = voice.speak(
        {"sentences": ["第一句。", "第二句。"]},
        None,
        engine="system",
    )

    assert 结果["engine"] == "pyttsx3"
    assert 结果["warnings"] == []
    assert (临时数据目录 / "speech.wav").is_file()


def test_speak_rejects_unknown_engine(tmp_path):
    with pytest.raises(ValueError, match="引擎"):
        voice.speak(
            {"sentences": ["第一句。"]},
            {"pitch_hz": 170.0, "speed_cps": 4.2},
            engine="unknown",
        )


def test_run_speech_passes_engine_to_speak(client, monkeypatch):
    """接口应接受 engine=system 并传给 voice.speak。"""
    store.update(
        script={
            "title": "标题",
            "sentences": ["第一句。"],
            "bullets": ["要点一", "要点二"],
        },
        voice={"pitch_hz": 170.0, "speed_cps": 4.2},
    )
    调用记录 = {}

    def 假合成(script, voice_data, engine="auto"):
        调用记录["engine"] = engine
        return {
            "path": "speech.wav",
            "duration": 1.0,
            "cues": [{"text": "第一句。", "start": 0.0, "end": 1.0}],
            "engine": "pyttsx3",
            "warnings": [],
        }

    monkeypatch.setattr(voice, "speak", 假合成)

    响应 = client.post("/api/run/speech", json={"engine": "system"})

    assert 响应.status_code == 200, 响应.text
    assert 调用记录["engine"] == "system"
    assert 响应.json()["engine"] == "pyttsx3"


def test_run_speech_system_engine_without_voice(client, monkeypatch):
    """选系统语音时，没有音色分析结果也能直接生成语音。"""
    store.update(
        script={
            "title": "标题",
            "sentences": ["第一句。"],
            "bullets": ["要点一", "要点二"],
        }
    )
    调用记录 = {}

    def 假合成(script, voice_data, engine="auto"):
        调用记录["engine"] = engine
        调用记录["voice"] = voice_data
        return {
            "path": "speech.wav",
            "duration": 1.0,
            "cues": [{"text": "第一句。", "start": 0.0, "end": 1.0}],
            "engine": "pyttsx3",
            "warnings": [],
        }

    monkeypatch.setattr(voice, "speak", 假合成)

    响应 = client.post("/api/run/speech", json={"engine": "system"})

    assert 响应.status_code == 200, 响应.text
    assert 调用记录 == {"engine": "system", "voice": None}
    assert 响应.json()["engine"] == "pyttsx3"


def test_run_speech_rejects_unknown_engine(client):
    store.update(
        script={
            "title": "标题",
            "sentences": ["第一句。"],
            "bullets": ["要点一", "要点二"],
        },
        voice={"pitch_hz": 170.0, "speed_cps": 4.2},
    )
    响应 = client.post("/api/run/speech", json={"engine": "unknown"})
    assert 响应.status_code == 400
    assert "引擎" in 响应.json()["detail"]


def test_index_contains_voice_controls(client):
    """首页应有分析录音、生成语音和系统语音选项。"""
    html = client.get("/").text
    assert "/api/run/voice" in html
    assert "/api/run/speech" in html
    assert 'id="voice-analyze-btn"' in html
    assert 'id="speech-generate-btn"' in html
    assert 'id="speech-system-voice"' in html
    assert "无需分析录音" in html
