"""Best-effort retrieval of public YouTube captions for local summarization."""

from __future__ import annotations

import asyncio
import re
from urllib.parse import parse_qs, urlsplit

from alice.web_search import web_search as execute_web_search

VIDEO_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{11}$")
LANGUAGE_PATTERN = re.compile(r"^[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8})?$")
DEFAULT_LANGUAGES = ("es", "en")
MAX_TRANSCRIPT_CHARS = 20_000
ALLOWED_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}


def extract_youtube_video_id(url: str) -> str:
    """Accept a direct YouTube video URL or an 11-character video ID."""
    value = url.strip()
    if VIDEO_ID_PATTERN.fullmatch(value):
        return value
    parsed = urlsplit(value)
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme not in {"http", "https"} or host not in ALLOWED_HOSTS:
        raise ValueError("Provide a direct public YouTube video URL.")
    if parsed.username or parsed.password:
        raise ValueError("YouTube URLs containing credentials are not allowed.")

    parts = [part for part in parsed.path.split("/") if part]
    video_id = ""
    if host == "youtu.be":
        video_id = parts[0] if parts else ""
    elif parsed.path.rstrip("/") == "/watch":
        video_id = (parse_qs(parsed.query).get("v") or [""])[0]
    elif len(parts) >= 2 and parts[0].lower() in {"embed", "shorts", "live", "v"}:
        video_id = parts[1]
    if not VIDEO_ID_PATTERN.fullmatch(video_id):
        raise ValueError("The URL does not contain a valid YouTube video ID.")
    return video_id


def _format_timestamp(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _fetch_transcript_sync(
    video_id: str, languages: list[str], max_chars: int
) -> dict:
    try:
        from requests import Session
        from youtube_transcript_api import YouTubeTranscriptApi
    except ImportError:
        return {
            "success": False,
            "status": "dependency_missing",
            "message": "YouTube transcript support is not installed. Install Alice's optional youtube extra.",
        }

    class _TimeoutSession(Session):
        def request(self, method: str, url: str, **kwargs):
            if kwargs.get("timeout") is None:
                kwargs["timeout"] = (5, 15)
            return super().request(method, url, **kwargs)

    try:
        api = YouTubeTranscriptApi(http_client=_TimeoutSession())
        fetched = api.fetch(video_id, languages=languages)
        lines: list[str] = []
        chars = 0
        duration = 0.0
        truncated = False
        for snippet in fetched:
            text = re.sub(r"\s+", " ", str(snippet.text)).strip()
            if not text:
                continue
            line = f"[{_format_timestamp(snippet.start)}] {text}"
            remaining = max_chars - chars
            if len(line) > remaining:
                if remaining > 24:
                    lines.append(line[:remaining - 1] + "…")
                    chars = max_chars
                truncated = True
                break
            lines.append(line)
            chars += len(line) + 1
            duration = max(
                duration,
                float(snippet.start) + float(getattr(snippet, "duration", 0.0)),
            )
        transcript_text = "\n".join(lines).strip()
        if not transcript_text:
            return {
                "success": False,
                "status": "empty_transcript",
                "video_id": video_id,
                "message": "YouTube returned no readable transcript text.",
            }
        return {
            "success": True,
            "status": "success",
            "video_id": video_id,
            "url": f"https://www.youtube.com/watch?v={video_id}",
            "language": str(getattr(fetched, "language", "")),
            "language_code": str(getattr(fetched, "language_code", "")),
            "is_generated": bool(getattr(fetched, "is_generated", False)),
            "transcript_coverage_seconds": round(duration, 2),
            "segment_count": len(lines),
            "transcript": transcript_text,
            "transcript_chars": len(transcript_text),
            "truncated": truncated,
        }
    except Exception as error:
        error_name = type(error).__name__
        known_errors = {
            "NoTranscriptFound": (
                "no_transcript",
                "No transcript was found in the requested languages.",
            ),
            "TranscriptsDisabled": (
                "transcripts_disabled",
                "This video does not make its transcripts available.",
            ),
            "VideoUnavailable": (
                "video_unavailable",
                "The video is private, deleted, unavailable, or cannot be accessed.",
            ),
            "RequestBlocked": (
                "request_blocked",
                "YouTube blocked the transcript request from this server.",
            ),
            "IpBlocked": (
                "ip_blocked",
                "YouTube blocked this server's IP address. Try again later; no proxy is configured.",
            ),
            "AgeRestricted": (
                "age_restricted",
                "The video is age-restricted and its transcript could not be accessed.",
            ),
            "PoTokenRequired": (
                "po_token_required",
                "YouTube requires an additional playback token; this integration cannot access the transcript.",
            ),
        }
        status, message = known_errors.get(
            error_name,
            ("retrieval_error", f"Transcript retrieval failed ({error_name})."),
        )
        return {
            "success": False,
            "status": status,
            "video_id": video_id,
            "message": message,
        }


async def read_youtube_transcript(
    url: str,
    languages: list[str] | None = None,
    max_chars: int = 16_000,
) -> dict:
    """Retrieve public captions; Alice's local model performs the summarization."""
    if (
        not isinstance(max_chars, int)
        or isinstance(max_chars, bool)
        or not 1000 <= max_chars <= MAX_TRANSCRIPT_CHARS
    ):
        return {
            "success": False,
            "status": "invalid_input",
            "message": f"max_chars must be between 1000 and {MAX_TRANSCRIPT_CHARS}.",
        }
    if languages is None:
        preferred = list(DEFAULT_LANGUAGES)
    elif isinstance(languages, (list, tuple)) and len(languages) <= 5:
        preferred = list(languages)
    else:
        return {
            "success": False,
            "status": "invalid_input",
            "message": "languages must contain 1–5 valid language codes, such as es or en.",
        }
    if (
        not 1 <= len(preferred) <= 5
        or any(
            not isinstance(code, str) or not LANGUAGE_PATTERN.fullmatch(code)
            for code in preferred
        )
    ):
        return {
            "success": False,
            "status": "invalid_input",
            "message": "languages must contain 1–5 valid language codes, such as es or en.",
        }
    try:
        video_id = extract_youtube_video_id(url)
    except (AttributeError, ValueError):
        return {
            "success": False,
            "status": "invalid_url",
            "message": "Provide a valid direct YouTube video URL or video ID.",
        }
    return await asyncio.to_thread(
        _fetch_transcript_sync, video_id, preferred, max_chars
    )


async def search_youtube_videos(query: str, max_results: int = 5) -> dict:
    """Find public YouTube videos through Alice's configured web search provider."""
    if not isinstance(query, str) or not query.strip() or len(query.strip()) > 500:
        return {
            "success": False,
            "status": "invalid_input",
            "message": "query must contain between 1 and 500 characters.",
        }
    if (
        not isinstance(max_results, int)
        or isinstance(max_results, bool)
        or not 1 <= max_results <= 10
    ):
        return {
            "success": False,
            "status": "invalid_input",
            "message": "max_results must be between 1 and 10.",
        }

    search = await execute_web_search(
        f"site:youtube.com/watch {query.strip()}",
        max_results=min(max_results * 3, 10),
    )
    if not search.get("success"):
        return {
            "success": False,
            "status": "search_failed",
            "engine": search.get("engine"),
            "message": search.get("message", "YouTube video search failed."),
        }

    content = str(search.get("content") or "")
    blocks = re.split(r"\\n\\s*---\\s*\\n", content)
    results: list[dict[str, str]] = []
    seen: set[str] = set()
    for block in blocks:
        title_match = re.search(r"^###\\s+(.+)$", block, re.MULTILINE)
        url_match = re.search(r"^Source:\\s+(https?://\\S+)", block, re.MULTILINE)
        summary_match = re.search(r"^Summary:\\s*(.*)$", block, re.MULTILINE)
        if not title_match or not url_match:
            continue
        url = url_match.group(1).rstrip(".,;)")
        try:
            video_id = extract_youtube_video_id(url)
        except (AttributeError, ValueError):
            continue
        if video_id in seen:
            continue
        seen.add(video_id)
        results.append({
            "video_id": video_id,
            "title": title_match.group(1).strip()[:300],
            "url": f"https://www.youtube.com/watch?v={video_id}",
            "summary": summary_match.group(1).strip()[:1000] if summary_match else "",
        })
        if len(results) >= max_results:
            break

    return {
        "success": True,
        "status": "success",
        "engine": search.get("engine", "unknown"),
        "count": len(results),
        "query": query.strip(),
        "results": results,
        "message": "" if results else "No YouTube video results were found in the web search results.",
    }


__all__ = ["extract_youtube_video_id", "read_youtube_transcript", "search_youtube_videos"]
