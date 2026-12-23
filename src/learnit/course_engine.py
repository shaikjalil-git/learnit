"""YouTube metadata, chapter & full-transcript extraction, and topic-naming course engine."""

from collections import Counter
import json
import os
import re
from urllib.parse import parse_qs, urlparse
import uuid
from typing import Any, Dict, List, Optional
import httpx
from youtube_transcript_api import YouTubeTranscriptApi

STOPWORDS = {
    "the", "and", "that", "this", "with", "for", "are", "was", "were", "have", "has", "had",
    "you", "your", "they", "their", "them", "from", "into", "about", "what", "when", "where",
    "which", "who", "how", "why", "will", "would", "could", "should", "can", "cant", "don",
    "dont", "did", "does", "not", "but", "just", "like", "know", "think", "going", "gonna",
    "want", "need", "make", "made", "take", "get", "got", "see", "look", "come", "here",
    "there", "then", "than", "also", "very", "really", "actually", "basically", "literally",
    "right", "okay", "yeah", "well", "guys", "everyone", "today", "video", "welcome", "hello",
    "thing", "things", "something", "anything", "everything", "nothing", "some", "many",
    "more", "most", "much", "other", "another", "each", "every", "both", "all", "any", "one",
    "two", "three", "first", "second", "next", "now", "way", "use", "using", "used", "let",
    "lets", "say", "said", "tell", "talk", "talking", "show", "called", "mean", "means",
    "kind", "sort", "part", "example", "over", "under", "again", "back", "down", "only",
    "even", "still", "been", "being", "its", "it's", "we're", "you're", "that's", "there's",
    "what's", "i'm", "we", "our", "out", "off", "too", "because", "since", "while", "before",
    "after", "able", "inside", "within", "through", "across", "around", "little", "bit",
}


def extract_playlist_id(url: str) -> Optional[str]:
    """Extract YouTube playlist ID (list=...) from playlist or watch URLs."""
    raw = url.strip()
    if re.fullmatch(r"(PL|UU|OL|RD|FL)[0-9A-Za-z_-]{10,}", raw):
        return raw
    parsed = urlparse(raw)
    host = (parsed.netloc or "").lower().removeprefix("www.")
    if host in {"youtube.com", "m.youtube.com", "music.youtube.com", "youtube-nocookie.com"}:
        list_id = parse_qs(parsed.query).get("list", [""])[0]
        if list_id and re.fullmatch(r"[0-9A-Za-z_-]{10,}", list_id):
            return list_id
    return None


def _parse_duration_text(text: str) -> int:
    """Parse duration strings like '12:34' or '1:02:15' into seconds."""
    if not text:
        return 0
    cleaned = text.strip()
    if re.fullmatch(r"\d+(?::\d{1,2}){1,2}", cleaned):
        return _parse_timestamp_str(cleaned)
    return 0


def _walk_json(obj: Any):
    """Yield every dict inside a nested JSON structure."""
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _walk_json(v)
    elif isinstance(obj, list):
        for item in obj:
            yield from _walk_json(item)


async def fetch_youtube_playlist(playlist_id: str, max_videos: int = 30) -> Dict[str, Any]:
    """Fetch playlist title, channel, and video list directly from YouTube (no API key required)."""
    playlist_url = f"https://www.youtube.com/playlist?list={playlist_id}"
    title = f"YouTube Playlist ({playlist_id})"
    channel = "YouTube Creator"
    videos: List[Dict[str, Any]] = []
    seen_ids = set()

    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            resp = await client.get(
                playlist_url,
                headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en-US,en;q=0.9"},
            )
            if resp.status_code == 200:
                html = resp.text
                m = re.search(r"var ytInitialData = (\{.*?\});</script>", html)
                if m:
                    data = json.loads(m.group(1))
                    meta = data.get("metadata", {}).get("playlistMetadataRenderer", {})
                    if meta.get("title"):
                        title = meta["title"].strip()

                    for node in _walk_json(data):
                        if "playlistVideoRenderer" in node:
                            v = node["playlistVideoRenderer"]
                            vid = v.get("videoId", "")
                            if not vid or vid in seen_ids or not re.fullmatch(r"[0-9A-Za-z_-]{11}", vid):
                                continue
                            seen_ids.add(vid)
                            runs = v.get("title", {}).get("runs", [])
                            v_title = (
                                runs[0].get("text", "")
                                if runs
                                else v.get("title", {}).get("simpleText", f"Video {len(videos) + 1}")
                            )
                            dur_sec = int(v.get("lengthSeconds") or 0)
                            if not dur_sec:
                                dur_sec = _parse_duration_text(
                                    v.get("lengthText", {}).get("simpleText", "")
                                )
                            owner_runs = v.get("shortBylineText", {}).get("runs", [])
                            if owner_runs and channel == "YouTube Creator":
                                channel = owner_runs[0].get("text", channel)
                            videos.append(
                                {
                                    "video_id": vid,
                                    "title": v_title.strip() or f"Video {len(videos) + 1}",
                                    "duration_sec": dur_sec if dur_sec > 0 else 480,
                                    "thumbnail_url": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                                }
                            )
                            if len(videos) >= max_videos:
                                break
    except Exception:
        pass

    return {
        "playlist_id": playlist_id,
        "title": title,
        "channel": channel,
        "videos": videos,
    }


def build_course_from_playlist(
    playlist_id: str,
    playlist_meta: Dict[str, Any],
    target_module_minutes: int = 30,
    break_minutes: int = 5,
) -> Dict[str, Any]:
    """Group playlist videos into timed modules with study breaks between them."""
    videos = playlist_meta.get("videos", [])
    course_id = f"pl-{playlist_id[:12]}-{uuid.uuid4().hex[:6]}"
    first_vid = videos[0]["video_id"] if videos else "dQw4w9WgXcQ"
    total_sec = sum(v["duration_sec"] for v in videos)
    target_sec = max(600, min(7200, target_module_minutes * 60))

    modules: List[Dict[str, Any]] = []
    bucket: List[Dict[str, Any]] = []
    bucket_sec = 0

    def _flush_module(items: List[Dict[str, Any]], idx: int, add_break: bool) -> None:
        if not items:
            return
        start_name = re.sub(r"^\d+[\.\)\-\s]+", "", items[0]["title"]).strip()[:28]
        end_name = re.sub(r"^\d+[\.\)\-\s]+", "", items[-1]["title"]).strip()[:28]
        mod_title = (
            f"{start_name} → {end_name}"
            if len(items) > 1 and start_name.lower() != end_name.lower()
            else start_name
        )
        mod_lessons = list(items)
        if add_break and break_minutes > 0:
            mod_lessons.append(
                {
                    "id": f"brk-{idx}",
                    "type": "break",
                    "title": f"☕ {break_minutes}m Study Break",
                    "start_sec": 0,
                    "end_sec": 0,
                    "duration": f"{break_minutes}m",
                    "summary": "Pause after this batch of videos, hydrate, and let the material sink in.",
                    "notes": [],
                    "quiz": [],
                }
            )
        modules.append(
            {
                "id": f"m-{idx}",
                "title": f"Module {idx}: {mod_title}",
                "lessons": mod_lessons,
            }
        )

    for i, v in enumerate(videos):
        dur_min = max(1, round(v["duration_sec"] / 60))
        lesson = {
            "id": f"l-{i+1}",
            "type": "lesson",
            "youtube_id": v["video_id"],
            "title": v["title"],
            "start_sec": 0,
            "end_sec": v["duration_sec"],
            "duration": f"{dur_min}m",
            "summary": f"Playlist video {i + 1} of {len(videos)}: {v['title']}.",
            "notes": [
                {
                    "timestamp": 0,
                    "label": "00:00",
                    "text": f"Watch '{v['title']}' and jot down key concepts in your personal scratchpad.",
                }
            ],
            "quiz": _build_quiz_for_segment(v["title"], [v["title"]], 0),
        }
        if bucket and (bucket_sec + v["duration_sec"] > target_sec or len(bucket) >= 4):
            _flush_module(bucket, len(modules) + 1, add_break=True)
            bucket = []
            bucket_sec = 0
        bucket.append(lesson)
        bucket_sec += v["duration_sec"]

    if bucket:
        _flush_module(bucket, len(modules) + 1, add_break=False)

    placement_test = [
        {
            "id": f"pt-{idx+1}",
            "question": f"Are you already comfortable with: {v['title']}?",
            "options": [
                "Yes — I already know this well (skip video)",
                "Somewhat — I'd like a quick review",
                "No — teach me from scratch",
            ],
            "correct_index": 0,
            "unlocks_lesson_ids": [f"l-{idx+1}"],
            "explanation": f"If you already mastered '{v['title']}', we'll skip it to save you time.",
        }
        for idx, v in enumerate(videos[:3])
    ]

    return {
        "id": course_id,
        "title": playlist_meta["title"],
        "channel": playlist_meta["channel"],
        "youtube_id": first_vid,
        "thumbnail_url": f"https://i.ytimg.com/vi/{first_vid}/hqdefault.jpg",
        "duration_label": format_timestamp(total_sec),
        "description": f"Playlist path built from {len(videos)} videos by {playlist_meta['channel']}, grouped into ~{target_module_minutes}m modules with study breaks.",
        "modules": modules,
        "placement_test": placement_test,
        "progress": {
            "completed_lessons": [],
            "skipped_lessons": [],
            "quiz_scores": {},
            "placement_completed": False,
            "daily_minutes": target_module_minutes,
        },
    }


def extract_youtube_id(url: str) -> Optional[str]:
    """Extract 11-char YouTube video ID strictly from YouTube URLs or bare IDs."""
    raw = url.strip()
    if re.fullmatch(r"[0-9A-Za-z_-]{11}", raw):
        return raw

    parsed = urlparse(raw)
    host = (parsed.netloc or "").lower().removeprefix("www.")
    if host == "youtu.be":
        vid = parsed.path.lstrip("/").split("/")[0]
        return vid if re.fullmatch(r"[0-9A-Za-z_-]{11}", vid) else None

    if host in {"youtube.com", "m.youtube.com", "music.youtube.com", "youtube-nocookie.com"}:
        if parsed.path == "/watch":
            vid = parse_qs(parsed.query).get("v", [""])[0]
            return vid if re.fullmatch(r"[0-9A-Za-z_-]{11}", vid) else None
        for prefix in ("/embed/", "/shorts/", "/live/", "/v/"):
            if parsed.path.startswith(prefix):
                vid = parsed.path[len(prefix) :].split("/")[0]
                return vid if re.fullmatch(r"[0-9A-Za-z_-]{11}", vid) else None
    return None


def format_timestamp(seconds: float) -> str:
    sec = int(max(0, seconds))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def _parse_timestamp_str(ts_str: str) -> int:
    parts = [int(p) for p in ts_str.strip().split(":")]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return 0


async def fetch_youtube_metadata(video_id: str) -> Dict[str, Any]:
    """Fetch title, channel, and video chapters (if present) without any API key."""
    title = f"YouTube Course ({video_id})"
    channel = "YouTube Creator"
    chapters: List[Dict[str, Any]] = []

    oembed_url = f"https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={video_id}&format=json"
    watch_url = f"https://www.youtube.com/watch?v={video_id}"

    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
        try:
            resp = await client.get(oembed_url)
            if resp.status_code == 200:
                data = resp.json()
                title = data.get("title", title)
                channel = data.get("author_name", channel)
        except Exception:
            pass

        # Extract chapters from watch page description / ytInitialData
        try:
            page = await client.get(watch_url, headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en-US,en;q=0.9"})
            if page.status_code == 200:
                html = page.text
                # Look for chapterRenderer JSON objects
                chap_matches = re.findall(
                    r'"chapterRenderer":\{"title":\{"simpleText":"([^"]+)"\},"timeRangeStartMillis":(\d+)',
                    html,
                )
                for c_title, ms_str in chap_matches:
                    chapters.append({"title": c_title.strip(), "start_sec": int(ms_str) // 1000})
        except Exception:
            pass

    return {
        "title": title,
        "channel": channel,
        "thumbnail_url": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        "chapters": chapters,
    }


def fetch_transcript(video_id: str) -> List[Dict[str, Any]]:
    """Fetch full transcript segments [{text, start, duration}] if available."""
    try:
        api = YouTubeTranscriptApi()
        if hasattr(api, "fetch"):
            fetched = api.fetch(video_id)
            return [
                {"text": item.text, "start": float(item.start), "duration": float(item.duration)}
                for item in fetched
            ]
        raw = YouTubeTranscriptApi.get_transcript(video_id)
        return [
            {"text": item["text"], "start": float(item["start"]), "duration": float(item["duration"])}
            for item in raw
        ]
    except Exception:
        return []


def _clean_text(text: str) -> str:
    text = re.sub(r"\[.*?\]", " ", text)  # remove [Music], [Applause]
    return re.sub(r"\s+", " ", text).strip()


def _extract_top_concepts(full_text: str, global_counts: Counter, top_n: int = 3) -> List[str]:
    """Rank segment words by TF-IDF-like specificity against the whole video."""
    tokens = re.findall(r"\b[a-zA-Z][a-zA-Z0-9+#]{2,}\b", full_text.lower())
    filtered = [t for t in tokens if t not in STOPWORDS and len(t) >= 3]
    if not filtered:
        return []

    local_counts = Counter(filtered)
    scored = []
    for word, count in local_counts.items():
        # Prefer words concentrated in this segment vs appearing everywhere
        global_freq = max(1, global_counts.get(word, 1))
        specificity = (count * 1.5) / (1.0 + 0.25 * global_freq)
        scored.append((specificity, count, word))

    scored.sort(reverse=True)
    result = []
    for _, _, w in scored:
        formatted = w.upper() if w in {"api", "sql", "css", "html", "oop", "dom", "cli", "jwt", "http", "json", "ai", "ml"} else w.capitalize()
        if formatted not in result:
            result.append(formatted)
        if len(result) >= top_n:
            break
    return result


def _synthesize_part_title(
    part_idx: int,
    chunk_text: str,
    start_sec: int,
    end_sec: int,
    chapters: List[Dict[str, Any]],
    global_counts: Counter,
) -> str:
    """Create a clean conceptual Part Title from chapters or whole-segment analysis."""
    # 1. Prefer real YouTube chapter title if one starts inside this segment
    for ch in chapters:
        if start_sec <= ch["start_sec"] < end_sec:
            clean_ch = re.sub(r"^\d+[\.\)\-\s]+", "", ch["title"]).strip()
            if clean_ch and len(clean_ch) > 3:
                return clean_ch[:55]

    # 2. Look for explicit topic-announcement patterns across the segment
    intro_patterns = [
        r"(?:let'?s\s+(?:talk\s+about|look\s+at|learn\s+about|build|create|understand|explore)|we(?:'re|\s+are)\s+going\s+to\s+(?:cover|build|learn|use|look\s+at)|next\s+(?:up\s+)?is|introduction\s+to)\s+([a-zA-Z0-9\s+#\-]{4,36})",
    ]
    for pat in intro_patterns:
        m = re.search(pat, chunk_text, flags=re.IGNORECASE)
        if m:
            candidate = m.group(1).strip(" .,!?")
            words = [w for w in candidate.split() if w.lower() not in {"the", "a", "an", "and", "or", "to", "of", "in", "how"}]
            if 1 <= len(words) <= 5:
                titled = " ".join(w.capitalize() for w in words[:4])
                if len(titled) >= 5:
                    return titled

    # 3. Synthesize conceptual title from top TF-IDF concepts across the whole chunk
    concepts = _extract_top_concepts(chunk_text, global_counts, top_n=3)
    if len(concepts) >= 2:
        return f"{concepts[0]} & {concepts[1]}"
    if len(concepts) == 1:
        return f"Mastering {concepts[0]}"
    return f"Core Concept {part_idx + 1}"


def _synthesize_summary(chunk_text: str, part_title: str, concepts: List[str]) -> str:
    """Summarize the segment cleanly without raw filler openers."""
    sentences = re.split(r"(?<=[.!?])\s+", chunk_text)
    for s in sentences:
        s_clean = s.strip()
        if len(s_clean) > 45 and not re.match(r"^(hey|hi|hello|welcome|so|okay|alright|um|uh)\b", s_clean, re.I):
            return s_clean[:165].rsplit(" ", 1)[0] + ("..." if len(s_clean) > 165 else "")
    if concepts:
        return f"Deep dive into {part_title}, covering {', '.join(concepts[:3]).lower()} with practical walkthroughs."
    return f"Focused walkthrough on {part_title}."


def _build_quiz_for_segment(lesson_title: str, concepts: List[str], timestamp: int) -> List[Dict[str, Any]]:
    primary = concepts[0] if concepts else lesson_title
    secondary = concepts[1] if len(concepts) > 1 else "core workflow"
    return [
        {
            "question": f"Which concepts are central to '{lesson_title}'?",
            "options": [
                f"{primary} and {secondary}",
                "Unrelated hardware assembly",
                "Deprecated legacy configuration only",
                "None of the above",
            ],
            "correct_index": 0,
            "timestamp": timestamp,
            "explanation": f"In '{lesson_title}' (around {format_timestamp(timestamp)}), the lesson focuses on {primary} and {secondary}.",
        }
    ]


async def _try_llm_structure(
    meta: Dict[str, Any],
    transcript: List[Dict[str, Any]],
    num_modules: Optional[int] = None,
    num_parts: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    """If GEMINI_API_KEY or OPENAI_API_KEY is set, read the whole transcript via LLM for naming."""
    gemini_key = os.getenv("GEMINI_API_KEY")
    openai_key = os.getenv("OPENAI_API_KEY")
    if not gemini_key and not openai_key:
        return None

    # Compress full video transcript with timestamps so it fits cleanly in prompt
    sampled = []
    step = max(1, len(transcript) // 120)
    for seg in transcript[::step]:
        sampled.append(f"[{format_timestamp(seg['start'])}] {_clean_text(seg['text'])}")
    digest = "\n".join(sampled)[:14000]

    partition_rule = (
        f"Partition it into exactly {num_modules} modules and {num_parts} total lessons (parts)."
        if num_modules and num_parts
        else "Smartly choose the optimal number of modules (2-4) and bite-sized lessons (4-10) based on natural topic shifts."
    )
    prompt = (
        f"You read the full transcript of '{meta['title']}' by {meta['channel']}.\n"
        f"{partition_rule}\n"
        f"Name every module and part cleanly by topic (NEVER copy raw transcript sentences).\n"
        f"Return STRICT JSON: {{\"modules\":[{{\"title\":\"...\",\"lessons\":[{{\"title\":\"...\",\"start_sec\":0,\"summary\":\"...\"}}]}}]}}\n\n"
        f"Transcript:\n{digest}"
    )

    try:
        async with httpx.AsyncClient(timeout=25.0) as client:
            if gemini_key:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={gemini_key}"
                r = await client.post(url, json={"contents": [{"parts": [{"text": prompt}]}]})
                if r.status_code == 200:
                    raw = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                    raw = re.sub(r"^```json|```$", "", raw.strip(), flags=re.MULTILINE).strip()
                    return json.loads(raw)
            elif openai_key:
                r = await client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {openai_key}"},
                    json={
                        "model": "gpt-4o-mini",
                        "messages": [{"role": "user", "content": prompt}],
                        "response_format": {"type": "json_object"},
                    },
                )
                if r.status_code == 200:
                    return json.loads(r.json()["choices"][0]["message"]["content"])
    except Exception:
        return None
    return None


def build_course_from_transcript(
    video_id: str,
    meta: Dict[str, Any],
    transcript: List[Dict[str, Any]],
    num_modules: Optional[int] = None,
    num_parts: Optional[int] = None,
    break_minutes: Optional[int] = None,
) -> Dict[str, Any]:
    """Read the whole video transcript & chapters to produce topic-named modules and parts."""
    course_id = f"yt-{video_id}-{uuid.uuid4().hex[:6]}"
    chapters: List[Dict[str, Any]] = meta.get("chapters", [])
    is_auto = num_modules is None and num_parts is None

    if not transcript:
        total_duration = 1800
        count = max(2, min(12, num_parts)) if num_parts else (len(chapters) if 2 <= len(chapters) <= 12 else 4)
        target_modules = max(1, min(8, num_modules)) if num_modules else (2 if count <= 4 else 3)
        effective_break = 5 if (is_auto and break_minutes is None) else (break_minutes or 0)
        step_sec = total_duration // count
        lessons = []
        for i in range(count):
            ch_title = chapters[i]["title"] if i < len(chapters) else f"Core Topic {i + 1}"
            start_s = chapters[i]["start_sec"] if i < len(chapters) else i * step_sec
            lessons.append(
                {
                    "id": f"l-{i+1}",
                    "type": "lesson",
                    "title": ch_title,
                    "start_sec": start_s,
                    "end_sec": start_s + step_sec,
                    "duration": f"{max(1, step_sec // 60)}m",
                    "summary": f"Focused breakdown of {ch_title} from {meta['title']}.",
                    "notes": [
                        {
                            "timestamp": start_s,
                            "label": format_timestamp(start_s),
                            "text": f"Key takeaway for {ch_title} — review examples and core principles.",
                        }
                    ],
                    "quiz": _build_quiz_for_segment(ch_title, [ch_title], start_s),
                }
            )
    else:
        last_seg = transcript[-1]
        total_duration = int(last_seg["start"] + last_seg["duration"])
        if num_parts:
            count = max(2, min(16, num_parts))
        elif 3 <= len(chapters) <= 14:
            # AUTO mode: align parts to the creator's real chapters when available
            count = len(chapters)
        else:
            # AUTO mode: ~12 minutes per bite-sized part, between 3 and 10 parts
            count = max(3, min(10, round(total_duration / 720) or 4))

        target_modules = (
            max(1, min(8, num_modules))
            if num_modules
            else (2 if count <= 4 else 3 if count <= 8 else 4)
        )
        effective_break = (
            5 if (is_auto and break_minutes is None and total_duration >= 1500) else (break_minutes or 0)
        )

        # Read the ENTIRE video transcript first to build global concept frequencies
        whole_video_tokens = re.findall(
            r"\b[a-zA-Z][a-zA-Z0-9+#]{2,}\b",
            " ".join(_clean_text(s["text"]) for s in transcript).lower(),
        )
        global_counts = Counter(t for t in whole_video_tokens if t not in STOPWORDS)

        chunk_size = max(1, len(transcript) // count)
        lessons = []
        for i in range(count):
            chunk = transcript[i * chunk_size : (i + 1) * chunk_size if i < count - 1 else len(transcript)]
            if not chunk:
                continue
            start_sec = int(chunk[0]["start"])
            end_sec = int(chunk[-1]["start"] + chunk[-1]["duration"])
            dur_min = max(1, (end_sec - start_sec) // 60)

            chunk_text = " ".join(_clean_text(s["text"]) for s in chunk)
            concepts = _extract_top_concepts(chunk_text, global_counts, top_n=3)
            part_title = _synthesize_part_title(i, chunk_text, start_sec, end_sec, chapters, global_counts)

            notes = []
            step = max(1, len(chunk) // 3)
            for j in range(0, len(chunk), step):
                if len(notes) >= 3:
                    break
                seg_slice = _clean_text(" ".join(s["text"] for s in chunk[j : j + 3]))
                if len(seg_slice) > 150:
                    seg_slice = seg_slice[:147].rsplit(" ", 1)[0] + "..."
                ts = int(chunk[j]["start"])
                notes.append(
                    {
                        "timestamp": ts,
                        "label": format_timestamp(ts),
                        "text": seg_slice,
                    }
                )

            lessons.append(
                {
                    "id": f"l-{i+1}",
                    "type": "lesson",
                    "title": part_title,
                    "start_sec": start_sec,
                    "end_sec": end_sec,
                    "duration": f"{dur_min}m",
                    "summary": _synthesize_summary(chunk_text, part_title, concepts),
                    "notes": notes,
                    "quiz": _build_quiz_for_segment(part_title, concepts, start_sec),
                }
            )

    # Distribute lessons across target_modules and name each Module from its lessons
    modules = []
    per_mod = max(1, len(lessons) // target_modules)
    for m_idx in range(target_modules):
        start_i = m_idx * per_mod
        end_i = (m_idx + 1) * per_mod if m_idx < target_modules - 1 else len(lessons)
        mod_lessons = list(lessons[start_i:end_i])
        if not mod_lessons:
            continue

        mod_theme = mod_lessons[0]["title"].split("&")[0].strip()
        if len(mod_lessons) > 1:
            end_theme = mod_lessons[-1]["title"].split("&")[-1].strip()
            mod_title = f"{mod_theme} to {end_theme}" if mod_theme != end_theme else mod_theme
        else:
            mod_title = mod_theme

        if effective_break > 0 and m_idx < target_modules - 1:
            mod_lessons.append(
                {
                    "id": f"brk-{m_idx+1}",
                    "type": "break",
                    "title": f"☕ {effective_break}m Study Break",
                    "start_sec": mod_lessons[-1]["end_sec"],
                    "end_sec": mod_lessons[-1]["end_sec"],
                    "duration": f"{effective_break}m",
                    "summary": "Step away from the screen, hydrate, and let the concepts consolidate.",
                    "notes": [],
                    "quiz": [],
                }
            )
        modules.append(
            {
                "id": f"m-{m_idx+1}",
                "title": f"Module {m_idx+1}: {mod_title}",
                "lessons": mod_lessons,
            }
        )

    placement_test = []
    for idx, lesson in enumerate(lessons[:3]):
        placement_test.append(
            {
                "id": f"pt-{idx+1}",
                "question": f"Are you already comfortable with: {lesson['title']}?",
                "options": [
                    "Yes — I already know this well (skip lesson)",
                    "Somewhat — I'd like a quick review",
                    "No — teach me from scratch",
                ],
                "correct_index": 0,
                "unlocks_lesson_ids": [lesson["id"]],
                "explanation": f"If you already mastered {lesson['title']}, we'll mark it as skipped to save you time.",
            }
        )

    return {
        "id": course_id,
        "title": meta["title"],
        "channel": meta["channel"],
        "youtube_id": video_id,
        "thumbnail_url": meta["thumbnail_url"],
        "duration_label": format_timestamp(total_duration),
        "description": f"AI-structured interactive course generated from {meta['channel']}'s video. Includes topic-named lessons, timestamped notes, quizzes, and a personalized study schedule.",
        "modules": modules,
        "placement_test": placement_test,
        "progress": {
            "completed_lessons": [],
            "skipped_lessons": [],
            "quiz_scores": {},
            "placement_completed": False,
            "daily_minutes": 30,
        },
    }
