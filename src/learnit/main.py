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
    token = request.cookies.get(auth.SESSION_COOKIE)
    return auth.verify_session_token(token)


def _set_session_cookie(response: Response, user: Dict[str, Any]) -> None:
    token = auth.create_session_token(user)
    response.set_cookie(
        key=auth.SESSION_COOKIE,
        value=token,
        httponly=True,
        samesite="lax",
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
    return {"status": "ok", "courses": len(database.list_courses())}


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
def register(req: RegisterRequest, response: Response) -> Dict[str, Any]:
    if "@" not in req.email or "." not in req.email.split("@")[-1]:
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")
    pw_hash = auth.hash_password(req.password)
    user = database.create_user(req.name, req.email, pw_hash)
    if not user:
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    _set_session_cookie(response, user)
    return {"user": user}


@app.post("/api/auth/login")
def login(req: LoginRequest, response: Response) -> Dict[str, Any]:
    record = database.get_user_by_email(req.email)
    if not record or not auth.verify_password(req.password, record["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    user = {"id": record["id"], "name": record["name"], "email": record["email"]}
    _set_session_cookie(response, user)
    return {"user": user}


@app.post("/api/auth/logout")
def logout(response: Response) -> Dict[str, str]:
    response.delete_cookie(auth.SESSION_COOKIE)
    return {"status": "ok"}


@app.get("/api/auth/me")
def me(request: Request) -> Dict[str, Any]:
    return {"user": get_current_user(request)}


@app.get("/api/courses")
def get_courses(request: Request) -> List[Dict[str, Any]]:
    user = get_current_user(request)
    return database.list_courses(user_id=user["id"] if user else None)


@app.get("/api/courses/{course_id}")
def get_course_detail(course_id: str, request: Request) -> Dict[str, Any]:
    user = get_current_user(request)
    return _assert_course_access(database.get_course(course_id), user)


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


@app.post("/api/courses/generate")
async def generate_course(req: GenerateRequest, request: Request) -> Dict[str, Any]:
    user = get_current_user(request)
    video_id = extract_youtube_id(req.url)
    if not video_id:
        raise HTTPException(
            status_code=400,
            detail="Please enter a valid YouTube video URL (e.g., https://www.youtube.com/watch?v=...).",
        )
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
                if m_idx < len(llm_data["modules"]) and llm_data["modules"][m_idx].get("title"):
                    m["title"] = llm_data["modules"][m_idx]["title"]
                for l in m["lessons"]:
                    if l.get("type") != "break" and idx < len(flat_llm):
                        if flat_llm[idx].get("title"):
                            l["title"] = flat_llm[idx]["title"]
                        if flat_llm[idx].get("summary"):
                            l["summary"] = flat_llm[idx]["summary"]
                        idx += 1
    owner_id = user["id"] if user else None
    course["owner_id"] = owner_id
    database.save_course(course, owner_id=owner_id)
    return course


@app.post("/api/courses/{course_id}/progress")
def save_progress(course_id: str, req: ProgressUpdate, request: Request) -> Dict[str, str]:
    user = get_current_user(request)
    _assert_course_access(database.get_course(course_id), user)
    database.update_progress(course_id, req.model_dump())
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
    database.delete_course(course_id)
    return {"status": "deleted"}
