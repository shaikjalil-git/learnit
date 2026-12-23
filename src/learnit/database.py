"""SQLite database layer and sample course seeding for LearnIt."""

import json
import os
import sqlite3
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

def _default_db_path() -> Path:
    if os.getenv("DB_PATH"):
        return Path(os.environ["DB_PATH"])
    if os.getenv("VERCEL"):
        return Path("/tmp/learnit.db")
    return Path(__file__).resolve().parent.parent.parent / "learnit.db"


DB_PATH = _default_db_path()


def get_conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS courses (
                id TEXT PRIMARY KEY,
                owner_id TEXT,
                title TEXT NOT NULL,
                channel TEXT NOT NULL,
                youtube_id TEXT NOT NULL,
                thumbnail_url TEXT NOT NULL,
                duration_label TEXT NOT NULL,
                description TEXT NOT NULL,
                data_json TEXT NOT NULL,
                progress_json TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        # Safely migrate existing courses table if owner_id is missing
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(courses)").fetchall()}
        if "owner_id" not in cols:
            conn.execute("ALTER TABLE courses ADD COLUMN owner_id TEXT")
        conn.commit()
    seed_sample_courses()


def create_user(name: str, email: str, password_hash: str) -> Optional[Dict[str, Any]]:
    user_id = f"u-{uuid.uuid4().hex[:10]}"
    normalized = email.strip().lower()
    try:
        with get_conn() as conn:
            conn.execute(
                "INSERT INTO users (id, name, email, password_hash) VALUES (?, ?, ?, ?)",
                (user_id, name.strip(), normalized, password_hash),
            )
            conn.commit()
        return {"id": user_id, "name": name.strip(), "email": normalized}
    except sqlite3.IntegrityError:
        return None


def get_user_by_email(email: str) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, name, email, password_hash FROM users WHERE email = ?",
            (email.strip().lower(),),
        ).fetchone()
    return dict(row) if row else None


def list_courses(user_id: Optional[str] = None) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        if user_id:
            rows = conn.execute(
                """
                SELECT id, owner_id, title, channel, youtube_id, thumbnail_url, duration_label, description, data_json, progress_json, created_at
                FROM courses
                WHERE owner_id IS NULL OR owner_id = ?
                ORDER BY created_at DESC
                """,
                (user_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, owner_id, title, channel, youtube_id, thumbnail_url, duration_label, description, data_json, progress_json, created_at
                FROM courses
                WHERE owner_id IS NULL
                ORDER BY created_at DESC
                """
            ).fetchall()
    result = []
    for r in rows:
        progress = json.loads(r["progress_json"])
        data = json.loads(r["data_json"])
        modules = data.get("modules", [])
        all_lessons = [l for m in modules for l in m.get("lessons", [])]
        done_ids = set(progress.get("completed_lessons", [])) | set(progress.get("skipped_lessons", []))
        done_count = sum(1 for l in all_lessons if l.get("id") in done_ids)
        total_lessons = len(all_lessons)
        mastery_pct = round((done_count / total_lessons) * 100) if total_lessons else 0
        result.append(
            {
                "id": r["id"],
                "owner_id": r["owner_id"],
                "title": r["title"],
                "channel": r["channel"],
                "youtube_id": r["youtube_id"],
                "thumbnail_url": r["thumbnail_url"],
                "duration_label": r["duration_label"],
                "description": r["description"],
                "total_modules": len(modules),
                "total_lessons": total_lessons,
                "done_count": done_count,
                "mastery_pct": mastery_pct,
                "progress": progress,
                "created_at": r["created_at"],
            }
        )
    return result


def get_course(course_id: str) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM courses WHERE id = ?", (course_id,)).fetchone()
    if not row:
        return None
    data = json.loads(row["data_json"])
    progress = json.loads(row["progress_json"])
    return {
        "id": row["id"],
        "owner_id": row["owner_id"],
        "title": row["title"],
        "channel": row["channel"],
        "youtube_id": row["youtube_id"],
        "thumbnail_url": row["thumbnail_url"],
        "duration_label": row["duration_label"],
        "description": row["description"],
        "modules": data["modules"],
        "placement_test": data["placement_test"],
        "progress": progress,
        "created_at": row["created_at"],
    }


def save_course(course: Dict[str, Any], owner_id: Optional[str] = None) -> None:
    data_json = json.dumps(
        {
            "modules": course["modules"],
            "placement_test": course["placement_test"],
        }
    )
    progress_json = json.dumps(course["progress"])
    with get_conn() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO courses
            (id, owner_id, title, channel, youtube_id, thumbnail_url, duration_label, description, data_json, progress_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                course["id"],
                owner_id,
                course["title"],
                course["channel"],
                course["youtube_id"],
                course["thumbnail_url"],
                course["duration_label"],
                course["description"],
                data_json,
                progress_json,
            ),
        )
        conn.commit()


def update_progress(course_id: str, progress: Dict[str, Any]) -> bool:
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE courses SET progress_json = ? WHERE id = ?",
            (json.dumps(progress), course_id),
        )
        conn.commit()
        return cur.rowcount > 0


def update_structure(course_id: str, modules: List[Dict[str, Any]]) -> bool:
    course = get_course(course_id)
    if not course:
        return False
    data_json = json.dumps(
        {
            "modules": modules,
            "placement_test": course["placement_test"],
        }
    )
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE courses SET data_json = ? WHERE id = ?",
            (data_json, course_id),
        )
        conn.commit()
        return cur.rowcount > 0


def delete_course(course_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM courses WHERE id = ?", (course_id,))
        conn.commit()
        return cur.rowcount > 0


def seed_sample_courses() -> None:
    with get_conn() as conn:
        count = conn.execute("SELECT COUNT(*) FROM courses").fetchone()[0]
    if count > 0:
        return

    sample_python = {
        "id": "python-full-course-free",
        "title": "Python for Beginners – Full Course",
        "channel": "freeCodeCamp.org",
        "youtube_id": "rfscVS0vtbw",
        "thumbnail_url": "https://i.ytimg.com/vi/rfscVS0vtbw/hqdefault.jpg",
        "duration_label": "4h 26m",
        "description": "Master Python fundamentals from scratch: variables, data structures, functions, loops, OOP, and building real projects.",
        "placement_test": [
            {
                "id": "pt-1",
                "question": "Which data type in Python is immutable and ordered?",
                "options": ["List", "Dictionary", "Tuple", "Set"],
                "correct_index": 2,
                "unlocks_lesson_ids": ["l-1", "l-2"],
                "explanation": "Tuples are ordered and immutable, whereas lists and dictionaries can be modified after creation.",
            },
            {
                "id": "pt-2",
                "question": "What does `len({'a': 1, 'b': 2})` return?",
                "options": ["1", "2", "4", "TypeError"],
                "correct_index": 1,
                "unlocks_lesson_ids": ["l-3"],
                "explanation": "`len()` on a dictionary returns the number of key-value pairs, which is 2.",
            },
            {
                "id": "pt-3",
                "question": "Which keyword is used to define a function in Python?",
                "options": ["func", "function", "def", "lambda"],
                "correct_index": 2,
                "unlocks_lesson_ids": ["l-4"],
                "explanation": "Python uses `def` to define named functions.",
            },
        ],
        "modules": [
            {
                "id": "m-1",
                "title": "Module 1: Python Foundations",
                "lessons": [
                    {
                        "id": "l-1",
                        "title": "Variables, Strings & Numbers",
                        "start_sec": 340,
                        "end_sec": 1820,
                        "duration": "24m",
                        "summary": "Learn how Python stores data in variables, manipulates text with string methods, and performs arithmetic.",
                        "notes": [
                            {"timestamp": 340, "label": "05:40", "text": "Variables act as labeled containers for storing values without explicit type declarations."},
                            {"timestamp": 910, "label": "15:10", "text": "Strings support indexing, `.upper()`, `.lower()`, and `.replace()`."},
                            {"timestamp": 1450, "label": "24:10", "text": "Use `int()`, `float()`, and `str()` to convert between numeric and text types."},
                        ],
                        "quiz": [
                            {
                                "question": "What is the output of `'LearnIt'.lower()`?",
                                "options": ["LEARNIT", "learnit", "Learnit", "Error"],
                                "correct_index": 1,
                                "timestamp": 910,
                                "explanation": "`.lower()` converts every character in the string to lowercase.",
                            },
                            {
                                "question": "Which function converts a string `'42'` into an integer?",
                                "options": ["str(42)", "int('42')", "float('42')", "num('42')"],
                                "correct_index": 1,
                                "timestamp": 1450,
                                "explanation": "`int('42')` parses the string into the integer `42`.",
                            },
                        ],
                    },
                    {
                        "id": "l-2",
                        "title": "Lists & Tuples",
                        "start_sec": 2540,
                        "end_sec": 3890,
                        "duration": "22m",
                        "summary": "Organize collections of items using mutable lists and immutable tuples.",
                        "notes": [
                            {"timestamp": 2540, "label": "42:20", "text": "Lists use square brackets `[]` and support `.append()`, `.insert()`, and `.pop()`."},
                            {"timestamp": 3300, "label": "55:00", "text": "Tuples use parentheses `()` and cannot be modified after creation."},
                        ],
                        "quiz": [
                            {
                                "question": "Which method adds an item to the end of a Python list?",
                                "options": [".push()", ".add()", ".append()", ".insertEnd()"],
                                "correct_index": 2,
                                "timestamp": 2540,
                                "explanation": "`.append(item)` adds a single element to the end of a list.",
                            }
                        ],
                    },
                ],
            },
            {
                "id": "m-2",
                "title": "Module 2: Control Flow & Functions",
                "lessons": [
                    {
                        "id": "l-3",
                        "title": "Dictionaries & Conditionals",
                        "start_sec": 4200,
                        "end_sec": 5600,
                        "duration": "23m",
                        "summary": "Store key-value pairs in dictionaries and branch logic with if/elif/else statements.",
                        "notes": [
                            {"timestamp": 4200, "label": "1:10:00", "text": "Dictionaries map unique keys to values using `{key: value}` syntax."},
                            {"timestamp": 4950, "label": "1:22:30", "text": "Use `if`, `elif`, and `else` with indentation to control execution flow."},
                        ],
                        "quiz": [
                            {
                                "question": "How do you safely access a key in a dictionary without raising a KeyError?",
                                "options": ["dict.get(key)", "dict[key]", "dict.find(key)", "dict.fetch(key)"],
                                "correct_index": 0,
                                "timestamp": 4200,
                                "explanation": "`dict.get(key)` returns `None` (or a default value) if the key is missing.",
                            }
                        ],
                    },
                    {
                        "id": "l-4",
                        "title": "Functions, Loops & Classes",
                        "start_sec": 5600,
                        "end_sec": 7400,
                        "duration": "30m",
                        "summary": "Write reusable functions, iterate with for/while loops, and model objects with classes.",
                        "notes": [
                            {"timestamp": 5600, "label": "1:33:20", "text": "Functions encapsulate reusable logic with parameters and `return` values."},
                            {"timestamp": 6500, "label": "1:48:20", "text": "Classes bundle data (attributes) and behavior (methods) into blueprints."},
                        ],
                        "quiz": [
                            {
                                "question": "What keyword exits a function and sends a value back to the caller?",
                                "options": ["break", "yield", "return", "output"],
                                "correct_index": 2,
                                "timestamp": 5600,
                                "explanation": "`return` exits the function and passes the specified value back.",
                            }
                        ],
                    },
                ],
            },
        ],
        "progress": {
            "completed_lessons": [],
            "skipped_lessons": [],
            "quiz_scores": {},
            "placement_completed": False,
            "daily_minutes": 30,
        },
    }
    save_course(sample_python)
