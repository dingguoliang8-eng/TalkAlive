"""Offline unit and integration tests for built-in web_search, get_weather, and get_news tools."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from runtime.config import load_config
from runtime.providers.tools.base import BuiltinToolProvider, ToolRegistry
from runtime.providers.tools.builtins import register_builtin_tools
from runtime.server import create_app

REPO_ROOT = Path(__file__).resolve().parent.parent
PUBLIC_RESOLVER = lambda _h: ["93.184.216.34"]  # noqa: E731


def _make_ddg_html(items: list[tuple[str, str, str]]) -> str:
    blocks = []
    for title, href, snippet in items:
        blocks.append(
            f'<div class="result results_links results_links_deep web-result">'
            f'<h2 class="result__title"><a rel="nofollow" class="result__a" href="{href}">{title}</a></h2>'
            f'<a class="result__snippet" href="{href}">{snippet}</a>'
            f'</div>'
        )
    return "<html><body>" + "\n".join(blocks) + "</body></html>"


@pytest.mark.asyncio
async def test_web_search_auto_falls_back_to_duckduckgo_html() -> None:
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        html = _make_ddg_html(
            [
                (
                    "TalkAlive <b>Open Source</b>",
                    "//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Ftalkalive&rut=abc",
                    "Real-time &amp; <em>digital human</em> runtime.",
                ),
                (
                    "Second Result",
                    "https://example.org/doc",
                    "A" * 1800,
                ),
            ]
        )
        return httpx.Response(200, text=html, headers={"content-type": "text/html; charset=utf-8"})

    reg = ToolRegistry(enabled=True)
    register_builtin_tools(
        reg,
        time_enabled=False,
        web_search_enabled=True,
        web_search_provider="auto",
        http_transport=httpx.MockTransport(handler),
        resolve_host=PUBLIC_RESOLVER,
    )
    res = await reg.execute("web_search", {"query": "TalkAlive", "max_results": 2})
    assert res.ok is True
    assert "TalkAlive Open Source" in res.content
    assert "https://example.com/talkalive" in res.content
    assert "Real-time & digital human runtime." in res.content
    assert "<b>" not in res.content and "<em>" not in res.content
    assert len(res.content) <= 2000
    assert any("duckduckgo.com" in u for u in seen)


@pytest.mark.asyncio
async def test_web_search_duckduckgo_instant_answer_fallback_and_challenge_message() -> None:
    def ia_handler(req: httpx.Request) -> httpx.Response:
        if "html.duckduckgo.com" in str(req.url) or "lite.duckduckgo.com" in str(req.url):
            return httpx.Response(200, text="<html><body>No results</body></html>")
        return httpx.Response(
            200,
            json={
                "Heading": "Python",
                "AbstractText": "Python is a high-level programming language.",
                "AbstractURL": "https://www.python.org/",
                "RelatedTopics": [
                    {"Text": "Python Software Foundation", "FirstURL": "https://www.python.org/psf/"}
                ],
            },
        )

    reg = ToolRegistry(enabled=True)
    register_builtin_tools(
        reg,
        time_enabled=False,
        web_search_enabled=True,
        web_search_provider="duckduckgo",
        http_transport=httpx.MockTransport(ia_handler),
    )
    res = await reg.execute("web_search", {"query": "Python"})
    assert res.ok is True
    assert "Python" in res.content
    assert "https://www.python.org/" in res.content

    def challenge_handler(req: httpx.Request) -> httpx.Response:
        if "api.duckduckgo.com" in str(req.url):
            return httpx.Response(200, text="", headers={"content-type": "application/x-javascript"})
        return httpx.Response(202, text="<html><div class='anomaly-modal'>captcha</div></html>")

    reg2 = ToolRegistry(enabled=True)
    register_builtin_tools(
        reg2,
        time_enabled=False,
        web_search_enabled=True,
        web_search_provider="duckduckgo",
        http_transport=httpx.MockTransport(challenge_handler),
    )
    res2 = await reg2.execute("web_search", {"query": "Python"})
    assert res2.ok is False
    assert "Key" in res2.content or "限流" in res2.content or "rate" in res2.content.lower() or "unavailable" in res2.content.lower()


@pytest.mark.asyncio
async def test_web_search_tavily_metaso_bocha_and_env_auto(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[tuple[str, dict[str, Any], str]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8")) if req.content else {}
        auth = req.headers.get("authorization", "")
        captured.append((str(req.url), body, auth))
        host = req.url.host
        if host == "api.tavily.com":
            return httpx.Response(
                200,
                json={"results": [{"title": "Tavily Hit", "content": "Tavily snippet", "url": "https://tavily.test/1"}]},
            )
        if host == "metaso.cn":
            assert body["scope"] == "webpage"
            assert body["includeSummary"] is True
            assert body["size"] == 3
            return httpx.Response(
                200,
                json={"webpages": [{"title": "Metaso Hit", "summary": "Metaso summary", "link": "https://metaso.test/1"}]},
            )
        if host == "api.bochaai.com":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "webPages": {
                            "value": [{"name": "Bocha Hit", "summary": "Bocha summary", "url": "https://bocha.test/1"}]
                        }
                    }
                },
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)

    # Tavily explicit
    reg_t = ToolRegistry(enabled=True)
    register_builtin_tools(
        reg_t,
        time_enabled=False,
        web_search_enabled=True,
        web_search_provider="tavily",
        web_search_api_key="tvly-test-key",
        http_transport=transport,
    )
    rt = await reg_t.execute("web_search", {"query": "AI", "max_results": 20})
    assert rt.ok is True and "Tavily Hit" in rt.content
    assert captured[-1][0] == "https://api.tavily.com/search"
    assert captured[-1][1]["max_results"] == 8  # clamped to 1..8
    assert captured[-1][2] == "Bearer tvly-test-key"

    # Metaso via auto + env
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.setenv("METASO_API_KEY", "mk-env-key")
    monkeypatch.delenv("BOCHA_API_KEY", raising=False)
    reg_m = ToolRegistry(enabled=True)
    register_builtin_tools(
        reg_m,
        time_enabled=False,
        web_search_enabled=True,
        web_search_provider="auto",
        http_transport=transport,
    )
    rm = await reg_m.execute("web_search", {"query": "秘塔", "max_results": 3})
    assert rm.ok is True and "Metaso Hit" in rm.content
    assert captured[-1][0] == "https://metaso.cn/api/v1/search"
    assert captured[-1][2] == "Bearer mk-env-key"

    # Bocha via auto + env
    monkeypatch.delenv("METASO_API_KEY", raising=False)
    monkeypatch.setenv("BOCHA_API_KEY", "sk-bocha-env")
    reg_b = ToolRegistry(enabled=True)
    register_builtin_tools(
        reg_b,
        time_enabled=False,
        web_search_enabled=True,
        web_search_provider="auto",
        http_transport=transport,
    )
    rb = await reg_b.execute("web_search", {"query": "博查", "max_results": 2})
    assert rb.ok is True and "Bocha Hit" in rb.content
    assert captured[-1][0] == "https://api.bochaai.com/v1/web-search"
    assert captured[-1][2] == "Bearer sk-bocha-env"


@pytest.mark.asyncio
async def test_web_search_searxng_and_ssrf_protection() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if "redir" in str(req.url):
            return httpx.Response(302, headers={"Location": "http://127.0.0.1:9999/admin"})
        return httpx.Response(
            200,
            json={"results": [{"title": "SearX Hit", "content": "<b>Clean</b> snippet", "url": "https://sx.test/a"}]},
        )

    transport = httpx.MockTransport(handler)

    # Valid public SearXNG
    reg_ok = ToolRegistry(enabled=True)
    register_builtin_tools(
        reg_ok,
        time_enabled=False,
        web_search_enabled=True,
        web_search_provider="searxng",
        searxng_url="https://search.example.com",
        http_transport=transport,
        resolve_host=PUBLIC_RESOLVER,
    )
    ok_res = await reg_ok.execute("web_search", {"query": "test"})
    assert ok_res.ok is True and "SearX Hit" in ok_res.content and "Clean snippet" in ok_res.content

    # SSRF blocked: loopback / metadata / DNS rebind / redirect
    for bad_url, resolver in [
        ("http://127.0.0.1:8080", PUBLIC_RESOLVER),
        ("http://169.254.169.254/latest", PUBLIC_RESOLVER),
        ("https://rebind.example.com", lambda _h: ["169.254.169.254"]),
        ("https://redir.example.com", PUBLIC_RESOLVER),
    ]:
        reg_bad = ToolRegistry(enabled=True)
        register_builtin_tools(
            reg_bad,
            time_enabled=False,
            web_search_enabled=True,
            web_search_provider="searxng",
            searxng_url=bad_url,
            http_transport=transport,
            resolve_host=resolver,
        )
        res = await reg_bad.execute("web_search", {"query": "test"})
        assert res.ok is False, f"Expected SSRF block for {bad_url}"


@pytest.mark.asyncio
async def test_get_weather_open_meteo_normal_not_found_and_failure_cache() -> None:
    calls = {"geo": 0, "forecast": 0}
    now_ts = [1000.0]

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "geocoding-api.open-meteo.com":
            calls["geo"] += 1
            name = req.url.params.get("name", "")
            if name == "不存在的城市":
                return httpx.Response(200, json={"results": []})
            if name == "FlakyCity":
                return httpx.Response(503, text="upstream down")
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "name": "Shanghai",
                            "country": "China",
                            "latitude": 31.22,
                            "longitude": 121.46,
                            "timezone": "Asia/Shanghai",
                        }
                    ]
                },
            )
        calls["forecast"] += 1
        return httpx.Response(
            200,
            json={
                "timezone": "Asia/Shanghai",
                "current": {
                    "temperature_2m": 18.5,
                    "apparent_temperature": 17.2,
                    "relative_humidity_2m": 62,
                    "weather_code": 2,
                    "wind_speed_10m": 12.4,
                },
                "daily": {
                    "time": ["2026-12-26", "2026-12-27", "2026-12-28"],
                    "weather_code": [2, 61, 0],
                    "temperature_2m_max": [21.0, 16.5, 19.0],
                    "temperature_2m_min": [12.0, 10.0, 9.5],
                    "precipitation_probability_max": [10, 80, 5],
                },
            },
        )

    reg = ToolRegistry(enabled=True)
    register_builtin_tools(
        reg,
        time_enabled=False,
        weather_enabled=True,
        weather_provider="open_meteo",
        default_timezone="Asia/Shanghai",
        http_transport=httpx.MockTransport(handler),
        resolve_host=PUBLIC_RESOLVER,
        clock=lambda: now_ts[0],
    )

    res_zh = await reg.execute("get_weather", {"location": "上海", "days": 3, "lang": "zh"})
    assert res_zh.ok is True
    assert "18.5" in res_zh.content
    assert "多云" in res_zh.content
    assert "小雨" in res_zh.content
    assert "80%" in res_zh.content
    assert len(res_zh.content) <= 1000

    res_en = await reg.execute("get_weather", {"location": "Shanghai", "days": 2, "lang": "en"})
    assert res_en.ok is True
    assert "Partly cloudy" in res_en.content

    res_missing = await reg.execute("get_weather", {"location": "不存在的城市", "lang": "zh"})
    assert res_missing.ok is False
    assert "未找到" in res_missing.content

    # Failure cache TTL = 60s
    geo_before = calls["geo"]
    f1 = await reg.execute("get_weather", {"location": "FlakyCity"})
    f2 = await reg.execute("get_weather", {"location": "FlakyCity"})
    assert f1.ok is False and f2.ok is False
    assert calls["geo"] == geo_before + 1  # second call served from 60s failure cache

    now_ts[0] += 61.0
    f3 = await reg.execute("get_weather", {"location": "FlakyCity"})
    assert f3.ok is False
    assert calls["geo"] == geo_before + 2  # retried after TTL expired


@pytest.mark.asyncio
async def test_get_weather_qweather_and_host_validation() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        assert req.headers.get("x-qw-api-key") == "qw-secret-123"
        if "/geo/v2/city/lookup" in str(req.url):
            return httpx.Response(200, json={"code": "200", "location": [{"id": "101020100", "name": "上海", "country": "中国"}]})
        if "/v7/weather/now" in str(req.url):
            return httpx.Response(
                200,
                json={"code": "200", "now": {"temp": "19", "feelsLike": "18", "humidity": "55", "text": "晴", "windSpeed": "9"}},
            )
        if "/v7/weather/3d" in str(req.url):
            return httpx.Response(
                200,
                json={
                    "code": "200",
                    "daily": [
                        {"fxDate": "2026-12-26", "textDay": "晴", "tempMax": "20", "tempMin": "10", "precip": "0.0"},
                        {"fxDate": "2026-12-27", "textDay": "多云", "tempMax": "18", "tempMin": "9", "precip": "0.2"},
                    ],
                },
            )
        return httpx.Response(404)

    reg = ToolRegistry(enabled=True)
    register_builtin_tools(
        reg,
        time_enabled=False,
        weather_enabled=True,
        weather_provider="qweather",
        weather_api_key="qw-secret-123",
        weather_api_host="abc.qweatherapi.com",
        http_transport=httpx.MockTransport(handler),
        resolve_host=PUBLIC_RESOLVER,
    )
    res = await reg.execute("get_weather", {"location": "上海", "days": 3})
    assert res.ok is True
    assert "晴" in res.content and "19" in res.content

    for bad_host in ["http://evil.com", "127.0.0.1", "169.254.169.254", "abc.com/path"]:
        reg_bad = ToolRegistry(enabled=True)
        register_builtin_tools(
            reg_bad,
            time_enabled=False,
            weather_enabled=True,
            weather_provider="qweather",
            weather_api_key="qw-secret-123",
            weather_api_host=bad_host,
            http_transport=httpx.MockTransport(handler),
            resolve_host=PUBLIC_RESOLVER,
        )
        rb = await reg_bad.execute("get_weather", {"location": "上海"})
        assert rb.ok is False, f"Expected bad weather_api_host rejected: {bad_host}"


@pytest.mark.asyncio
async def test_get_news_rss_parsing_ssrf_and_xxe_guard() -> None:
    rss_xml = """<?xml version="1.0" encoding="utf-8"?>
    <rss version="2.0"><channel><title>中新网</title>
      <item>
        <title><![CDATA[<b>重要新闻</b> 1]]></title>
        <description><![CDATA[<p>第一条 &amp; 摘要内容。</p>]]></description>
        <pubDate>Sat, 26 Dec 2026 06:30:00 +0000</pubDate>
      </item>
      <item>
        <title>Second News Item</title>
        <description>Second summary text.</description>
        <pubDate>Sat, 26 Dec 2026 07:00:00 +0000</pubDate>
      </item>
    </channel></rss>"""

    seen_urls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_urls.append(str(req.url))
        if "xxe" in str(req.url):
            return httpx.Response(200, text='<!DOCTYPE foo [<!ENTITY xxe "boom">]><rss></rss>')
        if "redir" in str(req.url):
            return httpx.Response(302, headers={"Location": "http://127.0.0.1:8000/"})
        return httpx.Response(200, text=rss_xml, headers={"content-type": "application/xml; charset=utf-8"})

    transport = httpx.MockTransport(handler)
    reg = ToolRegistry(enabled=True)
    register_builtin_tools(
        reg,
        time_enabled=False,
        news_enabled=True,
        http_transport=transport,
        resolve_host=PUBLIC_RESOLVER,
    )
    r_tech = await reg.execute("get_news", {"category": "tech", "limit": 2})
    assert r_tech.ok is True
    assert "重要新闻 1" in r_tech.content
    assert "第一条 & 摘要内容。" in r_tech.content
    assert "<p>" not in r_tech.content and "<b>" not in r_tech.content
    assert "2026-12-26 14:30" in r_tech.content  # converted to Asia/Shanghai
    assert len(r_tech.content) <= 1800
    assert "chinanews.com.cn/rss/it.xml" in seen_urls[-1]

    # Custom RSS SSRF & XXE guards
    for bad_rss in [
        "http://127.0.0.1:9000/rss.xml",
        "http://169.254.169.254/latest.xml",
        "https://redir.example.com/feed.xml",
        "https://xxe.example.com/feed.xml",
    ]:
        reg_bad = ToolRegistry(enabled=True)
        register_builtin_tools(
            reg_bad,
            time_enabled=False,
            news_enabled=True,
            news_rss_url=bad_rss,
            http_transport=transport,
            resolve_host=PUBLIC_RESOLVER,
        )
        rb = await reg_bad.execute("get_news", {"category": "general"})
        assert rb.ok is False, f"Expected custom RSS guard to fail for {bad_rss}"


def test_yaml_templates_enable_three_new_tools_by_default() -> None:
    for name in ("talkalive.example.yaml", "talkalive.gpu.yaml"):
        cfg = load_config(REPO_ROOT / "config" / name)
        assert cfg.tools.enabled is True
        assert cfg.tools.builtins.web_search.enabled is True
        assert cfg.tools.builtins.web_search.provider == "auto"
        assert cfg.tools.builtins.get_weather.enabled is True
        assert cfg.tools.builtins.get_weather.provider == "open_meteo"
        assert cfg.tools.builtins.get_news.enabled is True


def test_config_schema_secret_isolation_and_hot_reload(tmp_path: Path) -> None:
    schema_fields = {f.key: f for f in BuiltinToolProvider.config_schema}
    for key in (
        "web_search_enabled",
        "web_search_provider",
        "web_search_api_key",
        "searxng_url",
        "weather_enabled",
        "weather_provider",
        "weather_api_key",
        "weather_api_host",
        "news_enabled",
        "news_rss_url",
    ):
        assert key in schema_fields, f"Missing schema field {key}"
    assert schema_fields["web_search_api_key"].secret is True
    assert schema_fields["weather_api_key"].secret is True

    db_path = tmp_path / "tools_test.db"
    cfg = load_config(REPO_ROOT / "config" / "talkalive.example.yaml")
    cfg.admin.db_path = str(db_path)
    cfg.admin.admin_token = "test-admin-tok"
    app = create_app(cfg)
    headers = {"X-Admin-Token": "test-admin-tok"}

    with TestClient(app) as client:
        # SSRF URL validation via Admin API
        bad_resp = client.post(
            "/api/v1/admin/model-configs",
            headers=headers,
            json={
                "slot": "tools",
                "provider_id": "default",
                "name": "Bad SearXNG",
                "mode": "local",
                "params": {"searxng_url": "http://169.254.169.254/search"},
            },
        )
        assert bad_resp.status_code == 422

        bad_host = client.post(
            "/api/v1/admin/model-configs",
            headers=headers,
            json={
                "slot": "tools",
                "provider_id": "default",
                "name": "Bad QWeather Host",
                "mode": "local",
                "params": {"weather_api_host": "http://127.0.0.1:8000"},
            },
        )
        assert bad_host.status_code == 422

        # Save tools config with memory-only secrets and set default
        create_resp = client.post(
            "/api/v1/admin/model-configs",
            headers=headers,
            json={
                "slot": "tools",
                "provider_id": "default",
                "name": "增强工具集",
                "mode": "local",
                "is_enabled": True,
                "is_default": True,
                "params": {
                    "time_enabled": True,
                    "timezone": "Asia/Shanghai",
                    "web_search_enabled": True,
                    "web_search_provider": "tavily",
                    "web_search_api_key": "tvly-ram-only-secret",
                    "weather_enabled": False,
                    "weather_provider": "qweather",
                    "weather_api_key": "qw-ram-only-secret",
                    "weather_api_host": "abc.qweatherapi.com",
                    "news_enabled": True,
                },
            },
        )
        assert create_resp.status_code == 201
        created = create_resp.json()["model_config"]
        cid = created["id"]
        assert "tvly-ram-only-secret" not in json.dumps(created)
        assert "qw-ram-only-secret" not in json.dumps(created)
        assert created["has_secret"] is True
        assert created["secret_source"] == "memory"

        # Verify SQLite does NOT contain plaintext secrets
        con = sqlite3.connect(str(db_path))
        row_json = con.execute("SELECT params_json FROM model_configs WHERE id = ?", (cid,)).fetchone()[0]
        con.close()
        assert "tvly-ram-only-secret" not in row_json
        assert "qw-ram-only-secret" not in row_json

        # Verify hot reload took effect immediately on state.tools
        tool_names = [s.name for s in app.state.runtime.tools.schemas()]
        assert "get_current_time" in tool_names
        assert "web_search" in tool_names
        assert "get_news" in tool_names
        assert "get_weather" not in tool_names

        # Update to toggle weather on and news off
        upd_resp = client.put(
            f"/api/v1/admin/model-configs/{cid}",
            headers=headers,
            json={"params": {**created["params"], "weather_enabled": True, "news_enabled": False}},
        )
        assert upd_resp.status_code == 200
        tool_names2 = [s.name for s in app.state.runtime.tools.schemas()]
        assert "get_weather" in tool_names2
        assert "get_news" not in tool_names2
        # Secrets still preserved in RAM after params update without re-sending them
        assert app.state.runtime.secret_store.get_field(cid, "web_search_api_key") == "tvly-ram-only-secret"
        assert app.state.runtime.secret_store.get_field(cid, "weather_api_key") == "qw-ram-only-secret"


@pytest.mark.asyncio
async def test_web_search_auto_keyless_prefers_gnews_for_news_and_bing_fallback() -> None:
    gnews_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Google News</title>
      <item>
        <title>AI 新模型发布 - 36Kr</title>
        <link>https://news.google.com/rss/articles/abc</link>
        <pubDate>Sat, 26 Dec 2026 06:00:00 GMT</pubDate>
        <source url="https://36kr.com">36Kr</source>
      </item>
    </channel></rss>"""
    bing_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>必应</title>
      <item>
        <title>TalkAlive Docs</title>
        <link>https://example.com/docs</link>
        <description>Real-time digital human runtime.</description>
        <pubDate>Sat, 26 Dec 2026 05:00:00 GMT</pubDate>
      </item>
    </channel></rss>"""

    seen: list[str] = []

    def news_handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.host or "")
        if req.url.host == "news.google.com":
            assert req.url.params.get("hl") == "zh-CN"
            return httpx.Response(200, text=gnews_xml, headers={"content-type": "application/xml"})
        return httpx.Response(202, text="<div class='anomaly-modal'></div>")

    reg_news = ToolRegistry(enabled=True)
    register_builtin_tools(
        reg_news,
        time_enabled=False,
        web_search_enabled=True,
        web_search_provider="auto",
        http_transport=httpx.MockTransport(news_handler),
    )
    r_news = await reg_news.execute("web_search", {"query": "今天的ai"})
    assert r_news.ok is True
    assert "Google News RSS" in r_news.content
    assert "AI 新模型发布" in r_news.content
    assert "来源：36Kr" in r_news.content
    assert "2026-12-26 14:00" in r_news.content
    assert seen[0] == "news.google.com"

    # General query tries Bing CN RSS first
    seen.clear()

    def bing_ok_handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.host or "")
        if req.url.host == "cn.bing.com":
            return httpx.Response(200, text=bing_xml, headers={"content-type": "application/xml"})
        return httpx.Response(404)

    reg_bing = ToolRegistry(enabled=True)
    register_builtin_tools(
        reg_bing,
        time_enabled=False,
        web_search_enabled=True,
        web_search_provider="auto",
        http_transport=httpx.MockTransport(bing_ok_handler),
    )
    r_gen = await reg_bing.execute("web_search", {"query": "TalkAlive runtime"})
    assert r_gen.ok is True
    assert "Bing RSS" in r_gen.content
    assert "TalkAlive Docs" in r_gen.content
    assert seen[0] == "cn.bing.com"

    # When Bing CN RSS times out, auto_keyless falls back cleanly to Google News RSS
    seen.clear()

    def bing_timeout_handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.host or "")
        if req.url.host == "cn.bing.com":
            raise httpx.ReadTimeout("bing stalled")
        if req.url.host == "news.google.com":
            assert req.url.params.get("hl") == "en-US"
            return httpx.Response(200, text=gnews_xml, headers={"content-type": "application/xml"})
        return httpx.Response(202, text="<div class='anomaly-modal'></div>")

    reg_fb = ToolRegistry(enabled=True)
    register_builtin_tools(
        reg_fb,
        time_enabled=False,
        web_search_enabled=True,
        web_search_provider="auto",
        http_transport=httpx.MockTransport(bing_timeout_handler),
    )
    r_fb = await reg_fb.execute("web_search", {"query": "OpenAI"})
    assert r_fb.ok is True
    assert "Google News RSS" in r_fb.content
    assert seen[:2] == ["cn.bing.com", "news.google.com"]


@pytest.mark.asyncio
async def test_get_news_tech_falls_back_to_ithome_when_chinanews_empty() -> None:
    empty_xml = """<?xml version="1.0" encoding="utf-8"?>
    <rss version="2.0"><channel><title>中新网IT新闻</title></channel></rss>"""
    ithome_xml = """<?xml version="1.0" encoding="utf-8"?>
    <rss version="2.0"><channel><title>IT之家</title>
      <item>
        <title>IT之家科技快讯</title>
        <description><![CDATA[<p>最新 AI 芯片动态。</p>]]></description>
        <pubDate>Sat, 26 Dec 2026 08:00:00 GMT</pubDate>
      </item>
    </channel></rss>"""

    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        if "chinanews.com.cn" in str(req.url):
            return httpx.Response(200, text=empty_xml, headers={"content-type": "application/xml"})
        return httpx.Response(200, text=ithome_xml, headers={"content-type": "application/xml"})

    reg = ToolRegistry(enabled=True)
    register_builtin_tools(
        reg,
        time_enabled=False,
        news_enabled=True,
        http_transport=httpx.MockTransport(handler),
    )
    res = await reg.execute("get_news", {"category": "tech", "limit": 2})
    assert res.ok is True
    assert "IT之家 · tech" in res.content
    assert "IT之家科技快讯" in res.content
    assert "最新 AI 芯片动态。" in res.content
    assert any("chinanews.com.cn/rss/it.xml" in u for u in seen)
    assert any("ithome.com/rss/" in u for u in seen)
