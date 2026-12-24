"""Automated test suite for LearnIt backend API and whole-video topic naming."""

import os
from pathlib import Path
import tempfile

# Point DB_PATH at a temp file before importing app/database
_TMP_DIR = tempfile.TemporaryDirectory()
os.environ["DB_PATH"] = str(Path(_TMP_DIR.name) / "test_learnit.db")

from fastapi.testclient import TestClient  # noqa: E402
from learnit.main import app  # noqa: E402
from learnit.course_engine import (
    build_course_from_playlist,
    build_course_from_transcript,
    extract_playlist_id,
    extract_youtube_id,
)  # noqa: E402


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


def test_user_auth_and_course_isolation():
    with TestClient(app) as alice, TestClient(app) as bob:
        # Register Alice
        r1 = alice.post(
            "/api/auth/register",
            json={"name": "Alice", "email": "alice@example.com", "password": "secret123"},
        )
        assert r1.status_code == 200
        assert r1.json()["user"]["name"] == "Alice"

        # Duplicate email blocked
        r_dup = alice.post(
            "/api/auth/register",
            json={"name": "Alice2", "email": "alice@example.com", "password": "secret123"},
        )
        assert r_dup.status_code == 409

        # Session check
        assert alice.get("/api/auth/me").json()["user"]["email"] == "alice@example.com"

        # Logout and re-login
        alice.post("/api/auth/logout")
        assert alice.get("/api/auth/me").json()["user"] is None
        r_login = alice.post(
            "/api/auth/login",
            json={"email": "alice@example.com", "password": "secret123"},
        )
        assert r_login.status_code == 200

        # Bob creates an account and should not be able to delete Alice's private course
        bob.post(
            "/api/auth/register",
            json={"name": "Bob", "email": "bob@example.com", "password": "secret123"},
        )
        # Save a private course owned by Alice directly via database
        from learnit import database
        alice_id = r1.json()["user"]["id"]
        sample = build_course_from_transcript(
            "abc12345678",
            {"title": "Alice Private", "channel": "Ch", "thumbnail_url": "http://x/y.jpg", "chapters": []},
            [],
        )
        database.save_course(sample, owner_id=alice_id)

        assert bob.get(f"/api/courses/{sample['id']}").status_code == 403
        assert alice.get(f"/api/courses/{sample['id']}").status_code == 200


def test_auto_mode_smart_partitioning():
    # Simulate a 40-minute video with no manual counts supplied
    transcript = [
        {"text": f"Segment {i} covers Python concepts and practical coding patterns", "start": i * 120, "duration": 120}
        for i in range(20)
    ]
    course = build_course_from_transcript(
        "auto1234567",
        {"title": "Python 40m Guide", "channel": "Dev", "thumbnail_url": "http://x/y.jpg", "chapters": []},
        transcript,
    )
    lesson_count = sum(1 for m in course["modules"] for l in m["lessons"] if l["type"] == "lesson")
    break_count = sum(1 for m in course["modules"] for l in m["lessons"] if l["type"] == "break")
    assert 3 <= lesson_count <= 10
    assert len(course["modules"]) >= 2
    assert break_count >= 1


def test_playlist_extraction_and_timed_grouping():
    assert (
        extract_playlist_id("https://www.youtube.com/playlist?list=PLillGF-RfqbZ2ybcoD2OaabW2P7Ws8CWu")
        == "PLillGF-RfqbZ2ybcoD2OaabW2P7Ws8CWu"
    )
    assert (
        extract_playlist_id("https://www.youtube.com/watch?v=PkZNo7MFNFg&list=PLillGF-RfqbZ2ybcoD2OaabW2P7Ws8CWu")
        == "PLillGF-RfqbZ2ybcoD2OaabW2P7Ws8CWu"
    )
    assert extract_playlist_id("https://example.com/not-a-playlist") is None

    playlist_meta = {
        "playlist_id": "PLtest12345678",
        "title": "JS Crash Series",
        "channel": "Traversy",
        "videos": [
            {"video_id": f"vid0000000{i}", "title": f"Episode {i+1}: JS Topic {i+1}", "duration_sec": 900, "thumbnail_url": "http://x/y.jpg"}
            for i in range(5)
        ],
    }
    course = build_course_from_playlist(
        "PLtest12345678", playlist_meta, target_module_minutes=30, break_minutes=5
    )
    assert len(course["modules"]) >= 2
    lessons = [l for m in course["modules"] for l in m["lessons"] if l["type"] == "lesson"]
    breaks = [l for m in course["modules"] for l in m["lessons"] if l["type"] == "break"]
    assert len(lessons) == 5
    assert lessons[2]["youtube_id"] == "vid00000002"
    assert len(breaks) >= 1


def test_standalone_pages_render():
    with TestClient(app) as client:
        for route, marker in [
            ("/", "Turn YouTube into"),
            ("/courses", "My Courses"),
            ("/features", "Everything you need to finish"),
            ("/how-it-works", "How It Works"),
            ("/player", "Focus Lock: ON"),
        ]:
            res = client.get(route)
            assert res.status_code == 200, f"Route {route} failed"
            assert marker in res.text, f"Missing marker on {route}"


def test_four_hour_video_splits_full_duration():
    from learnit.course_engine import _parse_chapters_from_description

    desc = "\n".join([
        "0:00 Introduction",
        "0:30:00 Variables and Data Types",
        "1:15:00 Control Flow",
        "2:00:00 Functions and Modules",
        "3:00:00 OOP Deep Dive",
    ])
    chapters = _parse_chapters_from_description(desc)
    assert len(chapters) == 5

    # Even with NO transcript (e.g. cloud IP blocked captions), full 4h (14400s) MUST be covered
    course_with_ch = build_course_from_transcript(
        "fourhr12345",
        {
            "title": "4 Hour Full Course",
            "channel": "Teacher",
            "thumbnail_url": "http://x/y.jpg",
            "duration_sec": 14400,
            "chapters": chapters,
        },
        [],
    )
    lessons_ch = [l for m in course_with_ch["modules"] for l in m["lessons"] if l["type"] == "lesson"]
    covered_sec_ch = sum(l["end_sec"] - l["start_sec"] for l in lessons_ch)
    assert course_with_ch["duration_label"] == "4:00:00"
    assert covered_sec_ch == 14400
    assert len(lessons_ch) == 5

    # Even with NO transcript AND NO chapters, full 4h MUST still be split completely
    course_bare = build_course_from_transcript(
        "fourhr99999",
        {
            "title": "4 Hour Bare Video",
            "channel": "Teacher",
            "thumbnail_url": "http://x/y.jpg",
            "duration_sec": 14400,
            "chapters": [],
        },
        [],
    )
    lessons_bare = [l for m in course_bare["modules"] for l in m["lessons"] if l["type"] == "lesson"]
    covered_sec_bare = sum(l["end_sec"] - l["start_sec"] for l in lessons_bare)
    assert covered_sec_bare == 14400
    assert len(lessons_bare) >= 10
    assert len(course_bare["modules"]) >= 4


def test_clean_chapter_titles_and_even_modules():
    from learnit.course_engine import _clean_chapter_title

    assert _clean_chapter_title("1..React tutorial for beginners ⚛️") == "React tutorial for beginners"
    assert _clean_chapter_title("4..props📧 *(defaultProps") == "Props"
    assert _clean_chapter_title("18..useContext() hook 🧗‍♂️") == "useContext() hook"
    assert "\u200d" not in _clean_chapter_title("18..useContext() hook 🧗‍♂️")

    # 10 chapters across a 100-min video -> 10 lessons distributed evenly (NOT [2,2,2,4])
    chapters = [{"title": f"Topic {i+1}", "start_sec": i * 600} for i in range(10)]
    course = build_course_from_transcript(
        "even1234567",
        {
            "title": "Balanced Course",
            "channel": "Teacher",
            "thumbnail_url": "http://x/y.jpg",
            "duration_sec": 6000,
            "chapters": chapters,
        },
        [],
    )
    counts = [sum(1 for l in m["lessons"] if l["type"] == "lesson") for m in course["modules"]]
    assert max(counts) - min(counts) <= 1
    assert course["duration_label"] == "1:40:00"


def test_restore_course_prevents_not_found():
    with TestClient(app) as client:
        course = build_course_from_transcript(
            "restore1234",
            {
                "title": "Cached Course",
                "channel": "Ch",
                "thumbnail_url": "http://x/y.jpg",
                "duration_sec": 3600,
                "chapters": [],
            },
            [],
        )
        # Not yet in DB
        assert client.get(f"/api/courses/{course['id']}").status_code == 404
        # Restore succeeds
        r = client.post("/api/courses/restore", json={"course": course})
        assert r.status_code == 200
        # Now GET works cleanly
        g = client.get(f"/api/courses/{course['id']}")
        assert g.status_code == 200
        assert g.json()["title"] == "Cached Course"
