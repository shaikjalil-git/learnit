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
    candidate = raw if re.match(r"^https?://", raw, re.I) else f"https://{raw}"
    parsed = urlparse(candidate)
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
        start_name = _trim_label(re.sub(r"^\d+[\.\)\-\s]+", "", items[0]["title"]).strip(), 28)
        end_name = _trim_label(re.sub(r"^\d+[\.\)\-\s]+", "", items[-1]["title"]).strip(), 28)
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

    candidate = raw if re.match(r"^https?://", raw, re.I) else f"https://{raw}"
    parsed = urlparse(candidate)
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


def _parse_iso_duration(iso_str: str) -> int:
    """Parse ISO-8601 duration like 'PT4H26M52S' into seconds."""
    if not iso_str:
        return 0
    m = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso_str.strip())
    if not m:
        return 0
    h = int(m.group(1) or 0)
    mins = int(m.group(2) or 0)
    s = int(m.group(3) or 0)
    return h * 3600 + mins * 60 + s


def _clean_chapter_title(raw_title: str) -> str:
    """Normalize noisy chapter titles into crisp, readable lesson names."""
    if not raw_title:
        return ""
    title = raw_title.strip()
    # Strip timestamps mistakenly left at end
    title = re.sub(r"\s*[\(\[\{]?\b(?:\d{1,2}:)?\d{1,2}:\d{2}\b[\)\]\}]?\s*$", "", title)
    # Strip decorative bullets/dashes
    title = re.sub(r"^[-–—:|•*]+\s*", "", title).strip()
    # Strip leading numbering like "1.. ", "01. ", "1) ", "1 - "
    title = re.sub(r"^\d{1,3}\s*(?:\.{1,3}|\)|-|–|—|:)\s*", "", title).strip()
    # Strip leading "Chapter 1:" prefix when followed by real title
    title = re.sub(r"^(?:chapter|part|lesson|section|module)\s*\d+\s*[:\-–—\.]+\s*", "", title, flags=re.I).strip()
    # Strip stray footnote markers like "*(defaultProps" or trailing "*"
    title = re.sub(r"\s*\*+\(?.*$", "", title).strip()
    # Remove noisy pictographic emojis & zero-width joiners while keeping standard tech symbols like +, #, (), /
    title = re.sub(r"[\U00010000-\U0010FFFF\u2600-\u27BF\uFE0F\u200D\u200C]", "", title)
    # Collapse spaces
    title = re.sub(r"\s+", " ", title).strip(" -–—:|•,.")
    # Close or drop unbalanced opening parentheses
    if title.count("(") > title.count(")"):
        title = title.rsplit("(", 1)[0].strip(" -–—:|•,.")
    if title.count(")") > title.count("("):
        title = title.replace(")", "").strip()
    # Capitalize first letter if lowercase sentence start (preserve camelCase like useState)
    if title and title[0].islower() and (len(title) == 1 or not any(ch.isupper() for ch in title[1:6])):
        title = title[0].upper() + title[1:]
    return title[:70].strip()


def _parse_chapters_from_description(description: str) -> List[Dict[str, Any]]:
    """Extract timestamped chapters from a YouTube description.

    Handles formats like:
      0:00 Introduction
      ⌨️ (0:00:00) Introduction
      1:15:30 - Functions and Loops
      • 12:34 Data Types
    """
    if not description:
        return []
    chapters: List[Dict[str, Any]] = []
    seen_ts = set()
    line_pat = re.compile(
        r"^(?:[^\w\(\d]{0,6}\s*)?\(?((?:\d{1,2}:)?\d{1,2}:\d{2})\)?\s*[-–—:|•]?\s*(.+?)\s*$"
    )
    for raw_line in description.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m = line_pat.match(line)
        if not m:
            continue
        ts_str, raw_title = m.group(1), m.group(2)
        if "http://" in raw_title or "https://" in raw_title:
            continue
        start_sec = _parse_timestamp_str(ts_str)
        title = _clean_chapter_title(raw_title)
        if not title or len(title) < 2:
            continue
        if start_sec in seen_ts:
            continue
        seen_ts.add(start_sec)
        chapters.append({"title": title, "start_sec": start_sec})
    chapters.sort(key=lambda c: c["start_sec"])
    return chapters if len(chapters) >= 2 else []


def _extract_json_after_marker(html: str, marker: str) -> Optional[Dict[str, Any]]:
    """Safely extract a balanced JSON object following a JS variable assignment marker."""
    idx = html.find(marker)
    if idx < 0:
        return None
    start = html.find("{", idx + len(marker))
    if start < 0:
        return None
    depth = 0
    in_str = False
    escape = False
    for i in range(start, len(html)):
        ch = html[i]
        if in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(html[start : i + 1])
                    except Exception:
                        return None
    return None


_DANGLING_WORDS = {
    "a", "an", "the", "of", "in", "on", "to", "for", "with", "and", "or", "by", "from", "at", "as", "into", "vs",
}


def _trim_label(text: str, max_len: int = 30) -> str:
    """Trim text cleanly at a word boundary without dangling prepositions or broken parens."""
    cleaned = _clean_chapter_title(text)
    if not cleaned:
        cleaned = re.sub(r"\s+", " ", text).strip()
    was_truncated = len(cleaned) > max_len
    if was_truncated:
        cut = cleaned[:max_len].rsplit(" ", 1)[0].rstrip(" ,-–—:&/")
        cleaned = cut if len(cut) >= max_len // 2 else cleaned[:max_len].rstrip(" ,-–—:&/")
        words = cleaned.split()
        while len(words) > 1 and words[-1].lower().strip(".,:-–—") in _DANGLING_WORDS:
            words.pop()
        cleaned = " ".join(words).strip(" ,-–—:&/")
    if cleaned.count("(") > cleaned.count(")"):
        cleaned = cleaned.rsplit("(", 1)[0].strip()
    return cleaned


def _group_chapters_to_range(
    chapters: List[Dict[str, Any]],
    total_duration: int,
    max_parts: int,
) -> List[Dict[str, Any]]:
    """Group chapters into at most max_parts balanced segments strictly spanning 0..total_duration."""
    if not chapters or total_duration <= 0:
        return []
    # Filter strictly within video bounds and deduplicate
    valid = []
    seen = set()
    for ch in sorted(chapters, key=lambda c: c["start_sec"]):
        s = int(ch["start_sec"])
        if s < 0 or s >= total_duration - 5 or s in seen:
            continue
        t = _clean_chapter_title(ch["title"]) or ch["title"].strip()
        if not t:
            continue
        seen.add(s)
        valid.append({"title": t, "start_sec": s})

    if not valid:
        return []
    if valid[0]["start_sec"] > 60:
        valid.insert(0, {"title": "Introduction", "start_sec": 0})

    enriched = []
    for i, ch in enumerate(valid):
        start_s = ch["start_sec"]
        end_s = valid[i + 1]["start_sec"] if i + 1 < len(valid) else total_duration
        if end_s <= start_s:
            continue
        enriched.append({"title": ch["title"], "start_sec": start_s, "end_sec": min(end_s, total_duration)})

    if not enriched:
        return []

    # Check if any single chapter is massively lopsided (> 45 min AND > 2x avg) -> subdivide it
    avg_dur = total_duration / max(1, len(enriched))
    balanced = []
    for seg in enriched:
        seg_dur = seg["end_sec"] - seg["start_sec"]
        if seg_dur > 2700 and seg_dur > max(avg_dur * 2.2, 3600):
            slices = max(2, min(6, round(seg_dur / 1800)))
            step = seg_dur / slices
            for j in range(slices):
                s_j = int(round(seg["start_sec"] + j * step))
                e_j = int(round(seg["start_sec"] + (j + 1) * step)) if j < slices - 1 else seg["end_sec"]
                balanced.append(
                    {
                        "title": f"{_trim_label(seg['title'], 34)} (Part {j + 1})",
                        "start_sec": s_j,
                        "end_sec": e_j,
                    }
                )
        else:
            balanced.append(seg)

    if len(balanced) <= max_parts:
        return balanced

    # Group neighboring chapters to hit ~max_parts balanced by duration
    target_bucket = total_duration / max_parts
    grouped = []
    bucket: List[Dict[str, Any]] = []
    for idx, seg in enumerate(balanced):
        remaining_items = len(balanced) - idx
        remaining_slots = max_parts - len(grouped)
        bucket_dur = sum(x["end_sec"] - x["start_sec"] for x in bucket)
        seg_dur = seg["end_sec"] - seg["start_sec"]
        should_flush = bucket and (
            remaining_slots > 1
            and (bucket_dur + seg_dur > target_bucket * 1.15 or bucket_dur >= target_bucket * 0.85)
            and remaining_items >= remaining_slots
        )
        if should_flush:
            first_t = _trim_label(bucket[0]["title"], 28)
            last_t = _trim_label(bucket[-1]["title"], 28)
            title = first_t if len(bucket) == 1 or first_t.lower() == last_t.lower() else f"{first_t} → {last_t}"
            grouped.append({"title": title, "start_sec": bucket[0]["start_sec"], "end_sec": bucket[-1]["end_sec"]})
            bucket = []
        bucket.append(seg)
    if bucket:
        first_t = _trim_label(bucket[0]["title"], 28)
        last_t = _trim_label(bucket[-1]["title"], 28)
        title = first_t if len(bucket) == 1 or first_t.lower() == last_t.lower() else f"{first_t} → {last_t}"
        grouped.append({"title": title, "start_sec": bucket[0]["start_sec"], "end_sec": bucket[-1]["end_sec"]})
    return grouped


async def fetch_youtube_metadata(video_id: str) -> Dict[str, Any]:
    """Fetch title, channel, REAL duration_sec, and chapters without any API key."""
    title = f"YouTube Course ({video_id})"
    channel = "YouTube Creator"
    duration_sec = 0
    description = ""
    chapters: List[Dict[str, Any]] = []

    oembed_url = f"https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={video_id}&format=json"
    watch_url = f"https://www.youtube.com/watch?v={video_id}&hl=en"

    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
        try:
            resp = await client.get(oembed_url)
            if resp.status_code == 200:
                data = resp.json()
                title = data.get("title", title)
                channel = data.get("author_name", channel)
        except Exception:
            pass

        try:
            page = await client.get(
                watch_url,
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
                    "Accept-Language": "en-US,en;q=0.9",
                },
                cookies={"CONSENT": "YES+cb.20210328-17-p0.en+FX+417"},
            )
            if page.status_code == 200:
                html = page.text

                # 1. Extract player response for REAL lengthSeconds & description
                player_resp = _extract_json_after_marker(html, "var ytInitialPlayerResponse =")
                if player_resp:
                    vd = player_resp.get("videoDetails", {})
                    if vd.get("title") and title.startswith("YouTube Course ("):
                        title = vd["title"]
                    if vd.get("author") and channel == "YouTube Creator":
                        channel = vd["author"]
                    if vd.get("lengthSeconds"):
                        try:
                            duration_sec = max(duration_sec, int(vd["lengthSeconds"]))
                        except (TypeError, ValueError):
                            pass
                    if vd.get("shortDescription"):
                        description = vd["shortDescription"]
                    micro = player_resp.get("microformat", {}).get("playerMicroformatRenderer", {})
                    if not duration_sec and micro.get("lengthSeconds"):
                        try:
                            duration_sec = max(duration_sec, int(micro["lengthSeconds"]))
                        except (TypeError, ValueError):
                            pass
                    if not description and micro.get("description", {}).get("simpleText"):
                        description = micro["description"]["simpleText"]

                # 2. Regex fallbacks for REAL duration_sec
                if not duration_sec:
                    m_len = re.search(r'"lengthSeconds":"(\d+)"', html)
                    if m_len:
                        duration_sec = int(m_len.group(1))
                if not duration_sec:
                    m_ms = re.search(r'"approxDurationMs":"(\d+)"', html)
                    if m_ms:
                        duration_sec = int(m_ms.group(1)) // 1000
                if not duration_sec:
                    m_iso = re.search(r'itemprop="duration"\s+content="(PT[^"]+)"', html)
                    if m_iso:
                        duration_sec = _parse_iso_duration(m_iso.group(1))

                # 3. Extract chapterRenderer objects from ytInitialData
                renderer_chapters: List[Dict[str, Any]] = []
                chap_seen = set()
                initial_data = _extract_json_after_marker(html, "var ytInitialData =")
                if initial_data:
                    for node in _walk_json(initial_data):
                        if "chapterRenderer" in node:
                            cr = node["chapterRenderer"]
                            t_obj = cr.get("title", {})
                            c_title = t_obj.get("simpleText") or (
                                t_obj.get("runs", [{}])[0].get("text", "") if t_obj.get("runs") else ""
                            )
                            ms_val = cr.get("timeRangeStartMillis")
                            if c_title and ms_val is not None:
                                start_s = int(ms_val) // 1000
                                clean_t = _clean_chapter_title(c_title)
                                if clean_t and start_s not in chap_seen:
                                    if not duration_sec or start_s < duration_sec - 5:
                                        chap_seen.add(start_s)
                                        renderer_chapters.append({"title": clean_t, "start_sec": start_s})
                renderer_chapters.sort(key=lambda c: c["start_sec"])

                # 4. Also parse timestamped chapters from description & pick whichever covers MORE of the video
                desc_chapters = [
                    c for c in _parse_chapters_from_description(description)
                    if not duration_sec or c["start_sec"] < duration_sec - 5
                ]

                def _coverage(ch_list: List[Dict[str, Any]]) -> float:
                    if len(ch_list) < 2:
                        return 0.0
                    span = ch_list[-1]["start_sec"] - ch_list[0]["start_sec"]
                    return float(span)

                if _coverage(desc_chapters) > _coverage(renderer_chapters) * 1.2:
                    chapters = desc_chapters
                elif len(renderer_chapters) >= 2:
                    chapters = renderer_chapters
                else:
                    chapters = desc_chapters

                if not duration_sec and chapters:
                    duration_sec = chapters[-1]["start_sec"] + 300
        except Exception:
            pass

    return {
        "title": title,
        "channel": channel,
        "thumbnail_url": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        "duration_sec": duration_sec,
        "description": description,
        "chapters": chapters,
    }


def fetch_transcript(video_id: str) -> List[Dict[str, Any]]:
    """Fetch full transcript segments [{text, start, duration}] with language fallbacks."""
    try:
        api = YouTubeTranscriptApi()
        if hasattr(api, "fetch"):
            try:
                fetched = api.fetch(video_id, languages=["en", "en-US", "en-GB"])
            except Exception:
                # Fallback to any available transcript language (manual or auto-generated)
                t_list = api.list(video_id)
                first = next(iter(t_list), None)
                if first is None:
                    return []
                fetched = first.fetch()
            return [
                {"text": item.text, "start": float(item.start), "duration": float(item.duration)}
                for item in fetched
            ]
        raw = YouTubeTranscriptApi.get_transcript(video_id, languages=["en", "en-US", "en-GB"])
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


def _build_notes_from_transcript_slice(slice_segs: List[Dict[str, Any]], fallback_title: str, start_sec: int) -> List[Dict[str, Any]]:
    if not slice_segs:
        return [
            {
                "timestamp": start_sec,
                "label": format_timestamp(start_sec),
                "text": f"Key concepts for '{fallback_title}' — pause and capture takeaways in your scratchpad.",
            }
        ]
    notes = []
    step = max(1, len(slice_segs) // 3)
    for j in range(0, len(slice_segs), step):
        if len(notes) >= 3:
            break
        seg_slice = _clean_text(" ".join(s["text"] for s in slice_segs[j : j + 3]))
        if len(seg_slice) > 155:
            seg_slice = seg_slice[:152].rsplit(" ", 1)[0] + "..."
        ts = int(slice_segs[j]["start"])
        notes.append({"timestamp": ts, "label": format_timestamp(ts), "text": seg_slice})
    return notes


def _auto_module_count(lesson_count: int) -> int:
    if lesson_count <= 4:
        return 2
    if lesson_count <= 8:
        return 3
    if lesson_count <= 14:
        return 4
    return 5


def _auto_part_count(total_duration: int) -> int:
    """Target ~12-18 min parts scaling smoothly up to 16 parts for long 4h+ courses."""
    if total_duration <= 1200:
        return 3
    if total_duration <= 3600:
        return max(3, min(6, round(total_duration / 720)))
    if total_duration <= 10800:
        return max(6, min(12, round(total_duration / 900)))
    return max(10, min(16, round(total_duration / 1200)))


def build_course_from_transcript(
    video_id: str,
    meta: Dict[str, Any],
    transcript: List[Dict[str, Any]],
    num_modules: Optional[int] = None,
    num_parts: Optional[int] = None,
    break_minutes: Optional[int] = None,
) -> Dict[str, Any]:
    """Read real duration, chapters, and full transcript to produce accurate, full-length course paths."""
    course_id = f"yt-{video_id}-{uuid.uuid4().hex[:6]}"
    chapters: List[Dict[str, Any]] = meta.get("chapters", [])
    meta_duration = int(meta.get("duration_sec") or 0)
    transcript_end = int(transcript[-1]["start"] + transcript[-1]["duration"]) if transcript else 0
    # Trust real YouTube video duration when known; never artificially inflate with chapter_end + 300!
    if meta_duration > 0:
        total_duration = meta_duration
    elif transcript_end > 0:
        total_duration = transcript_end
    elif chapters:
        total_duration = chapters[-1]["start_sec"] + 300
    else:
        total_duration = 1800

    # Strictly filter chapters inside 0..total_duration
    chapters = [
        {"title": _clean_chapter_title(c["title"]) or c["title"], "start_sec": int(c["start_sec"])}
        for c in chapters
        if 0 <= int(c["start_sec"]) < total_duration - 5
    ]

    is_auto = num_modules is None and num_parts is None
    lessons: List[Dict[str, Any]] = []

    if transcript:
        # Global concept frequency across the ENTIRE video for topic naming
        whole_video_tokens = re.findall(
            r"\b[a-zA-Z][a-zA-Z0-9+#]{2,}\b",
            " ".join(_clean_text(s["text"]) for s in transcript).lower(),
        )
        global_counts = Counter(t for t in whole_video_tokens if t not in STOPWORDS)

        if is_auto and len(chapters) >= 3:
            # ALWAYS leverage real chapters (even 20-100 chapters!) grouped cleanly into <= 16 balanced parts
            chapter_spans = _group_chapters_to_range(chapters, total_duration, max_parts=16)
            for i, span in enumerate(chapter_spans):
                s_sec, e_sec = span["start_sec"], span["end_sec"]
                dur_min = max(1, round((e_sec - s_sec) / 60))
                slice_segs = [s for s in transcript if s_sec <= s["start"] < e_sec]
                chunk_text = " ".join(_clean_text(s["text"]) for s in slice_segs)
                concepts = _extract_top_concepts(chunk_text, global_counts, top_n=3) if chunk_text else [span["title"]]
                lessons.append(
                    {
                        "id": f"l-{i+1}",
                        "type": "lesson",
                        "title": span["title"],
                        "start_sec": s_sec,
                        "end_sec": e_sec,
                        "duration": f"{dur_min}m",
                        "summary": _synthesize_summary(chunk_text, span["title"], concepts)
                        if chunk_text
                        else f"Deep dive into {span['title']} ({format_timestamp(s_sec)} – {format_timestamp(e_sec)}).",
                        "notes": _build_notes_from_transcript_slice(slice_segs, span["title"], s_sec),
                        "quiz": _build_quiz_for_segment(span["title"], concepts, s_sec),
                    }
                )
        else:
            count = max(2, min(16, num_parts)) if num_parts else _auto_part_count(total_duration)
            step_sec = total_duration / count
            for i in range(count):
                s_sec = int(round(i * step_sec))
                e_sec = int(round((i + 1) * step_sec)) if i < count - 1 else total_duration
                dur_min = max(1, round((e_sec - s_sec) / 60))
                slice_segs = [s for s in transcript if s_sec <= s["start"] < e_sec]
                chunk_text = " ".join(_clean_text(s["text"]) for s in slice_segs)
                concepts = _extract_top_concepts(chunk_text, global_counts, top_n=3) if chunk_text else []
                part_title = _synthesize_part_title(i, chunk_text, s_sec, e_sec, chapters, global_counts)
                lessons.append(
                    {
                        "id": f"l-{i+1}",
                        "type": "lesson",
                        "title": part_title,
                        "start_sec": s_sec,
                        "end_sec": e_sec,
                        "duration": f"{dur_min}m",
                        "summary": _synthesize_summary(chunk_text, part_title, concepts)
                        if chunk_text
                        else f"Focused walkthrough on {part_title} ({format_timestamp(s_sec)} – {format_timestamp(e_sec)}).",
                        "notes": _build_notes_from_transcript_slice(slice_segs, part_title, s_sec),
                        "quiz": _build_quiz_for_segment(part_title, concepts, s_sec),
                    }
                )
    elif len(chapters) >= 2:
        # No transcript (e.g. cloud IP blocked captions), BUT we have REAL chapters & duration!
        max_p = max(2, min(16, num_parts)) if num_parts else 16
        chapter_spans = _group_chapters_to_range(chapters, total_duration, max_parts=max_p)
        if num_parts and len(chapters) < num_parts:
            # Slice full duration evenly, labeling each window by nearest/overlapping chapter
            step_sec = total_duration / num_parts
            chapter_spans = []
            for i in range(num_parts):
                s_sec = int(round(i * step_sec))
                e_sec = int(round((i + 1) * step_sec)) if i < num_parts - 1 else total_duration
                active_ch = [c["title"] for c in chapters if c["start_sec"] <= s_sec]
                t_label = active_ch[-1] if active_ch else f"Section {i + 1}"
                chapter_spans.append({"title": t_label, "start_sec": s_sec, "end_sec": e_sec})

        for i, span in enumerate(chapter_spans):
            s_sec, e_sec = span["start_sec"], span["end_sec"]
            dur_min = max(1, round((e_sec - s_sec) / 60))
            lessons.append(
                {
                    "id": f"l-{i+1}",
                    "type": "lesson",
                    "title": span["title"],
                    "start_sec": s_sec,
                    "end_sec": e_sec,
                    "duration": f"{dur_min}m",
                    "summary": f"Covers {span['title']} from {format_timestamp(s_sec)} to {format_timestamp(e_sec)} ({dur_min} min).",
                    "notes": [
                        {
                            "timestamp": s_sec,
                            "label": format_timestamp(s_sec),
                            "text": f"Section starts here: {span['title']} — focus on core definitions and examples.",
                        },
                        {
                            "timestamp": s_sec + max(60, (e_sec - s_sec) // 2),
                            "label": format_timestamp(s_sec + max(60, (e_sec - s_sec) // 2)),
                            "text": f"Midpoint checkpoint for {span['title']} — pause and test what you just learned.",
                        },
                    ],
                    "quiz": _build_quiz_for_segment(span["title"], [span["title"]], s_sec),
                }
            )
    else:
        # Neither transcript nor chapters available: STILL use REAL total_duration!
        count = max(2, min(16, num_parts)) if num_parts else _auto_part_count(total_duration)
        step_sec = total_duration / count
        for i in range(count):
            s_sec = int(round(i * step_sec))
            e_sec = int(round((i + 1) * step_sec)) if i < count - 1 else total_duration
            dur_min = max(1, round((e_sec - s_sec) / 60))
            label = f"Part {i + 1}: {format_timestamp(s_sec)} – {format_timestamp(e_sec)}"
            lessons.append(
                {
                    "id": f"l-{i+1}",
                    "type": "lesson",
                    "title": label,
                    "start_sec": s_sec,
                    "end_sec": e_sec,
                    "duration": f"{dur_min}m",
                    "summary": f"Covers minutes {format_timestamp(s_sec)} to {format_timestamp(e_sec)} ({dur_min} min) of {meta['title']}.",
                    "notes": [
                        {
                            "timestamp": s_sec,
                            "label": format_timestamp(s_sec),
                            "text": f"Watch segment {i + 1} ({format_timestamp(s_sec)} – {format_timestamp(e_sec)}) and jot down key concepts.",
                        }
                    ],
                    "quiz": _build_quiz_for_segment(label, [meta["title"]], s_sec),
                }
            )

    target_modules = min(
        len(lessons),
        max(1, min(8, num_modules)) if num_modules else _auto_module_count(len(lessons)),
    )
    effective_break = (
        5 if (is_auto and break_minutes is None and total_duration >= 1500) else (break_minutes or 0)
    )

    # Distribute lessons EVENLY across target_modules (e.g. 10 into 4 -> [3, 3, 2, 2], NOT [2, 2, 2, 4])
    modules = []
    base, extra = divmod(len(lessons), max(1, target_modules))
    cursor = 0
    for m_idx in range(target_modules):
        take = base + (1 if m_idx < extra else 0)
        mod_lessons = list(lessons[cursor : cursor + take])
        cursor += take
        if not mod_lessons:
            continue

        mod_theme = _trim_label(re.split(r"\s*(?:→|&)\s*", mod_lessons[0]["title"])[0], 24)
        if len(mod_lessons) > 1:
            end_theme = _trim_label(re.split(r"\s*(?:→|&)\s*", mod_lessons[-1]["title"])[-1], 24)
            mod_title = f"{mod_theme} → {end_theme}" if mod_theme.lower() != end_theme.lower() else mod_theme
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
