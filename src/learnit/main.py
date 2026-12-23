"""FastAPI backend for LearnIt (Free CourseIt Re-engineered)."""

from contextlib import asynccontextmanager
import os
from pathlib import Path
from typing import Any, Dict, List, Optional
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import database
from .course_engine import (
    _try_llm_structure,
    build_course_from_transcript,
    extract_youtube_id,
    fetch_transcript,
    fetch_youtube_metadata,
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
    num_modules: Optional[int] = Field(default=None, ge=1, le=8)
    num_parts: Optional[int] = Field(default=None, ge=2, le=16)
    break_minutes: int = Field(default=0, ge=0, le=60)


class StructureUpdate(BaseModel):
    modules: List[Dict[str, Any]]


class ProgressUpdate(BaseModel):
    completed_lessons: List[str]
    skipped_lessons: List[str]
    quiz_scores: Dict[str, Any]
    placement_completed: bool
    daily_minutes: int = 30


@app.get("/health")
def health_check() -> Dict[str, Any]:
    return {"status": "ok", "courses": len(database.list_courses())}


@app.get("/")
def serve_home() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/courses")
def get_courses() -> List[Dict[str, Any]]:
    return database.list_courses()


@app.get("/api/courses/{course_id}")
def get_course_detail(course_id: str) -> Dict[str, Any]:
    course = database.get_course(course_id)
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")
    return course


@app.post("/api/courses/generate")
async def generate_course(req: GenerateRequest) -> Dict[str, Any]:
    video_id = extract_youtube_id(req.url)
    if not video_id:
        raise HTTPException(
            status_code=400,
            detail="Please enter a valid YouTube video URL (e.g., https://www.youtube.com/watch?v=...).",
        )
    meta = await fetch_youtube_metadata(video_id)
    transcript = fetch_transcript(video_id)
    course = build_course_from_transcript(
        video_id,
        meta,
        transcript,
        num_modules=req.num_modules,
        num_parts=req.num_parts,
        break_minutes=req.break_minutes,
    )
    if transcript:
        llm_data = await _try_llm_structure(
            meta,
            transcript,
            num_modules=req.num_modules or 2,
            num_parts=req.num_parts or 4,
        )
        if llm_data and llm_data.get("modules"):
            # Apply LLM-generated topic titles and summaries onto the structured course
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
    database.save_course(course)
    return course


@app.post("/api/courses/{course_id}/progress")
def save_progress(course_id: str, req: ProgressUpdate) -> Dict[str, str]:
    ok = database.update_progress(course_id, req.model_dump())
    if not ok:
        raise HTTPException(status_code=404, detail="Course not found")
    return {"status": "ok"}


@app.put("/api/courses/{course_id}/structure")
def save_structure(course_id: str, req: StructureUpdate) -> Dict[str, str]:
    ok = database.update_structure(course_id, req.modules)
    if not ok:
        raise HTTPException(status_code=404, detail="Course not found")
    return {"status": "ok"}


@app.delete("/api/courses/{course_id}")
def remove_course(course_id: str) -> Dict[str, str]:
    ok = database.delete_course(course_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Course not found")
    return {"status": "deleted"}
