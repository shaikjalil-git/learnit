"""Automated test suite for LearnIt backend API and whole-video topic naming."""

import os
from pathlib import Path
import tempfile

# Point DB_PATH at a temp file before importing app/database
_TMP_DIR = tempfile.TemporaryDirectory()
os.environ["DB_PATH"] = str(Path(_TMP_DIR.name) / "test_learnit.db")

from fastapi.testclient import TestClient  # noqa: E402
from learnit.main import app  # noqa: E402
from learnit.course_engine import build_course_from_transcript, extract_youtube_id  # noqa: E402


def test_health_and_home():
    with TestClient(app) as client:
        h = client.get("/health")
        assert h.status_code == 200
        assert h.json()["status"] == "ok"
        assert h.headers["x-content-type-options"] == "nosniff"

        home = client.get("/")
        assert home.status_code == 200
        assert "LearnIt" in home.text


def test_seeded_course_and_structure_update():
    with TestClient(app) as client:
        courses = client.get("/api/courses").json()
        assert len(courses) >= 1
        cid = courses[0]["id"]

        detail = client.get(f"/api/courses/{cid}").json()
        assert len(detail["modules"]) >= 1

        # Update structure with a custom break
        new_modules = detail["modules"] + [
            {
                "id": "m-custom",
                "title": "Custom Module",
                "lessons": [
                    {
                        "id": "brk-test",
                        "type": "break",
                        "title": "☕ 5m Break",
                        "start_sec": 0,
                        "end_sec": 0,
                        "duration": "5m",
                        "summary": "Recharge",
                        "notes": [],
                        "quiz": [],
                    }
                ],
            }
        ]
        put_res = client.put(f"/api/courses/{cid}/structure", json={"modules": new_modules})
        assert put_res.status_code == 200

        updated = client.get(f"/api/courses/{cid}").json()
        assert updated["modules"][-1]["title"] == "Custom Module"


def test_invalid_youtube_url_rejected():
    with TestClient(app) as client:
        res = client.post("/api/courses/generate", json={"url": "https://example.com/not-youtube"})
        assert res.status_code == 400


def test_extract_youtube_id_formats():
    assert extract_youtube_id("https://www.youtube.com/watch?v=PkZNo7MFNFg") == "PkZNo7MFNFg"
    assert extract_youtube_id("https://youtu.be/PkZNo7MFNFg") == "PkZNo7MFNFg"
    assert extract_youtube_id("https://www.youtube.com/shorts/PkZNo7MFNFg") == "PkZNo7MFNFg"
    assert extract_youtube_id("invalid") is None


def test_topic_naming_skips_filler_lines():
    transcript = [
        {"text": "Hey guys welcome back to the video today", "start": 0, "duration": 4},
        {"text": "Today we learn Python dictionaries and hashmaps", "start": 4, "duration": 5},
        {"text": "Dictionaries store key value pairs efficiently", "start": 9, "duration": 5},
        {"text": "Next we cover async await coroutines in Python", "start": 14, "duration": 5},
        {"text": "Async coroutines allow concurrent execution", "start": 19, "duration": 5},
    ]
    course = build_course_from_transcript(
        "test1234567",
        {"title": "Python Deep Dive", "channel": "Dev", "thumbnail_url": "http://x/y.jpg", "chapters": []},
        transcript,
        num_modules=2,
        num_parts=2,
        break_minutes=5,
    )
    titles = [l["title"] for m in course["modules"] for l in m["lessons"] if l["type"] == "lesson"]
    assert len(titles) == 2
    assert "Hey guys" not in titles[0]
    assert any(l["type"] == "break" for m in course["modules"] for l in m["lessons"])
