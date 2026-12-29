"""store.py 的单元测试。"""

import json

import pytest

from talkingme import store


@pytest.fixture
def 临时数据目录(tmp_path, monkeypatch):
    """把数据目录指向临时目录，避免污染真实 data/。"""
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    return tmp_path


def test_read_returns_defaults_when_missing(临时数据目录):
    state = store.read()
    assert state == {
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
        "duo": {
            "mode": "teachers",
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
        },
        "classroom": {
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
        },
    }


def test_update_merges_and_persists(临时数据目录):
    store.update(source_text="你好")
    store.update(portrait_id="abc")
    state = store.read()
    assert state["source_text"] == "你好"
    assert state["portrait_id"] == "abc"

    saved = json.loads(
        (临时数据目录 / "state.json").read_text(encoding="utf-8")
    )
    assert saved["source_text"] == "你好"
    assert saved["portrait_id"] == "abc"


def test_update_rejects_unknown_fields(临时数据目录):
    with pytest.raises(ValueError):
        store.update(unknown_field=1)


def test_switch_text_preserves_script_and_resets_generated_media(临时数据目录):
    script = {"sentences": ["第一课。"]}
    store.update(text_id="one", script=script, cues=[{"text": "第一课。"}],
                 speech_path="speech.wav", avatar={"video": "first.mp4"})
    state = store.update(text_id="two")
    assert not state["script"] and not state["speech_path"] and not state["avatar"]
    assert state["cues"] == []
    assert "scripts_by_text" not in state
    assert store.update(text_id="one")["script"] == script
    store.update(speech_path="speech.wav", avatar={"video": "first.mp4"})
    state = store.update(script=dict(script, title="新标题"))
    assert state["avatar"] and state["speech_path"]
    state = store.update(script={"sentences": ["修改台词。"]})
    assert not state["avatar"] and not state["speech_path"]
