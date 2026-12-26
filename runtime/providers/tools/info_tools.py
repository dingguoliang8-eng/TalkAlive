"""Zero-dependency built-in information tools: web_search, get_weather, and get_news."""

from __future__ import annotations

import html
import logging
import os
import re
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from runtime.providers.base import (
    BLOCKED_METADATA_HOSTS,
    URLValidationError,
    is_disallowed_ip,
    should_trust_env,
    try_parse_ip_literal,
    validate_safe_http_url,
)

logger = logging.getLogger(__name__)

_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
_WHITESPACE_RE = re.compile(r"\s+")
_TAG_RE = re.compile(r"<[^>]+>")
_XML_UNSAFE_RE = re.compile(r"<!\s*(DOCTYPE|ENTITY)\b", re.IGNORECASE)

_CHINANEWS_FEEDS: dict[str, str] = {
    "general": "https://www.chinanews.com.cn/rss/scroll-news.xml",
    "society": "https://www.chinanews.com.cn/rss/society.xml",
    "finance": "https://www.chinanews.com.cn/rss/finance.xml",
    "tech": "https://www.chinanews.com.cn/rss/it.xml",
    "world": "https://www.chinanews.com.cn/rss/world.xml",
    "sports": "https://www.chinanews.com.cn/rss/sports.xml",
}

_NEWS_FALLBACK_FEEDS: dict[str, tuple[str, str]] = {
    "tech": ("IT之家", "https://www.ithome.com/rss/"),
}

_NEWS_QUERY_RE = re.compile(
    r"(今天|今日|最新|新闻|动态|热点|快讯|头条|刚刚|近期|发布|消息|日报|周报|本周|昨天|昨晚|"
    r"\btoday\b|\blatest\b|\bnews\b|\bbreaking\b|\brecent\b|\bheadline|\bupdates?\b)",
    re.IGNORECASE,
)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")

_WMO_CODES_ZH: dict[int, str] = {
    0: "晴",
    1: "大部晴朗",
    2: "多云",
    3: "阴",
    45: "雾",
    48: "冻雾",
    51: "毛毛雨",
    53: "小毛毛雨",
    55: "浓毛毛雨",
    56: "冻毛毛雨",
    57: "强冻毛毛雨",
    61: "小雨",
    63: "中雨",
    65: "大雨",
    66: "小冻雨",
    67: "强冻雨",
    71: "小雪",
    73: "中雪",
    75: "大雪",
    77: "米雪",
    80: "小阵雨",
    81: "中阵雨",
    82: "强阵雨",
    85: "小阵雪",
    86: "强阵雪",
    95: "雷阵雨",
    96: "雷阵雨伴小冰雹",
    99: "雷阵雨伴大冰雹",
}

_WMO_CODES_EN: dict[int, str] = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Depositing rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    56: "Light freezing drizzle",
    57: "Dense freezing drizzle",
    61: "Slight rain",
    63: "Moderate rain",
    65: "Heavy rain",
    66: "Light freezing rain",
    67: "Heavy freezing rain",
    71: "Slight snow",
    73: "Moderate snow",
    75: "Heavy snow",
    77: "Snow grains",
    80: "Slight rain showers",
    81: "Moderate rain showers",
    82: "Violent rain showers",
    85: "Slight snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with slight hail",
    99: "Thunderstorm with heavy hail",
}

WEATHER_FAILURE_CACHE_TTL_S = 60.0
LOCAL_CITY_CACHE_TTL_S = 3600.0
_AUTO_LOCATION_MARKERS = {"auto", "local", "here", "current", "本地", "当前", "当前城市", "本机"}


def _normalize_city_name(raw: Any) -> str:
    city = _clean_text(raw)
    if len(city) > 2 and city.endswith(("市", "省")):
        city = city[:-1]
    return city


async def resolve_local_city(
    *,
    timeout_s: float = 3.0,
    http_transport: httpx.AsyncBaseTransport | None = None,
    cache: dict[str, tuple[float, str]] | None = None,
    clock: Callable[[], float] | None = None,
) -> str:
    """Resolve current city via TALKALIVE_DEFAULT_CITY or keyless IP lookup (zero extra deps)."""
    env_city = _normalize_city_name(os.environ.get("TALKALIVE_DEFAULT_CITY", ""))
    if env_city:
        return env_city

    now_fn = clock or time.monotonic
    if cache is not None and "city" in cache:
        expires_at, cached_city = cache["city"]
        if now_fn() < expires_at:
            return cached_city
        cache.pop("city", None)

    eff_timeout = min(4.0, max(1.0, float(timeout_s or 3.0)))
    city = ""
    async with httpx.AsyncClient(
        timeout=eff_timeout,
        transport=http_transport,
        follow_redirects=False,
        trust_env=False,
        headers={"User-Agent": _USER_AGENT},
    ) as client:
        # 1. pconline (fast domestic exit IP lookup, avoids overseas proxy mislocation)
        try:
            resp = await client.get("https://whois.pconline.com.cn/ipJson.jsp", params={"json": "true"})
            if resp.status_code == 200:
                data = resp.json()
                city = _normalize_city_name(data.get("city") or data.get("pro") or "")
        except Exception:
            city = ""

        # 2. ipip.net fallback (domestic exit IP)
        if not city:
            try:
                resp = await client.get("https://myip.ipip.net/json")
                if resp.status_code == 200:
                    loc = ((resp.json() or {}).get("data") or {}).get("location") or []
                    if isinstance(loc, list):
                        raw_city = loc[2] if len(loc) > 2 and loc[2] else (loc[1] if len(loc) > 1 else "")
                        city = _normalize_city_name(raw_city)
            except Exception:
                city = ""

    # 3. ipwho.is fallback (for overseas networks)
    if not city:
        ipwho_url = "https://ipwho.is/"
        try:
            async with httpx.AsyncClient(
                timeout=eff_timeout,
                transport=http_transport,
                follow_redirects=False,
                trust_env=should_trust_env(ipwho_url),
                headers={"User-Agent": _USER_AGENT},
            ) as client:
                resp = await client.get(ipwho_url)
                if resp.status_code == 200:
                    data = resp.json()
                    if data.get("success") is not False:
                        city = _normalize_city_name(data.get("city") or data.get("region") or "")
        except Exception:
            city = ""

    if cache is not None:
        ttl = LOCAL_CITY_CACHE_TTL_S if city else WEATHER_FAILURE_CACHE_TTL_S
        cache["city"] = (now_fn() + ttl, city)
    return city


def _clean_text(raw: Any) -> str:
    if raw is None:
        return ""
    text = html.unescape(str(raw))
    text = _TAG_RE.sub(" ", text)
    text = html.unescape(text)
    return _WHITESPACE_RE.sub(" ", text).strip()


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    if limit <= 1:
        return text[:limit]
    return text[: limit - 1].rstrip() + "…"


def _clamp_int(raw: Any, default: int, lo: int, hi: int) -> int:
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, val))


def _resolve_tz(tz_name: str) -> ZoneInfo | timezone:
    try:
        return ZoneInfo(tz_name.strip() or "Asia/Shanghai")
    except (ZoneInfoNotFoundError, ValueError):
        return timezone.utc


def _unwrap_ddg_url(href: str) -> str:
    raw = (href or "").strip()
    if raw.startswith("//"):
        raw = "https:" + raw
    parsed = urlparse(raw)
    if "duckduckgo.com" in (parsed.hostname or "") and parsed.path.startswith("/l/"):
        qs = parse_qs(parsed.query)
        target = qs.get("uddg", [""])[0]
        if target:
            return unquote(target)
    return raw


class _DDGResultParser(HTMLParser):
    """Extract title, href, and snippet from DuckDuckGo HTML or Lite pages."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[dict[str, str]] = []
        self._in_title_link = False
        self._in_snippet = False
        self._current_title: list[str] = []
        self._current_href = ""
        self._current_snippet: list[str] = []
        self._pending: dict[str, str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        cls = set(attr_map.get("class", "").split())
        if tag == "a" and ("result__a" in cls or "result-link" in cls):
            self._in_title_link = True
            self._current_title = []
            self._current_href = _unwrap_ddg_url(attr_map.get("href", ""))
        elif tag in {"a", "div", "span", "td"} and ("result__snippet" in cls or "result-snippet" in cls):
            self._in_snippet = True
            self._current_snippet = []

    def handle_data(self, data: str) -> None:
        if self._in_title_link:
            self._current_title.append(data)
        elif self._in_snippet:
            self._current_snippet.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._in_title_link:
            self._in_title_link = False
            title = _clean_text("".join(self._current_title))
            href = self._current_href
            if title and href.startswith(("http://", "https://")):
                self._pending = {"title": title, "url": href, "snippet": ""}
                self.results.append(self._pending)
        elif tag in {"a", "div", "span", "td"} and self._in_snippet:
            self._in_snippet = False
            snippet = _clean_text("".join(self._current_snippet))
            if self._pending is not None and snippet and not self._pending.get("snippet"):
                self._pending["snippet"] = snippet
                self._pending = None


def _looks_like_ddg_challenge(status_code: int, text: str) -> bool:
    if status_code in {202, 403, 429}:
        return True
    low = (text or "").lower()
    return "anomaly-modal" in low or "bots use duckduckgo" in low or "cc=botnet" in low


def _format_search_results(query: str, provider_label: str, items: list[dict[str, str]], limit: int = 2000) -> str:
    if not items:
        return f"未找到与「{query}」相关的搜索结果。"
    lines = [f"搜索「{query}」（来源：{provider_label}）："]
    for idx, item in enumerate(items, start=1):
        title = _truncate(_clean_text(item.get("title")), 100) or "无标题"
        url = str(item.get("url") or "").strip()
        snippet = _truncate(_clean_text(item.get("snippet")), 240)
        part = f"{idx}. {title}"
        if snippet:
            part += f"\n   {snippet}"
        if url:
            part += f"\n   链接：{url}"
        candidate = "\n".join(lines + [part])
        if len(candidate) > limit:
            remaining = limit - len("\n".join(lines)) - 1
            if remaining > 30:
                lines.append(_truncate(part, remaining))
            break
        lines.append(part)
    return _truncate("\n".join(lines), limit)


def validate_qweather_host(
    raw_host: str,
    *,
    resolve_host: Callable[[str], list[str]] | None = None,
    check_dns: bool = True,
) -> str:
    """Validate a QWeather dedicated API host (bare hostname, public HTTPS only)."""
    host = str(raw_host or "").strip().lower().rstrip(".")
    if not host:
        raise URLValidationError("weather_api_host is required for qweather.", code="invalid_config")
    if any(ch in host for ch in ("://", "/", "?", "#", "@", " ", "\t", "\n")):
        raise URLValidationError(
            "weather_api_host must be a bare hostname (e.g. abc.qweatherapi.com) without scheme or path.",
            code="invalid_config",
        )
    if host in BLOCKED_METADATA_HOSTS or host == "localhost" or host.endswith(".localhost"):
        raise URLValidationError("weather_api_host cannot point to loopback or metadata hosts.", code="ssrf_blocked")
    ip = try_parse_ip_literal(host)
    if ip is not None:
        if is_disallowed_ip(ip) or ip.is_private or ip.is_loopback:
            raise URLValidationError("weather_api_host cannot be a private, loopback, or restricted IP.", code="ssrf_blocked")
    if check_dns:
        validate_safe_http_url(
            f"https://{host}",
            label="weather_api_host",
            allow_private_hosts=False,
            resolve_host=resolve_host,
        )
    return host


def _is_news_like_query(query: str) -> bool:
    return bool(_NEWS_QUERY_RE.search(query or ""))


def _parse_search_rss_items(
    xml_text: str,
    *,
    limit: int,
    tz_name: str = "Asia/Shanghai",
    source_is_gnews: bool = False,
) -> list[dict[str, str]]:
    if not xml_text or "<item" not in xml_text.lower() and "<entry" not in xml_text.lower():
        return []
    if _XML_UNSAFE_RE.search(xml_text):
        return []
    try:
        root = ET.fromstring(xml_text.strip())
    except ET.ParseError:
        return []

    items: list[dict[str, str]] = []
    for elem in root.iter():
        tag = _local_tag(elem.tag)
        if tag not in {"item", "entry"}:
            continue
        title = ""
        link = ""
        snippet = ""
        pub_date = ""
        source_name = ""
        for child in elem:
            ctag = _local_tag(child.tag)
            if ctag == "title" and not title:
                title = _clean_text(child.text)
            elif ctag == "link" and not link:
                link = (child.text or child.attrib.get("href") or "").strip()
            elif ctag in {"description", "summary", "content"} and not snippet:
                snippet = _clean_text(child.text)
            elif ctag in {"pubdate", "published", "updated"} and not pub_date:
                pub_date = _format_pub_date(child.text or "", tz_name)
            elif ctag == "source" and not source_name:
                source_name = _clean_text(child.text)
        if not title:
            continue
        if source_is_gnews:
            meta_parts = [p for p in (f"来源：{source_name}" if source_name else "", pub_date) if p]
            snippet = " · ".join(meta_parts) if meta_parts else snippet
        elif pub_date and pub_date not in snippet:
            snippet = f"{snippet}（{pub_date}）" if snippet else pub_date
        if link and not link.startswith(("http://", "https://")):
            link = ""
        items.append({"title": title, "snippet": snippet, "url": link})
        if len(items) >= limit:
            break
    return items


_GNEWS_TODAY_RE = re.compile(r"(今天的?|今日的?|\btoday(?:'s)?\b)", re.IGNORECASE)
_GNEWS_GENERIC_NOISE_RE = re.compile(r"(新闻|动态|资讯|热点|快讯|最新|消息|一下|给我|查一下|帮我)", re.IGNORECASE)


def _rewrite_gnews_query(query: str) -> str:
    raw = (query or "").strip()
    if not raw or "when:" in raw.lower():
        return raw
    if not _GNEWS_TODAY_RE.search(raw):
        return raw
    cleaned = _GNEWS_TODAY_RE.sub(" ", raw)
    cleaned = _GNEWS_GENERIC_NOISE_RE.sub(" ", cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip(" ,，。?!？！")
    if not cleaned:
        return raw
    return f"{cleaned} when:1d"


async def _search_google_news_rss(
    query: str,
    max_results: int,
    *,
    timeout_s: float,
    tz_name: str = "Asia/Shanghai",
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> list[dict[str, str]]:
    url = "https://news.google.com/rss/search"
    is_cjk = bool(_CJK_RE.search(query))
    locale = (
        {"hl": "zh-CN", "gl": "CN", "ceid": "CN:zh-Hans"}
        if is_cjk
        else {"hl": "en-US", "gl": "US", "ceid": "US:en"}
    )
    rewritten = _rewrite_gnews_query(query)
    candidates = [rewritten] if rewritten == query else [rewritten, query]
    async with httpx.AsyncClient(
        timeout=timeout_s,
        transport=http_transport,
        follow_redirects=False,
        trust_env=should_trust_env(url),
        headers={"User-Agent": _USER_AGENT, "Accept": "application/rss+xml, application/xml, text/xml"},
    ) as client:
        for q in candidates:
            resp = await client.get(url, params={"q": q, **locale})
            if resp.status_code != 200 or not resp.content:
                continue
            xml_text = resp.content.decode(resp.encoding or "utf-8", errors="replace")
            items = _parse_search_rss_items(xml_text, limit=max_results, tz_name=tz_name, source_is_gnews=True)
            if items:
                return items
    return []


async def _search_bing_cn_rss(
    query: str,
    max_results: int,
    *,
    timeout_s: float,
    tz_name: str = "Asia/Shanghai",
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> list[dict[str, str]]:
    url = "https://cn.bing.com/search"
    async with httpx.AsyncClient(
        timeout=timeout_s,
        transport=http_transport,
        follow_redirects=False,
        trust_env=should_trust_env(url),
        headers={"User-Agent": _USER_AGENT, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"},
    ) as client:
        resp = await client.get(url, params={"q": query, "format": "rss"})
    if resp.status_code != 200 or not resp.content:
        return []
    xml_text = resp.content.decode(resp.encoding or "utf-8", errors="replace")
    return _parse_search_rss_items(xml_text, limit=max_results, tz_name=tz_name, source_is_gnews=False)


async def _search_duckduckgo(
    query: str,
    max_results: int,
    *,
    timeout_s: float,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[list[dict[str, str]], bool]:
    challenged = False
    async with httpx.AsyncClient(
        timeout=timeout_s,
        transport=http_transport,
        follow_redirects=False,
        trust_env=should_trust_env("https://html.duckduckgo.com"),
        headers={"User-Agent": _USER_AGENT, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"},
    ) as client:
        for ddg_url in ("https://html.duckduckgo.com/html/", "https://lite.duckduckgo.com/lite/"):
            try:
                resp = await client.post(ddg_url, data={"q": query})
            except httpx.HTTPError:
                continue
            if _looks_like_ddg_challenge(resp.status_code, resp.text):
                challenged = True
                continue
            if resp.status_code == 200 and resp.text:
                parser = _DDGResultParser()
                parser.feed(resp.text)
                if parser.results:
                    return parser.results[:max_results], challenged

        ia_data: dict[str, Any] = {}
        try:
            ia_resp = await client.get(
                "https://api.duckduckgo.com/",
                params={"q": query, "format": "json", "no_html": "1", "skip_disambig": "1"},
            )
            if ia_resp.status_code == 200 and ia_resp.text.strip():
                parsed_ia = ia_resp.json()
                if isinstance(parsed_ia, dict):
                    ia_data = parsed_ia
        except (httpx.HTTPError, ValueError):
            ia_data = {}
        if ia_data:
            ia_items: list[dict[str, str]] = []
            abstract = _clean_text(ia_data.get("AbstractText"))
            if abstract:
                ia_items.append(
                    {
                        "title": _clean_text(ia_data.get("Heading")) or query,
                        "snippet": abstract,
                        "url": str(ia_data.get("AbstractURL") or ""),
                    }
                )
            for topic in ia_data.get("RelatedTopics") or []:
                if len(ia_items) >= max_results:
                    break
                if isinstance(topic, dict) and topic.get("Text"):
                    ia_items.append(
                        {
                            "title": _truncate(_clean_text(topic.get("Text")), 60),
                            "snippet": _clean_text(topic.get("Text")),
                            "url": str(topic.get("FirstURL") or ""),
                        }
                    )
            if ia_items:
                return ia_items[:max_results], challenged
    return [], challenged


def _resolve_web_search_backend(
    configured_provider: str,
    configured_key: str,
    searxng_url: str,
) -> tuple[str, str]:
    prov = (configured_provider or "auto").strip().lower()
    mem_key = (configured_key or "").strip()

    env_tavily = os.environ.get("TAVILY_API_KEY", "").strip()
    env_metaso = os.environ.get("METASO_API_KEY", "").strip()
    env_bocha = os.environ.get("BOCHA_API_KEY", "").strip()

    if prov == "tavily":
        return "tavily", mem_key or env_tavily
    if prov == "metaso":
        return "metaso", mem_key or env_metaso
    if prov == "bocha":
        return "bocha", mem_key or env_bocha
    if prov == "searxng":
        return "searxng", ""
    if prov == "duckduckgo":
        return "duckduckgo", ""
    if prov == "bing_rss":
        return "bing_rss", ""
    if prov == "google_news":
        return "google_news", ""

    # auto: prefer configured memory key or env keys, else keyless multi-source chain
    if mem_key:
        if mem_key.startswith("tvly-"):
            return "tavily", mem_key
        if mem_key.startswith("mk-"):
            return "metaso", mem_key
        return "tavily", mem_key
    if env_tavily:
        return "tavily", env_tavily
    if env_metaso:
        return "metaso", env_metaso
    if env_bocha:
        return "bocha", env_bocha
    if searxng_url.strip():
        return "searxng", ""
    return "auto_keyless", ""


def make_web_search_handler(
    *,
    provider: str = "auto",
    api_key: str = "",
    searxng_url: str = "",
    timeout_s: float = 10.0,
    http_transport: httpx.AsyncBaseTransport | None = None,
    resolve_host: Callable[[str], list[str]] | None = None,
) -> Callable[[dict[str, Any]], Any]:
    effective_timeout = min(10.0, max(1.0, float(timeout_s or 10.0)))

    async def web_search(args: dict[str, Any]) -> str:
        query = str(args.get("query") or "").strip()
        if not query:
            raise ValueError("query is required.")
        max_results = _clamp_int(args.get("max_results"), 5, 1, 8)
        backend, key = _resolve_web_search_backend(provider, api_key, searxng_url)

        try:
            if backend == "tavily":
                if not key:
                    raise ValueError("Tavily API key is not configured.")
                url = "https://api.tavily.com/search"
                async with httpx.AsyncClient(
                    timeout=effective_timeout,
                    transport=http_transport,
                    follow_redirects=False,
                    trust_env=should_trust_env(url),
                ) as client:
                    resp = await client.post(
                        url,
                        headers={"Authorization": f"Bearer {key}"},
                        json={
                            "query": query,
                            "max_results": max_results,
                            "search_depth": "basic",
                        },
                    )
                if resp.status_code >= 400:
                    raise RuntimeError(f"Web search (Tavily) returned HTTP {resp.status_code}.")
                data = resp.json()
                items = [
                    {
                        "title": str(r.get("title") or ""),
                        "snippet": str(r.get("content") or r.get("snippet") or ""),
                        "url": str(r.get("url") or ""),
                    }
                    for r in (data.get("results") or [])[:max_results]
                    if isinstance(r, dict)
                ]
                return _format_search_results(query, "Tavily", items)

            if backend == "metaso":
                if not key:
                    raise ValueError("Metaso API key is not configured.")
                url = "https://metaso.cn/api/v1/search"
                async with httpx.AsyncClient(
                    timeout=effective_timeout,
                    transport=http_transport,
                    follow_redirects=False,
                    trust_env=should_trust_env(url),
                ) as client:
                    resp = await client.post(
                        url,
                        headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
                        json={
                            "q": query,
                            "scope": "webpage",
                            "includeSummary": True,
                            "size": max_results,
                        },
                    )
                if resp.status_code >= 400:
                    raise RuntimeError(f"Web search (Metaso) returned HTTP {resp.status_code}.")
                data = resp.json()
                raw_items = data.get("webpages") or (data.get("data") or {}).get("webpages") or []
                items = [
                    {
                        "title": str(r.get("title") or ""),
                        "snippet": str(r.get("summary") or r.get("snippet") or ""),
                        "url": str(r.get("link") or r.get("url") or ""),
                    }
                    for r in raw_items[:max_results]
                    if isinstance(r, dict)
                ]
                return _format_search_results(query, "Metaso", items)

            if backend == "bocha":
                if not key:
                    raise ValueError("Bocha API key is not configured.")
                url = "https://api.bochaai.com/v1/web-search"
                async with httpx.AsyncClient(
                    timeout=effective_timeout,
                    transport=http_transport,
                    follow_redirects=False,
                    trust_env=should_trust_env(url),
                ) as client:
                    resp = await client.post(
                        url,
                        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                        json={"query": query, "count": max_results, "summary": True},
                    )
                if resp.status_code >= 400:
                    raise RuntimeError(f"Web search (Bocha) returned HTTP {resp.status_code}.")
                data = resp.json()
                raw_items = ((data.get("data") or {}).get("webPages") or {}).get("value") or []
                items = [
                    {
                        "title": str(r.get("name") or r.get("title") or ""),
                        "snippet": str(r.get("summary") or r.get("snippet") or ""),
                        "url": str(r.get("url") or ""),
                    }
                    for r in raw_items[:max_results]
                    if isinstance(r, dict)
                ]
                return _format_search_results(query, "Bocha", items)

            if backend == "searxng":
                validated = validate_safe_http_url(
                    searxng_url,
                    label="searxng_url",
                    allow_private_hosts=False,
                    resolve_host=resolve_host,
                )
                endpoint = f"{validated}/search"
                async with httpx.AsyncClient(
                    timeout=effective_timeout,
                    transport=http_transport,
                    follow_redirects=False,
                    trust_env=False,
                ) as client:
                    resp = await client.get(
                        endpoint,
                        params={"q": query, "format": "json"},
                        headers={"Accept": "application/json"},
                    )
                if 300 <= resp.status_code < 400:
                    raise URLValidationError("SearXNG redirects are disallowed.", code="ssrf_blocked")
                if resp.status_code >= 400:
                    raise RuntimeError(f"Web search (SearXNG) returned HTTP {resp.status_code}.")
                data = resp.json()
                items = [
                    {
                        "title": str(r.get("title") or ""),
                        "snippet": str(r.get("content") or r.get("snippet") or ""),
                        "url": str(r.get("url") or ""),
                    }
                    for r in (data.get("results") or [])[:max_results]
                    if isinstance(r, dict)
                ]
                return _format_search_results(query, "SearXNG", items)

            if backend == "bing_rss":
                items = await _search_bing_cn_rss(
                    query,
                    max_results,
                    timeout_s=effective_timeout,
                    http_transport=http_transport,
                )
                return _format_search_results(query, "Bing RSS", items)

            if backend == "google_news":
                items = await _search_google_news_rss(
                    query,
                    max_results,
                    timeout_s=effective_timeout,
                    http_transport=http_transport,
                )
                return _format_search_results(query, "Google News RSS", items)

            if backend == "auto_keyless":
                # News/recency queries prefer Google News RSS first; general queries prefer Bing CN RSS first.
                # Falls through cleanly across keyless sources and DuckDuckGo if a source times out or challenges.
                order = (
                    ("google_news", "bing_rss", "duckduckgo")
                    if _is_news_like_query(query)
                    else ("bing_rss", "google_news", "duckduckgo")
                )
                deadline = time.monotonic() + effective_timeout
                challenged = False
                any_error = False
                for step in order:
                    remaining = deadline - time.monotonic()
                    if remaining < 1.0:
                        break
                    step_timeout = min(4.5, remaining)
                    try:
                        if step == "google_news":
                            items = await _search_google_news_rss(
                                query,
                                max_results,
                                timeout_s=step_timeout,
                                http_transport=http_transport,
                            )
                            if items:
                                return _format_search_results(query, "Google News RSS", items)
                        elif step == "bing_rss":
                            items = await _search_bing_cn_rss(
                                query,
                                max_results,
                                timeout_s=step_timeout,
                                http_transport=http_transport,
                            )
                            if items:
                                return _format_search_results(query, "Bing RSS", items)
                        else:
                            items, ddg_challenged = await _search_duckduckgo(
                                query,
                                max_results,
                                timeout_s=step_timeout,
                                http_transport=http_transport,
                            )
                            challenged = challenged or ddg_challenged
                            if items:
                                return _format_search_results(query, "DuckDuckGo", items)
                    except httpx.HTTPError:
                        any_error = True
                        continue
                if challenged or any_error:
                    raise RuntimeError(
                        "Web search temporarily rate-limited or unavailable; "
                        "try again later or configure a search API key (Tavily / Metaso / Bocha)."
                    )
                return f"未找到与「{query}」相关的搜索结果。"

            # Explicit keyless DuckDuckGo: HTML -> Lite -> Instant Answer
            items, challenged = await _search_duckduckgo(
                query,
                max_results,
                timeout_s=effective_timeout,
                http_transport=http_transport,
            )
            if items:
                return _format_search_results(query, "DuckDuckGo", items)
            if challenged:
                raise RuntimeError(
                    "Web search (DuckDuckGo) temporarily rate-limited or unavailable; "
                    "try again later or configure a search API key (Tavily / Metaso / Bocha)."
                )
            return f"未找到与「{query}」相关的搜索结果。"
        except (URLValidationError, ValueError):
            raise
        except httpx.TimeoutException:
            logger.warning("web_search (%s) timed out after %.1fs", backend, effective_timeout)
            raise RuntimeError("Web search request timed out.") from None
        except RuntimeError:
            raise
        except httpx.HTTPError as exc:
            logger.warning("web_search (%s) transport error: %s", backend, exc.__class__.__name__)
            raise RuntimeError("Web search failed due to network error.") from None

    return web_search


def _weather_desc(code: Any, lang: str) -> str:
    try:
        ic = int(code)
    except (TypeError, ValueError):
        return "未知" if lang == "zh" else "Unknown"
    table = _WMO_CODES_ZH if lang == "zh" else _WMO_CODES_EN
    return table.get(ic, f"代码 {ic}" if lang == "zh" else f"Code {ic}")


def _format_forecast_date(raw_date: str, tz_name: str) -> str:
    s = str(raw_date or "").strip()
    if len(s) == 10 and s[4] == "-" and s[7] == "-":
        return s
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_resolve_tz(tz_name))
        else:
            dt = dt.astimezone(_resolve_tz(tz_name))
        return dt.strftime("%Y-%m-%d")
    except ValueError:
        return s


def make_get_weather_handler(
    *,
    provider: str = "open_meteo",
    api_key: str = "",
    api_host: str = "",
    default_timezone: str = "Asia/Shanghai",
    timeout_s: float = 8.0,
    http_transport: httpx.AsyncBaseTransport | None = None,
    resolve_host: Callable[[str], list[str]] | None = None,
    clock: Callable[[], float] | None = None,
) -> Callable[[dict[str, Any]], Any]:
    effective_timeout = min(8.0, max(1.0, float(timeout_s or 8.0)))
    now_fn = clock or time.monotonic
    fail_cache: dict[tuple[str, str, str], tuple[float, str]] = {}
    local_city_cache: dict[str, tuple[float, str]] = {}

    async def get_weather(args: dict[str, Any]) -> str:
        location = str(args.get("location") or "").strip()
        auto_detected_city = False
        if not location or location.lower() in _AUTO_LOCATION_MARKERS:
            location = await resolve_local_city(
                timeout_s=min(effective_timeout, 3.0),
                http_transport=http_transport,
                cache=local_city_cache,
                clock=now_fn,
            )
            auto_detected_city = bool(location)
        if not location:
            raise ValueError("未能自动识别当前城市，请告诉我想查询的具体城市名称。")
        days = _clamp_int(args.get("days"), 3, 1, 7)
        lang = str(args.get("lang") or "zh").strip().lower()
        if lang not in {"zh", "en"}:
            lang = "zh"

        prov = (provider or "open_meteo").strip().lower()
        if prov not in {"open_meteo", "qweather"}:
            prov = "open_meteo"

        cache_key = (prov, location.lower(), lang)
        now_ts = now_fn()
        cached = fail_cache.get(cache_key)
        if cached is not None:
            expires_at, msg = cached
            if now_ts < expires_at:
                raise RuntimeError(msg)
            fail_cache.pop(cache_key, None)

        try:
            if prov == "qweather":
                key = (api_key or os.environ.get("QWEATHER_API_KEY", "")).strip()
                if not key:
                    raise ValueError("QWeather API key is not configured.")
                safe_host = validate_qweather_host(api_host, resolve_host=resolve_host)
                base_url = f"https://{safe_host}"
                headers = {"X-QW-Api-Key": key, "Accept": "application/json"}
                async with httpx.AsyncClient(
                    timeout=effective_timeout,
                    transport=http_transport,
                    follow_redirects=False,
                    trust_env=should_trust_env(base_url),
                    headers=headers,
                ) as client:
                    geo_resp = await client.get(
                        f"{base_url}/geo/v2/city/lookup",
                        params={"location": location, "lang": lang, "number": 1},
                    )
                    if geo_resp.status_code >= 400:
                        raise RuntimeError(f"Weather (QWeather) geocoding returned HTTP {geo_resp.status_code}.")
                    geo_data = geo_resp.json()
                    locs = geo_data.get("location") or []
                    if str(geo_data.get("code")) != "200" or not locs:
                        raise ValueError(
                            f"未找到城市「{location}」的天气信息。" if lang == "zh" else f"Location not found: {location}"
                        )
                    city = locs[0]
                    city_id = str(city.get("id") or "")
                    city_name = str(city.get("name") or location)
                    country = str(city.get("country") or "")

                    now_resp = await client.get(
                        f"{base_url}/v7/weather/now",
                        params={"location": city_id, "lang": lang},
                    )
                    daily_span = "7d" if days > 3 else "3d"
                    daily_resp = await client.get(
                        f"{base_url}/v7/weather/{daily_span}",
                        params={"location": city_id, "lang": lang},
                    )
                    if now_resp.status_code >= 400 or daily_resp.status_code >= 400:
                        raise RuntimeError("Weather (QWeather) forecast service returned an error.")
                    now_obj = (now_resp.json() or {}).get("now") or {}
                    daily_list = ((daily_resp.json() or {}).get("daily") or [])[:days]

                title_loc = f"{city_name} ({country})" if country else city_name
                if lang == "zh":
                    lines = [
                        f"{title_loc}当前天气：{now_obj.get('text', '')}，温度 {now_obj.get('temp', '--')}°C，"
                        f"体感 {now_obj.get('feelsLike', '--')}°C，湿度 {now_obj.get('humidity', '--')}%，"
                        f"风速 {now_obj.get('windSpeed', '--')} km/h。"
                    ]
                    if daily_list:
                        lines.append(f"未来 {len(daily_list)} 天预报：")
                        for d in daily_list:
                            lines.append(
                                f"- {d.get('fxDate', '')}：{d.get('textDay', '')}，"
                                f"{d.get('tempMin', '--')}~{d.get('tempMax', '--')}°C，"
                                f"降水 {d.get('precip', '0')} mm"
                            )
                else:
                    lines = [
                        f"{title_loc} current: {now_obj.get('text', '')}, {now_obj.get('temp', '--')}°C "
                        f"(feels {now_obj.get('feelsLike', '--')}°C), humidity {now_obj.get('humidity', '--')}%, "
                        f"wind {now_obj.get('windSpeed', '--')} km/h."
                    ]
                    if daily_list:
                        lines.append(f"{len(daily_list)}-day forecast:")
                        for d in daily_list:
                            lines.append(
                                f"- {d.get('fxDate', '')}: {d.get('textDay', '')}, "
                                f"{d.get('tempMin', '--')}~{d.get('tempMax', '--')}°C, "
                                f"precip {d.get('precip', '0')} mm"
                            )
                return _truncate("\n".join(lines), 1000)

            # Default: Open-Meteo (global keyless)
            geo_url = "https://geocoding-api.open-meteo.com/v1/search"
            forecast_url = "https://api.open-meteo.com/v1/forecast"
            async with httpx.AsyncClient(
                timeout=effective_timeout,
                transport=http_transport,
                follow_redirects=False,
                trust_env=should_trust_env(geo_url),
            ) as client:
                geo_resp = await client.get(
                    geo_url,
                    params={"name": location, "count": 1, "language": lang, "format": "json"},
                )
                if geo_resp.status_code >= 400:
                    raise RuntimeError(f"Weather (Open-Meteo) geocoding returned HTTP {geo_resp.status_code}.")
                geo_data = geo_resp.json()
                results = geo_data.get("results") or []
                if not results:
                    raise ValueError(
                        f"未找到城市「{location}」的天气信息。" if lang == "zh" else f"Location not found: {location}"
                    )
                place = results[0]
                lat = place["latitude"]
                lon = place["longitude"]
                place_name = str(place.get("name") or location)
                country = str(place.get("country") or "")
                tz_param = default_timezone or str(place.get("timezone") or "auto")

                fc_resp = await client.get(
                    forecast_url,
                    params={
                        "latitude": lat,
                        "longitude": lon,
                        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
                        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                        "forecast_days": days,
                        "timezone": tz_param,
                    },
                )
                if fc_resp.status_code >= 400:
                    raise RuntimeError(f"Weather (Open-Meteo) forecast returned HTTP {fc_resp.status_code}.")
                fc = fc_resp.json()

            cur = fc.get("current") or {}
            daily = fc.get("daily") or {}
            eff_tz = str(fc.get("timezone") or tz_param)
            title_loc = f"{place_name} ({country})" if country else place_name
            if auto_detected_city:
                title_loc = f"{title_loc}（自动定位）" if lang == "zh" else f"{title_loc} (auto-located)"
            cur_desc = _weather_desc(cur.get("weather_code"), lang)

            times = daily.get("time") or []
            codes = daily.get("weather_code") or []
            tmax = daily.get("temperature_2m_max") or []
            tmin = daily.get("temperature_2m_min") or []
            pop = daily.get("precipitation_probability_max") or []

            if lang == "zh":
                lines = [
                    f"{title_loc}当前天气：{cur_desc}，温度 {cur.get('temperature_2m', '--')}°C，"
                    f"体感 {cur.get('apparent_temperature', '--')}°C，湿度 {cur.get('relative_humidity_2m', '--')}%，"
                    f"风速 {cur.get('wind_speed_10m', '--')} km/h。"
                ]
                count = min(days, len(times))
                if count > 0:
                    lines.append(f"未来 {count} 天预报（时区 {eff_tz}）：")
                    for i in range(count):
                        dt_s = _format_forecast_date(times[i], eff_tz)
                        desc_i = _weather_desc(codes[i] if i < len(codes) else None, "zh")
                        lo_v = tmin[i] if i < len(tmin) else "--"
                        hi_v = tmax[i] if i < len(tmax) else "--"
                        pop_v = pop[i] if i < len(pop) and pop[i] is not None else 0
                        lines.append(f"- {dt_s}：{desc_i}，{lo_v}~{hi_v}°C，降水概率 {pop_v}%")
            else:
                lines = [
                    f"{title_loc} current: {cur_desc}, {cur.get('temperature_2m', '--')}°C "
                    f"(feels {cur.get('apparent_temperature', '--')}°C), humidity {cur.get('relative_humidity_2m', '--')}%, "
                    f"wind {cur.get('wind_speed_10m', '--')} km/h."
                ]
                count = min(days, len(times))
                if count > 0:
                    lines.append(f"{count}-day forecast ({eff_tz}):")
                    for i in range(count):
                        dt_s = _format_forecast_date(times[i], eff_tz)
                        desc_i = _weather_desc(codes[i] if i < len(codes) else None, "en")
                        lo_v = tmin[i] if i < len(tmin) else "--"
                        hi_v = tmax[i] if i < len(tmax) else "--"
                        pop_v = pop[i] if i < len(pop) and pop[i] is not None else 0
                        lines.append(f"- {dt_s}: {desc_i}, {lo_v}~{hi_v}°C, precip {pop_v}%")
            return _truncate("\n".join(lines), 1000)

        except (URLValidationError, ValueError):
            raise
        except httpx.TimeoutException:
            msg = "Weather request timed out."
            fail_cache[cache_key] = (now_fn() + WEATHER_FAILURE_CACHE_TTL_S, msg)
            logger.warning("get_weather (%s) timed out after %.1fs", prov, effective_timeout)
            raise RuntimeError(msg) from None
        except RuntimeError as exc:
            msg = str(exc) if str(exc).startswith("Weather ") else "Weather service temporarily unavailable."
            fail_cache[cache_key] = (now_fn() + WEATHER_FAILURE_CACHE_TTL_S, msg)
            raise RuntimeError(msg) from None
        except httpx.HTTPError as exc:
            msg = "Weather request failed due to network error."
            fail_cache[cache_key] = (now_fn() + WEATHER_FAILURE_CACHE_TTL_S, msg)
            logger.warning("get_weather (%s) transport error: %s", prov, exc.__class__.__name__)
            raise RuntimeError(msg) from None

    return get_weather


def _format_pub_date(raw_date: str, tz_name: str) -> str:
    s = _clean_text(raw_date)
    if not s:
        return ""
    tz = _resolve_tz(tz_name)
    try:
        dt = parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(tz).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError, IndexError):
        return s


def _local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1].lower()
    return tag.lower()


def _parse_rss_items(xml_text: str, *, limit: int, tz_name: str) -> list[dict[str, str]]:
    if _XML_UNSAFE_RE.search(xml_text or ""):
        raise ValueError("RSS feed rejected: DOCTYPE/ENTITY declarations are disallowed.")
    try:
        root = ET.fromstring(xml_text.strip())
    except ET.ParseError as exc:
        raise RuntimeError(f"News RSS XML parse error ({exc.__class__.__name__}).") from None

    items: list[dict[str, str]] = []
    # Support both RSS <item> and Atom <entry>
    for elem in root.iter():
        tag = _local_tag(elem.tag)
        if tag not in {"item", "entry"}:
            continue
        title = ""
        summary = ""
        pub_date = ""
        for child in elem:
            ctag = _local_tag(child.tag)
            if ctag == "title" and not title:
                title = _clean_text(child.text)
            elif ctag in {"description", "summary", "content"} and not summary:
                summary = _clean_text(child.text)
            elif ctag in {"pubdate", "published", "updated"} and not pub_date:
                pub_date = _format_pub_date(child.text or "", tz_name)
        if title:
            items.append({"title": title, "summary": summary, "pub_date": pub_date})
        if len(items) >= limit:
            break
    return items


def make_get_news_handler(
    *,
    custom_rss_url: str = "",
    default_timezone: str = "Asia/Shanghai",
    timeout_s: float = 8.0,
    http_transport: httpx.AsyncBaseTransport | None = None,
    resolve_host: Callable[[str], list[str]] | None = None,
) -> Callable[[dict[str, Any]], Any]:
    effective_timeout = min(10.0, max(1.0, float(timeout_s or 8.0)))

    async def get_news(args: dict[str, Any]) -> str:
        category = str(args.get("category") or "general").strip().lower()
        if category not in _CHINANEWS_FEEDS:
            category = "general"
        limit = _clamp_int(args.get("limit"), 5, 1, 10)

        custom = (custom_rss_url or "").strip()
        if custom:
            target_url = validate_safe_http_url(
                custom,
                label="news_rss_url",
                allow_private_hosts=False,
                resolve_host=resolve_host,
            )
            candidates: list[tuple[str, str, bool]] = [("自定义 RSS", target_url, False)]
        else:
            primary_url = _CHINANEWS_FEEDS[category]
            candidates = [(f"中新网 · {category}", primary_url, should_trust_env(primary_url))]
            fb = _NEWS_FALLBACK_FEEDS.get(category)
            if fb is not None:
                fb_name, fb_url = fb
                candidates.append((f"{fb_name} · {category}", fb_url, should_trust_env(fb_url)))

        items: list[dict[str, str]] = []
        source_label = candidates[0][0]
        last_exc: Exception | None = None
        for label, target_url, trust in candidates:
            try:
                async with httpx.AsyncClient(
                    timeout=effective_timeout,
                    transport=http_transport,
                    follow_redirects=False,
                    trust_env=trust,
                    headers={"User-Agent": _USER_AGENT, "Accept": "application/rss+xml, application/xml, text/xml"},
                ) as client:
                    resp = await client.get(target_url)
                if 300 <= resp.status_code < 400:
                    raise URLValidationError("News RSS redirects are disallowed.", code="ssrf_blocked")
                if resp.status_code >= 400:
                    raise RuntimeError(f"News feed returned HTTP {resp.status_code}.")
                xml_text = resp.content.decode(resp.encoding or "utf-8", errors="replace")
                parsed = _parse_rss_items(xml_text, limit=limit, tz_name=default_timezone)
                if parsed:
                    items = parsed
                    source_label = label
                    break
            except (URLValidationError, ValueError):
                raise
            except httpx.TimeoutException:
                logger.warning("get_news (%s) timed out after %.1fs", label, effective_timeout)
                last_exc = RuntimeError("News feed request timed out.")
            except RuntimeError as exc:
                last_exc = exc
            except httpx.HTTPError as exc:
                logger.warning("get_news (%s) transport error: %s", label, exc.__class__.__name__)
                last_exc = RuntimeError("News feed request failed due to network error.")

        if not items and last_exc is not None:
            raise last_exc from None

        if not items:
            return f"暂无「{category}」频道的最新新闻。"
        lines = [f"最新新闻（{source_label}）："]
        for idx, item in enumerate(items, start=1):
            title = _truncate(item["title"], 100)
            pub = item["pub_date"]
            summary = _truncate(item["summary"], 180)
            head = f"{idx}. {title}"
            if pub:
                head += f"（{pub}）"
            part = f"{head}\n   {summary}" if summary else head
            candidate = "\n".join(lines + [part])
            if len(candidate) > 1800:
                remaining = 1800 - len("\n".join(lines)) - 1
                if remaining > 30:
                    lines.append(_truncate(part, remaining))
                break
            lines.append(part)
        return _truncate("\n".join(lines), 1800)

    return get_news
