"""FastAPI backend for LearnIt (Free CourseIt Re-engineered)."""

from contextlib import asynccontextmanager
import os
from pathlib import Path
from typing import Any, Dict, List, Optional
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import auth, database
from .course_engine import (
    _try_llm_structure,
    build_course_from_playlist,
    build_course_from_transcript,
    extract_playlist_id,
    extract_youtube_id,
    fetch_transcript,
    fetch_youtube_metadata,
    fetch_youtube_playlist,
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    database.init_db()
    yield


app = FastAPI(title="LearnIt — Free AI Course Generator", lifespan=lifespan)

allowed_origins = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "*").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


STATIC_DIR = Path(__file__).resolve().parent.parent.parent / "static"
STATIC_DIR.mkdir(exist_ok=True)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class GenerateRequest(BaseModel):
    url: str = Field(..., min_length=5, max_length=500)
    mode: str = Field(default="auto")
    num_modules: Optional[int] = Field(default=None, ge=1, le=8)
    num_parts: Optional[int] = Field(default=None, ge=2, le=16)
    break_minutes: Optional[int] = Field(default=None, ge=0, le=60)


class RegisterRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=80)
    email: str = Field(..., min_length=5, max_length=120)
    password: str = Field(..., min_length=6, max_length=128)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=120)
    password: str = Field(..., min_length=1, max_length=128)


class StructureUpdate(BaseModel):
    modules: List[Dict[str, Any]]


class ProgressUpdate(BaseModel):
    completed_lessons: List[str]
    skipped_lessons: List[str]
    quiz_scores: Dict[str, Any]
    placement_completed: bool
    daily_minutes: int = 30


def get_current_user(request: Request) -> Optional[Dict[str, Any]]:
    raw_token = request.cookies.get(auth.SESSION_COOKIE)
    if not raw_token:
        return None
    token_hash = auth.hash_session_token(raw_token)
    return database.get_user_by_session(token_hash)


def _set_session_cookie(request: Request, response: Response, user: Dict[str, Any]) -> None:
    raw_token = auth.generate_session_token()
    token_hash = auth.hash_session_token(raw_token)
    expires_at = auth.session_expiry_ts()
    user_agent = request.headers.get("user-agent", "")
    database.create_session(token_hash, user["id"], expires_at, user_agent=user_agent)
    secure = auth.is_https_request(dict(request.headers), request.url.scheme)
    response.set_cookie(
        key=auth.SESSION_COOKIE,
        value=raw_token,
        httponly=True,
        samesite="lax",
        secure=secure,
        path="/",
        max_age=auth.SESSION_TTL_SEC,
    )


def _assert_course_access(course: Optional[Dict[str, Any]], user: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")
    owner_id = course.get("owner_id")
    if owner_id and (not user or owner_id != user["id"]):
        raise HTTPException(status_code=403, detail="Not authorized to access this course")
    return course


@app.get("/health")
def health_check() -> Dict[str, Any]:
    return {
        "status": "ok",
        "database": database.db_info(),
        "courses": len(database.list_courses()),
    }


@app.get("/")
def serve_home() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/courses")
def serve_courses_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "courses.html")


@app.get("/features")
def serve_features_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "features.html")


@app.get("/how-it-works")
def serve_how_it_works_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "how-it-works.html")


@app.get("/player")
@app.get("/player/{course_id}")
def serve_player_page(course_id: Optional[str] = None) -> FileResponse:
    return FileResponse(STATIC_DIR / "player.html")


@app.post("/api/auth/register")
def register(req: RegisterRequest, request: Request, response: Response) -> Dict[str, Any]:
    email = req.email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")
    if len(req.password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters.")
    pw_hash = auth.hash_password(req.password)
    user = database.create_user(req.name, email, pw_hash)
    if not user:
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    _set_session_cookie(request, response, user)
    return {"user": user}


@app.post("/api/auth/login")
def login(req: LoginRequest, request: Request, response: Response) -> Dict[str, Any]:
    record = database.get_user_by_email(req.email)
    if not record or not auth.verify_password(req.password, record["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    user = {
        "id": record["id"],
        "name": record["name"],
        "email": record["email"],
        "last_course_id": record.get("last_course_id"),
    }
    _set_session_cookie(request, response, user)
    return {"user": user}


@app.post("/api/auth/logout")
def logout(request: Request, response: Response) -> Dict[str, str]:
    raw_token = request.cookies.get(auth.SESSION_COOKIE)
    if raw_token:
        database.delete_session(auth.hash_session_token(raw_token))
    response.delete_cookie(auth.SESSION_COOKIE, path="/")
    return {"status": "ok"}


@app.get("/api/auth/me")
def me(request: Request) -> Dict[str, Any]:
    return {"user": get_current_user(request)}


@app.get("/api/courses")
def get_courses(request: Request) -> List[Dict[str, Any]]:
    user = get_current_user(request)
    return database.list_courses(user_id=user["id"] if user else None)


@app.get("/api/courses/recent")
def get_recent_course_endpoint(request: Request, hint: Optional[str] = None) -> Dict[str, Any]:
    user = get_current_user(request)
    course = database.get_recent_course(
        user_id=user["id"] if user else None,
        fallback_course_id=hint,
    )
    return {"course": course}


@app.post("/api/courses/sync")
def sync_cached_courses(req: Dict[str, Any], request: Request) -> Dict[str, Any]:
    """Restore any missing courses from client cache (safe against ephemeral serverless cold starts)."""
    user = get_current_user(request)
    owner_id = user["id"] if user else None
    raw_list = req.get("courses") or []
    restored = 0
    for c in raw_list[:20]:
        if not isinstance(c, dict):
            continue
        cid = str(c.get("id") or "")
        if not cid or cid == database.SAMPLE_COURSE_ID:
            continue
        required = ("title", "channel", "youtube_id", "thumbnail_url", "duration_label", "modules")
        if not all(k in c for k in required):
            continue
        if database.get_course(cid):
            continue
        course_obj = {
            "id": cid,
            "title": str(c["title"]),
            "channel": str(c["channel"]),
            "youtube_id": str(c["youtube_id"]),
            "thumbnail_url": str(c["thumbnail_url"]),
            "duration_label": str(c["duration_label"]),
            "description": str(c.get("description", "")),
            "modules": c["modules"],
            "placement_test": c.get("placement_test", []),
            "progress": c.get(
                "progress",
                {
                    "completed_lessons": [],
                    "skipped_lessons": [],
                    "quiz_scores": {},
                    "placement_completed": False,
                    "daily_minutes": 120,
                },
            ),
        }
        database.save_course(course_obj, owner_id=owner_id)
        restored += 1
    return {"restored": restored, "courses": database.list_courses(user_id=owner_id)}


@app.get("/api/courses/{course_id}")
def get_course_detail(course_id: str, request: Request) -> Dict[str, Any]:
    user = get_current_user(request)
    course = _assert_course_access(database.get_course(course_id), user)
    database.touch_course(course_id, user_id=user["id"] if user else None)
    return course


@app.post("/api/courses/{course_id}/touch")
def touch_course_endpoint(course_id: str, request: Request) -> Dict[str, str]:
    user = get_current_user(request)
    _assert_course_access(database.get_course(course_id), user)
    database.touch_course(course_id, user_id=user["id"] if user else None)
    return {"status": "ok"}


class PlaylistGenerateRequest(BaseModel):
    url: str = Field(..., min_length=5, max_length=500)
    target_module_minutes: int = Field(default=30, ge=10, le=120)
    break_minutes: int = Field(default=5, ge=0, le=30)


@app.post("/api/courses/generate-playlist")
async def generate_playlist_course(req: PlaylistGenerateRequest, request: Request) -> Dict[str, Any]:
    user = get_current_user(request)
    playlist_id = extract_playlist_id(req.url)
    if not playlist_id:
        raise HTTPException(
            status_code=400,
            detail="Please enter a valid YouTube playlist URL containing list=...",
        )
    playlist_meta = await fetch_youtube_playlist(playlist_id)
    if not playlist_meta["videos"]:
        raise HTTPException(
            status_code=404,
            detail="Could not load videos from this playlist. Make sure the playlist is public.",
        )
    course = build_course_from_playlist(
        playlist_id,
        playlist_meta,
        target_module_minutes=req.target_module_minutes,
        break_minutes=req.break_minutes,
    )
    owner_id = user["id"] if user else None
    course["owner_id"] = owner_id
    database.save_course(course, owner_id=owner_id)
    return course


class RestoreCourseRequest(BaseModel):
    course: Dict[str, Any]


@app.post("/api/courses/restore")
def restore_course(req: RestoreCourseRequest, request: Request) -> Dict[str, Any]:
    """Restore a course from client cache (prevents 'Course not found' on ephemeral cold starts)."""
    user = get_current_user(request)
    c = req.course
    required = ("id", "title", "channel", "youtube_id", "thumbnail_url", "duration_label", "modules")
    if not all(k in c for k in required):
        raise HTTPException(status_code=400, detail="Invalid course payload")
    existing = database.get_course(str(c["id"]))
    if existing:
        return _assert_course_access(existing, user)
    course_obj = {
        "id": str(c["id"]),
        "title": str(c["title"]),
        "channel": str(c["channel"]),
        "youtube_id": str(c["youtube_id"]),
        "thumbnail_url": str(c["thumbnail_url"]),
        "duration_label": str(c["duration_label"]),
        "description": str(c.get("description", "")),
        "modules": c["modules"],
        "placement_test": c.get("placement_test", []),
        "progress": c.get(
            "progress",
            {
                "completed_lessons": [],
                "skipped_lessons": [],
                "quiz_scores": {},
                "placement_completed": False,
                "daily_minutes": 120,
            },
        ),
    }
    owner_id = user["id"] if user else None
    course_obj["owner_id"] = owner_id
    database.save_course(course_obj, owner_id=owner_id)
    return course_obj


@app.post("/api/courses/generate")
async def generate_course(req: GenerateRequest, request: Request) -> Dict[str, Any]:
    user = get_current_user(request)
    raw_url = req.url.strip()

    # Auto-detect playlist links even if pasted on the Single Video tab
    playlist_id = extract_playlist_id(raw_url)
    video_id = extract_youtube_id(raw_url)
    if playlist_id and not video_id:
        playlist_meta = await fetch_youtube_playlist(playlist_id)
        if not playlist_meta["videos"]:
            raise HTTPException(
                status_code=404,
                detail="Could not load videos from this playlist. Make sure the playlist is public.",
            )
        course = build_course_from_playlist(
            playlist_id,
            playlist_meta,
            target_module_minutes=45,
            break_minutes=req.break_minutes if req.break_minutes is not None else 5,
        )
        owner_id = user["id"] if user else None
        course["owner_id"] = owner_id
        database.save_course(course, owner_id=owner_id)
        return course

    if not video_id:
        raise HTTPException(
            status_code=400,
            detail="Please enter a valid YouTube video URL (e.g., https://www.youtube.com/watch?v=...).",
        )
    try:
        meta = await fetch_youtube_metadata(video_id)
        transcript = fetch_transcript(video_id)
        is_auto = req.mode.lower() != "manual"
        course = build_course_from_transcript(
            video_id,
            meta,
            transcript,
            num_modules=None if is_auto else req.num_modules,
            num_parts=None if is_auto else req.num_parts,
            break_minutes=None if is_auto else (req.break_minutes or 0),
        )
        if transcript:
            llm_data = await _try_llm_structure(
                meta,
                transcript,
                num_modules=None if is_auto else (req.num_modules or 2),
                num_parts=None if is_auto else (req.num_parts or 4),
            )
            if llm_data and llm_data.get("modules"):
                flat_llm = [l for m in llm_data["modules"] for l in m.get("lessons", [])]
                idx = 0
                for m_idx, m in enumerate(course["modules"]):
                    if m_idx < len(llm_data["modules"]):
                        llm_mt = str(llm_data["modules"][m_idx].get("title") or "").strip()
                        if llm_mt:
                            m["title"] = llm_mt
                    for l in m["lessons"]:
                        if l.get("type") != "break" and idx < len(flat_llm):
                            llm_lt = str(flat_llm[idx].get("title") or "").strip()
                            llm_ls = str(flat_llm[idx].get("summary") or "").strip()
                            if llm_lt:
                                l["title"] = llm_lt
                            if llm_ls:
                                l["summary"] = llm_ls
                            idx += 1
        owner_id = user["id"] if user else None
        course["owner_id"] = owner_id
        database.save_course(course, owner_id=owner_id)
        return course
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to generate course from this YouTube link: {exc}",
        )


@app.post("/api/courses/{course_id}/progress")
def save_progress(course_id: str, req: ProgressUpdate, request: Request) -> Dict[str, str]:
    user = get_current_user(request)
    _assert_course_access(database.get_course(course_id), user)
    database.update_progress(course_id, req.model_dump(), user_id=user["id"] if user else None)
    return {"status": "ok"}


@app.put("/api/courses/{course_id}/structure")
def save_structure(course_id: str, req: StructureUpdate, request: Request) -> Dict[str, str]:
    user = get_current_user(request)
    _assert_course_access(database.get_course(course_id), user)
    database.update_structure(course_id, req.modules)
    return {"status": "ok"}


@app.delete("/api/courses/{course_id}")
def remove_course(course_id: str, request: Request) -> Dict[str, str]:
    user = get_current_user(request)
    _assert_course_access(database.get_course(course_id), user)
    database.delete_course(course_id, user_id=user["id"] if user else None)
    return {"status": "deleted"}
