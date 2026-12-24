"""Dual-engine production database layer for LearnIt (PostgreSQL or SQLite WAL).

- If DATABASE_URL / POSTGRES_URL / POSTGRES_PRISMA_URL is set, connects to PostgreSQL
  (supports Neon, Supabase, Vercel Postgres, Render Postgres, Railway Postgres, etc.)
  so users, sessions, courses, progress, and recent-course history persist permanently.
- Otherwise falls back to SQLite (WAL mode) at DB_PATH (default ./learnit.db, or /data/learnit.db
  in Docker/Render, or /tmp/learnit.db on Vercel serverless).
"""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

SAMPLE_COURSE_ID = "python-full-course-free"


def _get_database_url() -> Optional[str]:
    for key in ("DATABASE_URL", "POSTGRES_URL", "POSTGRES_URL_NON_POOLING"):
        val = (os.getenv(key) or "").strip()
        if val.startswith(("postgres://", "postgresql://")):
            if val.startswith("postgres://"):
                val = "postgresql://" + val[len("postgres://") :]
            return val
    return None


def _default_db_path() -> Path:
    if os.getenv("DB_PATH"):
        return Path(os.environ["DB_PATH"])
    if os.getenv("VERCEL"):
        return Path("/tmp/learnit.db")
    return Path(__file__).resolve().parent.parent.parent / "learnit.db"


DB_PATH = _default_db_path()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_postgres() -> bool:
    return _get_database_url() is not None


def db_info() -> Dict[str, Any]:
    """Expose non-secret database persistence status for /health."""
    if is_postgres():
        return {"backend": "postgresql", "persistent": True}
    is_ephemeral = bool(os.getenv("VERCEL")) and not os.getenv("DB_PATH")
    return {
        "backend": "sqlite",
        "persistent": not is_ephemeral,
        "path": str(DB_PATH.name),
    }


def _ph() -> str:
    return "%s" if is_postgres() else "?"


@contextmanager
def get_conn():
    """Yield a database connection configured for dict-like row access."""
    url = _get_database_url()
    if url:
        try:
            import psycopg2  # type: ignore
            from psycopg2.extras import RealDictCursor  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "DATABASE_URL is set to PostgreSQL, but psycopg2-binary is not installed. "
                "Install it with: pip install psycopg2-binary"
            ) from exc
        conn = psycopg2.connect(url, cursor_factory=RealDictCursor, connect_timeout=10)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    else:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(DB_PATH, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def _exec(conn, sql: str, params: tuple = ()):
    cur = conn.cursor()
    cur.execute(sql, params)
    return cur


def _fetchall_dicts(cur) -> List[Dict[str, Any]]:
    rows = cur.fetchall()
    return [dict(r) for r in rows]


def _fetchone_dict(cur) -> Optional[Dict[str, Any]]:
    row = cur.fetchone()
    return dict(row) if row else None


def init_db() -> None:
    """Create tables and safely apply additive migrations on both Postgres and SQLite."""
    pg = is_postgres()
    with get_conn() as conn:
        if pg:
            _exec(
                conn,
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    email TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    last_course_id TEXT,
                    created_at TEXT NOT NULL
                )
                """,
            )
            _exec(
                conn,
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    expires_at BIGINT NOT NULL,
                    user_agent TEXT,
                    created_at TEXT NOT NULL
                )
                """,
            )
            _exec(
                conn,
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
                    is_sample INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_opened_at TEXT
                )
                """,
            )
            # Additive migrations for pre-existing Postgres tables
            _exec(conn, "ALTER TABLE users ADD COLUMN IF NOT EXISTS last_course_id TEXT")
            _exec(conn, "ALTER TABLE courses ADD COLUMN IF NOT EXISTS owner_id TEXT")
            _exec(conn, "ALTER TABLE courses ADD COLUMN IF NOT EXISTS is_sample INTEGER NOT NULL DEFAULT 0")
            _exec(conn, "ALTER TABLE courses ADD COLUMN IF NOT EXISTS updated_at TEXT")
            _exec(conn, "ALTER TABLE courses ADD COLUMN IF NOT EXISTS last_opened_at TEXT")
            _exec(conn, "CREATE INDEX IF NOT EXISTS idx_courses_owner ON courses(owner_id)")
            _exec(conn, "CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id)")
        else:
            _exec(
                conn,
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    email TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    last_course_id TEXT,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
                """,
            )
            _exec(
                conn,
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    expires_at INTEGER NOT NULL,
                    user_agent TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
                )
                """,
            )
            _exec(
                conn,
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
                    is_sample INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT,
                    last_opened_at TEXT
                )
                """,
            )
            user_cols = {r["name"] for r in _fetchall_dicts(_exec(conn, "PRAGMA table_info(users)"))}
            if "last_course_id" not in user_cols:
                _exec(conn, "ALTER TABLE users ADD COLUMN last_course_id TEXT")

            course_cols = {r["name"] for r in _fetchall_dicts(_exec(conn, "PRAGMA table_info(courses)"))}
            if "owner_id" not in course_cols:
                _exec(conn, "ALTER TABLE courses ADD COLUMN owner_id TEXT")
            if "is_sample" not in course_cols:
                _exec(conn, "ALTER TABLE courses ADD COLUMN is_sample INTEGER NOT NULL DEFAULT 0")
            if "updated_at" not in course_cols:
                _exec(conn, "ALTER TABLE courses ADD COLUMN updated_at TEXT")
            if "last_opened_at" not in course_cols:
                _exec(conn, "ALTER TABLE courses ADD COLUMN last_opened_at TEXT")

            _exec(conn, "CREATE INDEX IF NOT EXISTS idx_courses_owner ON courses(owner_id)")
            _exec(conn, "CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id)")

        # Mark the seeded Python course explicitly so user courses always outrank it
        p = _ph()
        _exec(conn, f"UPDATE courses SET is_sample = 1 WHERE id = {p}", (SAMPLE_COURSE_ID,))

    seed_sample_courses()


# ---------------------------------------------------------------------------
# Users & Sessions
# ---------------------------------------------------------------------------

def create_user(name: str, email: str, password_hash: str) -> Optional[Dict[str, Any]]:
    user_id = f"u-{uuid.uuid4().hex[:12]}"
    normalized = email.strip().lower()
    now = _utc_now_iso()
    p = _ph()
    try:
        with get_conn() as conn:
            _exec(
                conn,
                f"INSERT INTO users (id, name, email, password_hash, last_course_id, created_at) VALUES ({p},{p},{p},{p},{p},{p})",
                (user_id, name.strip(), normalized, password_hash, None, now),
            )
        return {"id": user_id, "name": name.strip(), "email": normalized, "last_course_id": None}
    except Exception as exc:
        # Handle IntegrityError across sqlite3 & psycopg2
        if "unique" in str(exc).lower() or "duplicate" in str(exc).lower():
            return None
        raise


def get_user_by_email(email: str) -> Optional[Dict[str, Any]]:
    p = _ph()
    with get_conn() as conn:
        return _fetchone_dict(
            _exec(
                conn,
                f"SELECT id, name, email, password_hash, last_course_id FROM users WHERE email = {p}",
                (email.strip().lower(),),
            )
        )


def get_user_by_id(user_id: str) -> Optional[Dict[str, Any]]:
    p = _ph()
    with get_conn() as conn:
        return _fetchone_dict(
            _exec(
                conn,
                f"SELECT id, name, email, last_course_id FROM users WHERE id = {p}",
                (user_id,),
            )
        )


def set_user_last_course(user_id: str, course_id: str) -> None:
    p = _ph()
    with get_conn() as conn:
        _exec(
            conn,
            f"UPDATE users SET last_course_id = {p} WHERE id = {p}",
            (course_id, user_id),
        )


def create_session(token_hash: str, user_id: str, expires_at: int, user_agent: str = "") -> None:
    p = _ph()
    now = _utc_now_iso()
    with get_conn() as conn:
        # Opportunistically clean up expired sessions for this user
        _exec(conn, f"DELETE FROM sessions WHERE expires_at < {p}", (int(time.time()),))
        _exec(
            conn,
            f"INSERT INTO sessions (token_hash, user_id, expires_at, user_agent, created_at) VALUES ({p},{p},{p},{p},{p})",
            (token_hash, user_id, int(expires_at), (user_agent or "")[:200], now),
        )


def get_user_by_session(token_hash: str) -> Optional[Dict[str, Any]]:
    p = _ph()
    now_ts = int(time.time())
    with get_conn() as conn:
        row = _fetchone_dict(
            _exec(
                conn,
                f"""
                SELECT u.id, u.name, u.email, u.last_course_id, s.expires_at
                FROM sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.token_hash = {p}
                """,
                (token_hash,),
            )
        )
        if not row:
            return None
        if int(row["expires_at"]) < now_ts:
            _exec(conn, f"DELETE FROM sessions WHERE token_hash = {p}", (token_hash,))
            return None
        return {
            "id": row["id"],
            "name": row["name"],
            "email": row["email"],
            "last_course_id": row["last_course_id"],
        }


def delete_session(token_hash: str) -> None:
    p = _ph()
    with get_conn() as conn:
        _exec(conn, f"DELETE FROM sessions WHERE token_hash = {p}", (token_hash,))


# ---------------------------------------------------------------------------
# Courses & Recent-Course Tracking
# ---------------------------------------------------------------------------

def _summarize_course_row(r: Dict[str, Any]) -> Dict[str, Any]:
    progress = json.loads(r["progress_json"])
    data = json.loads(r["data_json"])
    modules = data.get("modules", [])
    all_lessons = [l for m in modules for l in m.get("lessons", [])]
    done_ids = set(progress.get("completed_lessons", [])) | set(progress.get("skipped_lessons", []))
    done_count = sum(1 for l in all_lessons if l.get("id") in done_ids)
    total_lessons = len(all_lessons)
    mastery_pct = round((done_count / total_lessons) * 100) if total_lessons else 0
    return {
        "id": r["id"],
        "owner_id": r["owner_id"],
        "title": r["title"],
        "channel": r["channel"],
        "youtube_id": r["youtube_id"],
        "thumbnail_url": r["thumbnail_url"],
        "duration_label": r["duration_label"],
        "description": r["description"],
        "is_sample": bool(r.get("is_sample") or r["id"] == SAMPLE_COURSE_ID),
        "total_modules": len(modules),
        "total_lessons": total_lessons,
        "done_count": done_count,
        "mastery_pct": mastery_pct,
        "progress": progress,
        "created_at": r.get("created_at"),
        "updated_at": r.get("updated_at"),
        "last_opened_at": r.get("last_opened_at"),
    }


def list_courses(user_id: Optional[str] = None) -> List[Dict[str, Any]]:
    p = _ph()
    with get_conn() as conn:
        if user_id:
            rows = _fetchall_dicts(
                _exec(
                    conn,
                    f"""
                    SELECT id, owner_id, title, channel, youtube_id, thumbnail_url,
                           duration_label, description, data_json, progress_json,
                           is_sample, created_at, updated_at, last_opened_at
                    FROM courses
                    WHERE owner_id IS NULL OR owner_id = {p}
                    ORDER BY COALESCE(is_sample, 0) ASC,
                             COALESCE(last_opened_at, updated_at, created_at) DESC
                    """,
                    (user_id,),
                )
            )
        else:
            rows = _fetchall_dicts(
                _exec(
                    conn,
                    """
                    SELECT id, owner_id, title, channel, youtube_id, thumbnail_url,
                           duration_label, description, data_json, progress_json,
                           is_sample, created_at, updated_at, last_opened_at
                    FROM courses
                    WHERE owner_id IS NULL
                    ORDER BY COALESCE(is_sample, 0) ASC,
                             COALESCE(last_opened_at, updated_at, created_at) DESC
                    """,
                )
            )
    return [_summarize_course_row(r) for r in rows]


def get_recent_course(user_id: Optional[str] = None, fallback_course_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Return the user's true most recent course from DB (never overshadowing real courses with sample)."""
    courses = list_courses(user_id=user_id)
    if not courses:
        return None

    # 1. If authenticated user has last_course_id persisted in DB, honor it
    if user_id:
        user = get_user_by_id(user_id)
        if user and user.get("last_course_id"):
            match = next((c for c in courses if c["id"] == user["last_course_id"]), None)
            if match:
                return match

    # 2. Honor explicit hint (e.g. from localStorage) if accessible
    if fallback_course_id:
        match = next((c for c in courses if c["id"] == fallback_course_id), None)
        if match:
            return match

    # 3. Prefer any non-sample course (most recently opened/updated/created first)
    non_sample = [c for c in courses if not c["is_sample"]]
    if non_sample:
        return non_sample[0]

    # 4. Only show the sample Python course if the user has NO courses yet
    return courses[0]


def get_course(course_id: str) -> Optional[Dict[str, Any]]:
    p = _ph()
    with get_conn() as conn:
        row = _fetchone_dict(_exec(conn, f"SELECT * FROM courses WHERE id = {p}", (course_id,)))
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
        "is_sample": bool(row.get("is_sample") or row["id"] == SAMPLE_COURSE_ID),
        "modules": data["modules"],
        "placement_test": data.get("placement_test", []),
        "progress": progress,
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "last_opened_at": row.get("last_opened_at"),
    }


def save_course(course: Dict[str, Any], owner_id: Optional[str] = None, is_sample: bool = False) -> None:
    data_json = json.dumps(
        {
            "modules": course["modules"],
            "placement_test": course.get("placement_test", []),
        }
    )
    progress_json = json.dumps(course["progress"])
    now = _utc_now_iso()
    sample_flag = 1 if (is_sample or course["id"] == SAMPLE_COURSE_ID) else 0
    last_opened = None if sample_flag else now
    p = _ph()

    with get_conn() as conn:
        if is_postgres():
            _exec(
                conn,
                f"""
                INSERT INTO courses
                (id, owner_id, title, channel, youtube_id, thumbnail_url, duration_label,
                 description, data_json, progress_json, is_sample, created_at, updated_at, last_opened_at)
                VALUES ({p},{p},{p},{p},{p},{p},{p},{p},{p},{p},{p},{p},{p},{p})
                ON CONFLICT (id) DO UPDATE SET
                    owner_id = COALESCE(EXCLUDED.owner_id, courses.owner_id),
                    title = EXCLUDED.title,
                    channel = EXCLUDED.channel,
                    youtube_id = EXCLUDED.youtube_id,
                    thumbnail_url = EXCLUDED.thumbnail_url,
                    duration_label = EXCLUDED.duration_label,
                    description = EXCLUDED.description,
                    data_json = EXCLUDED.data_json,
                    progress_json = EXCLUDED.progress_json,
                    is_sample = EXCLUDED.is_sample,
                    updated_at = EXCLUDED.updated_at,
                    last_opened_at = COALESCE(EXCLUDED.last_opened_at, courses.last_opened_at)
                """,
                (
                    course["id"], owner_id, course["title"], course["channel"],
                    course["youtube_id"], course["thumbnail_url"], course["duration_label"],
                    course["description"], data_json, progress_json, sample_flag, now, now, last_opened,
                ),
            )
        else:
            _exec(
                conn,
                f"""
                INSERT OR REPLACE INTO courses
                (id, owner_id, title, channel, youtube_id, thumbnail_url, duration_label,
                 description, data_json, progress_json, is_sample, created_at, updated_at, last_opened_at)
                VALUES ({p},{p},{p},{p},{p},{p},{p},{p},{p},{p},{p},{p},{p},{p})
                """,
                (
                    course["id"], owner_id, course["title"], course["channel"],
                    course["youtube_id"], course["thumbnail_url"], course["duration_label"],
                    course["description"], data_json, progress_json, sample_flag, now, now, last_opened,
                ),
            )
        if owner_id and not sample_flag:
            _exec(conn, f"UPDATE users SET last_course_id = {p} WHERE id = {p}", (course["id"], owner_id))


def touch_course(course_id: str, user_id: Optional[str] = None) -> bool:
    """Record that a course was just opened/resumed so it stays pinned as Recent."""
    now = _utc_now_iso()
    p = _ph()
    with get_conn() as conn:
        cur = _exec(
            conn,
            f"UPDATE courses SET last_opened_at = {p}, updated_at = {p} WHERE id = {p}",
            (now, now, course_id),
        )
        if user_id and cur.rowcount > 0:
            _exec(conn, f"UPDATE users SET last_course_id = {p} WHERE id = {p}", (course_id, user_id))
        return cur.rowcount > 0


def update_progress(course_id: str, progress: Dict[str, Any], user_id: Optional[str] = None) -> bool:
    now = _utc_now_iso()
    p = _ph()
    with get_conn() as conn:
        cur = _exec(
            conn,
            f"UPDATE courses SET progress_json = {p}, updated_at = {p}, last_opened_at = {p} WHERE id = {p}",
            (json.dumps(progress), now, now, course_id),
        )
        if user_id and cur.rowcount > 0:
            _exec(conn, f"UPDATE users SET last_course_id = {p} WHERE id = {p}", (course_id, user_id))
        return cur.rowcount > 0


def update_structure(course_id: str, modules: List[Dict[str, Any]]) -> bool:
    course = get_course(course_id)
    if not course:
        return False
    data_json = json.dumps(
        {
            "modules": modules,
            "placement_test": course.get("placement_test", []),
        }
    )
    now = _utc_now_iso()
    p = _ph()
    with get_conn() as conn:
        cur = _exec(
            conn,
            f"UPDATE courses SET data_json = {p}, updated_at = {p} WHERE id = {p}",
            (data_json, now, course_id),
        )
        return cur.rowcount > 0


def delete_course(course_id: str, user_id: Optional[str] = None) -> bool:
    p = _ph()
    with get_conn() as conn:
        if user_id:
            _exec(
                conn,
                f"UPDATE users SET last_course_id = NULL WHERE id = {p} AND last_course_id = {p}",
                (user_id, course_id),
            )
        cur = _exec(conn, f"DELETE FROM courses WHERE id = {p}", (course_id,))
        return cur.rowcount > 0


def seed_sample_courses() -> None:
    with get_conn() as conn:
        row = _fetchone_dict(_exec(conn, "SELECT COUNT(*) AS cnt FROM courses"))
    if row and int(row["cnt"]) > 0:
        return

    sample_python = {
        "id": SAMPLE_COURSE_ID,
        "title": "Python for Beginners – Full Course",
        "channel": "freeCodeCamp.org",
        "youtube_id": "rfscVS0vtbw",
        "thumbnail_url": "https://i.ytimg.com/vi/rfscVS0vtbw/hqdefault.jpg",
        "duration_label": "4:26:52",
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
                        "type": "lesson",
                        "title": "Variables, Strings & Numbers",
                        "start_sec": 340,
                        "end_sec": 1820,
                        "duration": "25m",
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
                        "type": "lesson",
                        "title": "Lists & Tuples",
                        "start_sec": 2540,
                        "end_sec": 3890,
                        "duration": "23m",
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
                        "type": "lesson",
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
                        "type": "lesson",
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
            "daily_minutes": 120,
        },
    }
    save_course(sample_python, is_sample=True)
