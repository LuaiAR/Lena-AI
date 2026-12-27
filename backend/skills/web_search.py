import re
from time import monotonic
from urllib.parse import urlsplit
from copy import deepcopy
import asyncio
from typing import Any, Dict, List, Optional

import httpx
from loguru import logger

from .base import BaseSkill, SkillResult, SkillResultStatus

try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None  # type: ignore

try:
    from ddgs import DDGS
except ImportError:
    try:
        from duckduckgo_search import DDGS  # older package name
    except ImportError:
        DDGS = None  # type: ignore

try:
    from ddgs.exceptions import TimeoutException as SearchTimeout
except ImportError:
    SearchTimeout = TimeoutError


class WebSearchSkill(BaseSkill):
    name = "web_search"
    description = "Search the live web and news for up-to-date facts, weather, prices, and articles"
    version = "0.1.0"

    def get_tools(self) -> List[Dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "search_web",
                    "description": (
                        "Search the internet for current information, news, weather, prices, or facts "
                        "not stored in local memory."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string", "description": "Search query keywords"},
                            "max_results": {"type": "integer", "default": 5},
                            "news_only": {
                                "type": "boolean",
                                "description": "Set true for breaking news or recent events",
                                "default": False,
                            },
                        },
                        "required": ["query"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "fetch_webpage",
                    "description": "Fetch and extract readable text from a specific URL.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "url": {"type": "string", "description": "Full https:// URL to read"},
                            "max_chars": {"type": "integer", "default": 12000},
                        },
                        "required": ["url"],
                    },
                },
            },
        ]

    async def execute(self, tool_name: str, arguments: Dict[str, Any]) -> SkillResult:
        return await asyncio.to_thread(self._execute, tool_name, arguments)

    def _execute(self, tool_name: str, arguments: Dict[str, Any]) -> SkillResult:
        if DDGS is None and tool_name == "search_web":
            return SkillResult(
                status=SkillResultStatus.ERROR,
                message="Web search package missing. Install: pip install ddgs beautifulsoup4",
            )
        if BeautifulSoup is None and tool_name == "fetch_webpage":
            return SkillResult(
                status=SkillResultStatus.ERROR,
                message="beautifulsoup4 is missing. Install: pip install beautifulsoup4",
            )

        try:
            if tool_name == "search_web":
                return self._search_web(
                    arguments["query"],
                    arguments.get("max_results", 5),
                    arguments.get("news_only", False),
                )
            elif tool_name == "fetch_webpage":
                return self._fetch_webpage(
                    arguments["url"],
                    arguments.get("max_chars", 12000),
                )
            return SkillResult(status=SkillResultStatus.ERROR, message=f"Unknown tool: {tool_name}")
        except httpx.HTTPError as exc:
            if tool_name == "fetch_webpage":
                return SkillResult(status=SkillResultStatus.ERROR,
                                   message=f"Page unavailable ({type(exc).__name__}).",
                                   data={"reason": "page_unavailable"})
            return SkillResult(status=SkillResultStatus.ERROR, message=f"Web search failed ({type(exc).__name__}).")
        except Exception as e:
            logger.exception(f"WebSearchSkill error in {tool_name}")
            return SkillResult(status=SkillResultStatus.ERROR, message=f"Web search failed: {e}")

    def _search_web(self, query: str, max_results: int = 5, news_only: bool = False) -> SkillResult:
        limit = max(1, min(max_results, 8))
        cache = self.__dict__.setdefault("_cache", {})
        key = query, limit, news_only
        if key in cache:
            stamp, saved = cache[key]
            if monotonic() - stamp < 300:
                return deepcopy(saved)
        results: List[Dict[str, str]] = []

        for attempt in range(2):
            try:
                with DDGS(timeout=5 if not attempt else 8) as ddgs:
                    search = ddgs.news if news_only else ddgs.text
                    raw = list(search(query, max_results=limit))
                if raw:
                    break
            except (SearchTimeout, httpx.TimeoutException, TimeoutError):
                if attempt:
                    raise
        for item in raw:
            results.append({
                "title": item.get("title", ""),
                "url": item.get("href") or item.get("url", ""),
                "snippet": item.get("body") or item.get("snippet", ""),
            })
        if not results:
            return SkillResult(status=SkillResultStatus.ERROR, message="Search returned no sources.")

        result = SkillResult(
            status=SkillResultStatus.SUCCESS,
            message=f"Found {len(results)} web results for '{query}'",
            data={"query": query, "results": results},
        )

        if len(cache) >= 128:
            cache.pop(next(iter(cache)), None)
        cache[key] = monotonic(), deepcopy(result)
        return result

    def _fetch_webpage(self, url: str, max_chars: int = 12000) -> SkillResult:
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("Only HTTP(S) URLs are allowed")
        max_chars = max(1, min(12000, max_chars))
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        with httpx.Client(timeout=15.0, follow_redirects=True, headers=headers) as client:
            resp = client.get(url)
            resp.raise_for_status()

        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "header", "noscript"]):
            tag.decompose()

        text = re.sub(r"\s+", " ", soup.get_text(separator=" ")).strip()
        return SkillResult(
            status=SkillResultStatus.SUCCESS,
            message=f"Fetched {url}",
            data={"url": url, "content": text[:max_chars]},
        )
