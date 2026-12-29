"""互动网课的草稿、发布、离线课件与答题校验。"""
import io
import json
import uuid
import zipfile

import pytest
from fastapi.testclient import TestClient

import app
from talkingme import courses, script, store


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    work = dict(video="a.mp4", id="first", title="一", seconds=12)
    (tmp_path / "a.mp4").write_bytes(b"lesson")
    store.update(works=[work], duo=dict(store.default_state()["duo"], works=[
        dict(work, id="second", video="b.mp4", kind="duo")]))
    (tmp_path / "b.mp4").write_bytes(b"duo")
    with TestClient(app.app) as client:
        yield client


def task():
    q = dict(kind="single", text="哪一项？", options=["甲", "乙"], correct=[0], explanation="甲")
    stops = [dict(q, at=2, hint="再想想"), dict(q, at=4, kind="multi", correct=[0, 1]),
             dict(q, at=12, kind="open", follow="为什么？")]
    return dict(id="", work="second", action="publish",
                draft=dict(title="新课</script>", stops=stops, quiz=[q]*3))


def test_ai_candidates_are_private_until_applied(client, monkeypatch):
    saved = client.post("/api/courses", json=task()).json()
    original = store.state_file().read_bytes()
    body = dict(id=saved["id"], work="second", material="[4 秒] 讲稿内容",
                focus="重在辨析", stops=3, quiz=3)
    result = task()["draft"]
    for i, q in enumerate(result["stops"]):
        q["text"] = f"互动{i}"
    result["stops"][1]["options"] = ["甲", "乙", "丙"]
    result["quiz"] = [dict(q, text=f"测验{i}") for i, q in enumerate(result["quiz"])]

    def fake(messages, key):
        assert json.loads(messages[1]["content"]) == {
            "讲稿": body["material"], "命题要求": body["focus"], "视频时长秒": 12,
            "随堂题数": 3, "课末单选题数": 3}
        assert key == "测试"
        return json.dumps(result)

    monkeypatch.setenv("DEEPSEEK_API_KEY", "测试")
    monkeypatch.setattr(script, "_call_deepseek", fake)
    res = client.post("/api/courses/questions", json=body)
    assert res.status_code == 200, res.text
    assert res.json()["stops"][2]["options"] == []
    assert store.state_file().read_bytes() == original
    saved["draft"].update(res.json())
    saved["action"] = "preview"
    assert client.post("/api/courses", json=saved).status_code == 200
    assert client.get("/api/courses/" + saved["id"]).json()["published"] == saved["published"]


def test_ai_partial_and_invalid_questions(client, monkeypatch):
    body = dict(work="first", material="一段讲稿", stops=0, quiz=1)
    url = "/api/courses/questions"
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    assert "密钥" in client.post(url, json=body).json()["detail"]
    monkeypatch.setenv("DEEPSEEK_API_KEY", "测试")
    question = task()["draft"]["quiz"][0]
    raw = dict(stops=[], quiz=[question])
    monkeypatch.setattr(script, "_call_deepseek", lambda *_: json.dumps(raw))
    assert client.post(url, json=body).status_code == 200
    for fields in [dict(material=" "), dict(quiz=0), dict(quiz=6), dict(stops=-1)]:
        assert client.post(url, json=body | fields).status_code == 400
    assert client.post(url, json=dict(body, work="unknown")).status_code == 404
    for invalid in [dict(correct=[9]), dict(kind="open"), dict(explanation="")]:
        raw["quiz"] = [question | invalid]
        assert client.post(url, json=body).status_code == 502
    raw.update(stops=[dict(question, at=13)], quiz=[])
    assert client.post(url, json=dict(body, stops=1, quiz=0)).status_code == 502
    monkeypatch.setattr(script, "_call_deepseek", lambda *_: "错误")
    assert client.post(url, json=body).status_code == 502
    assert not client.get("/api/courses").json()["courses"]


def test_legacy_course_transcript(client, tmp_path):
    work = dict(id="m4boardduolight0001", seconds=7)
    assert courses.with_transcript(work) == work
    folder = tmp_path / "classroom_sample_100"
    folder.mkdir()
    rows = [dict(text=str(i), speech_start=i, speech_end=i+1) for i in range(20)]
    (folder / "timeline.json").write_text(json.dumps(dict(timeline=rows)), encoding="utf8")
    cues = courses.with_transcript(work)["cues"]
    assert len(cues) == 7
    assert cues[0] == dict(text="11", start=0, end=1)
    assert cues[-1]["end"] == 7
    assert courses.with_transcript(dict(work, cues=rows))["cues"] == rows


def test_catalog_and_export(client):
    assert client.get("/courses").status_code == 200
    assert {w["id"] for w in client.get("/api/courses").json()["works"]} == {"first", "second"}
    body = task()
    body["action"] = "save"
    c = client.post("/api/courses", json=body).json()
    base = "/courses/" + c["id"]
    assert client.get(base+"/play").status_code == 404
    assert client.get(base+"/play?preview=true").status_code == 200
    assert client.get(base+"/export").status_code == 404
    c["action"] = "publish"
    published = client.post("/api/courses", json=c).json()
    assert client.post("/api/courses", json=c).status_code == 409
    published["draft"]["title"] = "修改后"
    assert client.post("/api/courses", json=published).status_code == 200
    assert "修改后" not in client.get(base+"/play").text
    assert "修改后" in client.get(base+"/play?preview=true").text
    (store.data_dir()/"b.mp4").write_bytes(b"changed")
    with zipfile.ZipFile(io.BytesIO(client.get(base+"/export").content)) as z:
        assert set(z.namelist()) == {"index.html", "lesson.mp4"}
        assert z.read("lesson.mp4") == b"duo"
        html = z.read("index.html").decode()
        assert '新课</script>' not in html and r'新课\u003c/script>' in html
    assert "courses" not in store.read()


@pytest.mark.parametrize("field", ["time", "repeated", "missing", "answer", "quiz", "path"])
def test_publish_checks(client, field):
    body = task()
    draft = body["draft"]
    if field == "time":
        draft["stops"][0]["at"] = 20
    if field == "repeated":
        draft["stops"][0]["at"] = 4
    if field == "missing":
        draft["stops"] = []
    if field == "answer":
        draft["stops"][0]["correct"] = [2]
    if field == "quiz":
        draft["quiz"].pop()
    if field == "path":
        body["work"] = "../secrets.json"
    assert client.post("/api/courses", json=body).status_code == 400
    assert not client.get("/api/courses").json()["courses"]


def test_records(client):
    c = client.post("/api/courses", json=task()).json()
    url = "/api/courses/" + c["id"] + "/records/" + str(uuid.uuid4())
    answers = [dict(first=[1], retry=[0]), dict(first=[0, 1]), dict(first="我的想法", follow="原因")]
    payload = dict(answers=answers, version=c["version"])
    assert client.put(url, json=payload).status_code == 200
    answers.extend([dict(first=[0]), dict(first=[0]), dict(first=[1])])
    assert client.put(url, json=payload).status_code == 200
    answers[0] = dict(first=[0])
    assert client.put(url, json=payload).status_code == 409
    assert client.put(url, json=dict(payload, version=0)).status_code == 409
    assert client.put(url, json=dict(payload, answers=[dict(first=[1])])).status_code == 400
    assert "lesson_records" not in store.update(source_text="新课")
    records = json.loads(store.state_file().read_text("utf8"))["lesson_records"]
    assert next(iter(records.values()))["quiz_score"] == 67
