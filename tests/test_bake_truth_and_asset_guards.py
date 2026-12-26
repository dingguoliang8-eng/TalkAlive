"""TDD tests for P0/P1/P2: real Worker bake truth, disabled-asset guards, and orphan cleanup."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from runtime.admin.bake_scheduler import _build_worker_states_payload, fetch_worker_baked_avatar_ids
from runtime.config import load_config
from runtime.db.store import StudioStore
from runtime.demo_avatars import merge_db_demo_avatars
from runtime.server import create_app


def _make_client(tmp_path: Path, monkeypatch) -> TestClient:
    monkeypatch.delenv("TALKALIVE_ADMIN_TOKEN", raising=False)
    monkeypatch.setenv("TALKALIVE_DB_PATH", str(tmp_path / "talkalive.db"))
    monkeypatch.setenv("LIPSYNC_BACKEND", "mock")
    cfg = load_config()
    return TestClient(create_app(cfg))


def _install_fake_worker_http(
    monkeypatch,
    *,
    worker_avatars: list[dict[str, Any]] | None = None,
    error: Exception | None = None,
) -> dict[str, Any]:
    """Intercept httpx.AsyncClient used inside bake_scheduler to observe call count, headers, and trust_env."""
    stats: dict[str, Any] = {"calls": 0, "urls": [], "headers": [], "trust_envs": [], "timeouts": []}

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            self._trust_env = bool(kwargs.get("trust_env"))
            self._timeout = kwargs.get("timeout")

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def aclose(self):
            return None

        async def get(self, url: str, headers: dict[str, str] | None = None):
            stats["calls"] += 1
            stats["urls"].append(url)
            stats["headers"].append(dict(headers or {}))
            stats["trust_envs"].append(self._trust_env)
            stats["timeouts"].append(self._timeout)
            if error is not None:
                raise error

            class _Resp:
                status_code = 200

                def raise_for_status(self):
                    return None

                def json(self):
                    return {
                        "code": 0,
                        "msg": "ok",
                        "data": {"avatars": list(worker_avatars or [])},
                    }

            return _Resp()

    monkeypatch.setattr("runtime.admin.bake_scheduler.httpx.AsyncClient", _FakeAsyncClient)
    return stats


def test_p0_bake_jobs_and_avatars_list_query_worker_real_baked_state_no_n_plus_1(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("TALKALIVE_WORKER_TOKEN", "wk-tok-check")
    worker_items = [
        {"avatar_id": f"demo_{s}", "model": "musetalk"}
        for s in ("idle", "welcome", "thinking", "explain_base", "explain_left", "explain_right", "explain", "happy", "nod")
    ] + [
        {"avatar_id": "demo_male_idle", "model": "musetalk"},
        {"avatar_id": "demo_male_welcome", "model": "musetalk"},
        {"avatar_id": "demo_male_nod", "model": "musetalk"},
    ]
    stats = _install_fake_worker_http(monkeypatch, worker_avatars=worker_items)

    with _make_client(tmp_path, monkeypatch) as client:
        rt_state = client.app.state.runtime
        rt_state.runtime_mode = {"mode": "gpu", "effective_backend": "musetalk-1.5"}
        rt_state.config.lipsync.livetalking.base_url = "http://127.0.0.1:8010"

        # 1. GET /api/v1/admin/avatars MUST make exactly ONE batch request to Worker /api/avatars (no N+1)
        list_resp = client.get("/api/v1/admin/avatars")
        assert list_resp.status_code == 200, list_resp.text
        assert stats["calls"] == 1, f"Expected 1 batch Worker call, got {stats['calls']}"
        assert stats["urls"][0] == "http://127.0.0.1:8010/api/avatars"
        assert stats["trust_envs"][0] is False  # loopback bypasses proxy env
        assert stats["headers"][0].get("X-Worker-Token") == "wk-tok-check"
        assert stats["timeouts"][0] == 1.5

        body = list_resp.json()
        by_key = {a["avatar_key"]: a for a in body["avatars"]}

        female = by_key["female"]
        assert female["worker_baked_state"] == "ready"
        assert female["needs_bake"] is False
        assert female["effective_enabled"] is True

        male = by_key["male"]
        assert male["worker_baked_state"] == "partial"
        assert male["needs_bake"] is True
        assert male["effective_enabled"] is False

        if "qwen-showroom" in by_key:
            qsr = by_key["qwen-showroom"]
            assert qsr["worker_baked_state"] == "unbaked"
            assert qsr["needs_bake"] is True
            assert qsr["effective_enabled"] is False

        # 2. GET /api/v1/admin/avatars/{id}/bake-jobs filters strictly to this avatar's manifest states
        bj_male = client.get(f"/api/v1/admin/avatars/{male['id']}/bake-jobs")
        assert bj_male.status_code == 200, bj_male.text
        m_data = bj_male.json()
        assert m_data["worker_online"] is True
        assert m_data["worker_baked_known"] is True
        assert m_data["worker_baked_ids"] == ["demo_male_idle", "demo_male_welcome", "demo_male_nod"]
        assert all(aid.startswith("demo_male_") for aid in m_data["worker_baked_ids"])

        bj_female = client.get(f"/api/v1/admin/avatars/{female['id']}/bake-jobs")
        assert bj_female.status_code == 200, bj_female.text
        f_data = bj_female.json()
        assert f_data["worker_online"] is True
        assert f_data["worker_baked_known"] is True
        assert len(f_data["worker_baked_ids"]) == 9

        # 3. Builtin avatar bake & single-state bake are NOT blocked by read-only and resolve real video paths
        captured: list[dict[str, Any]] = []

        async def _fake_monitor(**kwargs):
            captured.append(kwargs)

        monkeypatch.setattr("runtime.admin.routes.run_bake_job_monitor", _fake_monitor)
        bake_single = client.post(
            f"/api/v1/admin/avatars/{male['id']}/bake",
            json={"engine": "musetalk", "states": ["thinking"]},
        )
        assert bake_single.status_code == 202, bake_single.text
        assert len(captured) == 1
        sp = captured[0]["states_payload"]
        assert len(sp) == 1
        assert sp[0]["state_id"] == "thinking"
        assert sp[0]["avatar_id"] == "demo_male_thinking"
        assert sp[0]["video_path"] and Path(sp[0]["video_path"]).is_file()


def test_p0_bake_jobs_graceful_degradation_mock_and_worker_offline(
    tmp_path: Path, monkeypatch
) -> None:
    stats = _install_fake_worker_http(monkeypatch, error=httpx.ConnectTimeout("worker timed out"))

    with _make_client(tmp_path, monkeypatch) as client:
        avatars = client.get("/api/v1/admin/avatars").json()["avatars"]
        # Mock mode must NOT issue network call and must preserve mock rehearsal (needs_bake=False)
        assert stats["calls"] == 0
        male = next(a for a in avatars if a["avatar_key"] == "male")
        assert male["worker_baked_state"] == "unknown"
        assert male["needs_bake"] is False
        assert male["effective_enabled"] is True

        bj_mock = client.get(f"/api/v1/admin/avatars/{male['id']}/bake-jobs")
        assert bj_mock.status_code == 200
        assert stats["calls"] == 0
        assert bj_mock.json()["worker_online"] is False
        assert bj_mock.json()["worker_baked_known"] is False
        assert bj_mock.json()["worker_baked_ids"] == []

        # GPU mode with Worker timeout/offline must degrade cleanly without 500
        rt_state = client.app.state.runtime
        rt_state.runtime_mode = {"mode": "gpu", "effective_backend": "musetalk-1.5"}
        rt_state.config.lipsync.livetalking.base_url = "http://127.0.0.1:8010"

        bj_off = client.get(f"/api/v1/admin/avatars/{male['id']}/bake-jobs")
        assert bj_off.status_code == 200
        assert stats["calls"] == 1
        assert bj_off.json()["worker_online"] is False
        assert bj_off.json()["worker_baked_known"] is False
        assert bj_off.json()["worker_baked_ids"] == []

        list_off = client.get("/api/v1/admin/avatars")
        assert list_off.status_code == 200
        male_off = next(a for a in list_off.json()["avatars"] if a["avatar_key"] == "male")
        assert male_off["worker_baked_state"] == "unknown"
        assert male_off["needs_bake"] is False


def test_p0_merge_db_demo_avatars_excludes_disabled_builtin_avatars(
    tmp_path: Path, monkeypatch
) -> None:
    with _make_client(tmp_path, monkeypatch) as client:
        st_before = client.get("/api/v1/status").json()
        assert "male" in st_before["demo_avatars"]
        assert "male" in st_before["available_avatars"]

        avatars = client.get("/api/v1/admin/avatars").json()["avatars"]
        male = next(a for a in avatars if a["avatar_key"] == "male")
        dis = client.patch(f"/api/v1/admin/avatars/{male['id']}", json={"is_enabled": False})
        assert dis.status_code == 200, dis.text
        assert dis.json()["avatar"]["is_enabled"] is False

        # Direct helper + /api/v1/status both exclude disabled builtin avatar
        merged = merge_db_demo_avatars(client.app.state.runtime.store)
        assert "male" not in merged
        assert "female" in merged

        st_after = client.get("/api/v1/status").json()
        assert "male" not in st_after["demo_avatars"]
        assert "male" not in st_after["available_avatars"]
        assert "female" in st_after["demo_avatars"]


def test_p0_avatar_in_use_disable_block_and_role_disabled_or_unbaked_avatar_guards(
    tmp_path: Path, monkeypatch
) -> None:
    with _make_client(tmp_path, monkeypatch) as client:
        roles = client.get("/api/v1/admin/roles").json()["roles"]
        default_role = roles[0]
        voices = client.get("/api/v1/admin/voices").json()["voices"]
        avatars = client.get("/api/v1/admin/avatars").json()["avatars"]
        female = next(a for a in avatars if a["avatar_key"] == "female")
        male = next(a for a in avatars if a["avatar_key"] == "male")

        # 1. Disabling avatar referenced by default role -> 409 AVATAR_IN_USE
        blocked = client.patch(f"/api/v1/admin/avatars/{female['id']}", json={"is_enabled": False})
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["code"] == "AVATAR_IN_USE"

        # 2. Disabling unused avatar succeeds, then role create/update switching to it returns 422 AVATAR_DISABLED
        ok_dis = client.patch(f"/api/v1/admin/avatars/{male['id']}", json={"is_enabled": False})
        assert ok_dis.status_code == 200, ok_dis.text

        c_err = client.post(
            "/api/v1/admin/roles",
            json={
                "name": "禁用形象测试角色",
                "avatar_id": male["id"],
                "voice_id": voices[0]["id"],
                "system_prompt": "hello",
            },
        )
        assert c_err.status_code == 422, c_err.text
        assert c_err.json()["code"] == "AVATAR_DISABLED"

        u_err = client.put(
            f"/api/v1/admin/roles/{default_role['id']}",
            json={"avatar_id": male["id"]},
        )
        assert u_err.status_code == 422, u_err.text
        assert u_err.json()["code"] == "AVATAR_DISABLED"

        # 3. Historical preservation: if a role already binds an avatar that is later disabled in DB,
        # renaming that role WITHOUT changing avatar_id must still succeed
        client.patch(f"/api/v1/admin/avatars/{male['id']}", json={"is_enabled": True})
        r_created = client.post(
            "/api/v1/admin/roles",
            json={
                "name": "历史绑定角色",
                "avatar_id": male["id"],
                "voice_id": voices[0]["id"],
                "system_prompt": "hello",
            },
        )
        assert r_created.status_code == 201, r_created.text
        hist_role = r_created.json()["role"]

        # Simulate pre-existing historical disabled avatar row directly in SQLite
        store = client.app.state.runtime.store
        with store._lock:
            store._connect().execute("UPDATE avatars SET is_enabled = 0 WHERE id = ?", (male["id"],))
            store._connect().commit()

        keep_ok = client.put(
            f"/api/v1/admin/roles/{hist_role['id']}",
            json={"name": "历史绑定角色-改名", "avatar_id": male["id"]},
        )
        assert keep_ok.status_code == 200, keep_ok.text
        assert keep_ok.json()["role"]["name"] == "历史绑定角色-改名"

        # 4. GPU mode + Worker online + unbaked avatar -> POST /roles blocked with 422 AVATAR_NEEDS_BAKE
        with store._lock:
            store._connect().execute("UPDATE avatars SET is_enabled = 1 WHERE id = ?", (male["id"],))
            store._connect().commit()
        _install_fake_worker_http(
            monkeypatch,
            worker_avatars=[{"avatar_id": "demo_idle", "model": "musetalk"}],
        )
        rt_state = client.app.state.runtime
        rt_state.runtime_mode = {"mode": "gpu", "effective_backend": "musetalk-1.5"}
        rt_state.config.lipsync.livetalking.base_url = "http://127.0.0.1:8010"

        unbaked_err = client.post(
            "/api/v1/admin/roles",
            json={
                "name": "未烘焙形象测试角色",
                "avatar_id": male["id"],
                "voice_id": voices[0]["id"],
                "system_prompt": "hello",
            },
        )
        assert unbaked_err.status_code == 422, unbaked_err.text
        assert unbaked_err.json()["code"] == "AVATAR_NEEDS_BAKE"


def test_p1_default_role_cannot_be_disabled(tmp_path: Path, monkeypatch) -> None:
    with _make_client(tmp_path, monkeypatch) as client:
        roles = client.get("/api/v1/admin/roles").json()["roles"]
        default_role = next(r for r in roles if r["is_default"])

        resp = client.put(
            f"/api/v1/admin/roles/{default_role['id']}",
            json={"is_enabled": False},
        )
        assert resp.status_code == 422, resp.text
        assert "默认角色不能停用" in resp.json()["message"]

        # Non-default role can be disabled cleanly
        avatars = client.get("/api/v1/admin/avatars").json()["avatars"]
        voices = client.get("/api/v1/admin/voices").json()["voices"]
        r2 = client.post(
            "/api/v1/admin/roles",
            json={
                "name": "普通角色",
                "avatar_id": avatars[0]["id"],
                "voice_id": voices[0]["id"],
                "system_prompt": "hello",
            },
        ).json()["role"]
        dis_ok = client.put(f"/api/v1/admin/roles/{r2['id']}", json={"is_enabled": False})
        assert dis_ok.status_code == 200
        assert dis_ok.json()["role"]["is_enabled"] is False


def test_p1_voice_and_kb_disable_in_use_and_role_binding_guards(
    tmp_path: Path, monkeypatch
) -> None:
    with _make_client(tmp_path, monkeypatch) as client:
        roles = client.get("/api/v1/admin/roles").json()["roles"]
        default_role = roles[0]
        avatars = client.get("/api/v1/admin/avatars").json()["avatars"]
        voices = client.get("/api/v1/admin/voices").json()["voices"]
        used_voice_id = default_role["voice_id"]
        unused_voice = next(v for v in voices if v["id"] != used_voice_id)

        # 1. Disabling voice referenced by role -> 409 VOICE_IN_USE
        v_blocked = client.put(f"/api/v1/admin/voices/{used_voice_id}", json={"is_enabled": False})
        assert v_blocked.status_code == 409, v_blocked.text
        assert v_blocked.json()["code"] == "VOICE_IN_USE"

        # 2. Disabling unused voice -> 200; selecting it on create/update role -> 422 VOICE_DISABLED
        v_ok = client.put(f"/api/v1/admin/voices/{unused_voice['id']}", json={"is_enabled": False})
        assert v_ok.status_code == 200, v_ok.text

        rc_v = client.post(
            "/api/v1/admin/roles",
            json={
                "name": "停用音色测试",
                "avatar_id": avatars[0]["id"],
                "voice_id": unused_voice["id"],
                "system_prompt": "hi",
            },
        )
        assert rc_v.status_code == 422, rc_v.text
        assert rc_v.json()["code"] == "VOICE_DISABLED"

        ru_v = client.put(
            f"/api/v1/admin/roles/{default_role['id']}",
            json={"voice_id": unused_voice["id"]},
        )
        assert ru_v.status_code == 422, ru_v.text
        assert ru_v.json()["code"] == "VOICE_DISABLED"

        # 3. Knowledge base guards
        kb1 = client.post("/api/v1/admin/knowledge-bases", json={"name": "KB1"}).json()["knowledge_base"]
        kb2 = client.post("/api/v1/admin/knowledge-bases", json={"name": "KB2"}).json()["knowledge_base"]
        kb3 = client.post("/api/v1/admin/knowledge-bases", json={"name": "KB3"}).json()["knowledge_base"]

        # Bind kb1 & kb2 to default role
        bind_ok = client.put(
            f"/api/v1/admin/roles/{default_role['id']}",
            json={"knowledge_bindings": [{"type": "local", "id": kb1["id"]}, {"type": "local", "id": kb2["id"]}]},
        )
        assert bind_ok.status_code == 200, bind_ok.text

        # Disabling kb1 or kb2 (both referenced in knowledge_bindings) -> 409 KB_IN_USE
        kb1_blk = client.put(f"/api/v1/admin/knowledge-bases/{kb1['id']}", json={"is_enabled": False})
        assert kb1_blk.status_code == 409, kb1_blk.text
        assert kb1_blk.json()["code"] == "KB_IN_USE"

        kb2_blk = client.put(f"/api/v1/admin/knowledge-bases/{kb2['id']}", json={"is_enabled": False})
        assert kb2_blk.status_code == 409, kb2_blk.text
        assert kb2_blk.json()["code"] == "KB_IN_USE"

        # Disabling unused kb3 -> 200; adding kb3 to role -> 422 KB_DISABLED
        kb3_dis = client.put(f"/api/v1/admin/knowledge-bases/{kb3['id']}", json={"is_enabled": False})
        assert kb3_dis.status_code == 200

        rc_kb = client.post(
            "/api/v1/admin/roles",
            json={
                "name": "停用KB新建测试",
                "avatar_id": avatars[0]["id"],
                "voice_id": used_voice_id,
                "knowledge_base_id": kb3["id"],
                "system_prompt": "hi",
            },
        )
        assert rc_kb.status_code == 422, rc_kb.text
        assert rc_kb.json()["code"] == "KB_DISABLED"

        ru_kb = client.put(
            f"/api/v1/admin/roles/{default_role['id']}",
            json={"knowledge_bindings": [{"type": "local", "id": kb1["id"]}, {"type": "local", "id": kb3["id"]}]},
        )
        assert ru_kb.status_code == 422, ru_kb.text
        assert ru_kb.json()["code"] == "KB_DISABLED"

        # 4. Historical preservation for disabled KB already bound on role
        store = client.app.state.runtime.store
        with store._lock:
            store._connect().execute("UPDATE knowledge_bases SET is_enabled = 0 WHERE id = ?", (kb1["id"],))
            store._connect().commit()
        keep_kb_ok = client.put(
            f"/api/v1/admin/roles/{default_role['id']}",
            json={
                "name": default_role["name"],
                "knowledge_bindings": [{"type": "local", "id": kb1["id"]}, {"type": "local", "id": kb2["id"]}],
            },
        )
        assert keep_kb_ok.status_code == 200, keep_kb_ok.text


def test_p1_delete_kb_cleans_orphan_bindings_and_shifts_primary(
    tmp_path: Path, monkeypatch
) -> None:
    with _make_client(tmp_path, monkeypatch) as client:
        default_role = client.get("/api/v1/admin/roles").json()["roles"][0]
        kb1 = client.post("/api/v1/admin/knowledge-bases", json={"name": "OrphanKB1"}).json()["knowledge_base"]
        kb2 = client.post("/api/v1/admin/knowledge-bases", json={"name": "OrphanKB2"}).json()["knowledge_base"]

        bind = client.put(
            f"/api/v1/admin/roles/{default_role['id']}",
            json={"knowledge_bindings": [{"type": "local", "id": kb1["id"]}, {"type": "local", "id": kb2["id"]}]},
        )
        assert bind.status_code == 200
        assert bind.json()["role"]["knowledge_base_id"] == kb1["id"]

        # Delete kb1 -> orphan entry removed and knowledge_base_id shifts to kb2
        del1 = client.delete(f"/api/v1/admin/knowledge-bases/{kb1['id']}")
        assert del1.status_code == 200, del1.text
        r_after_1 = client.get(f"/api/v1/admin/roles/{default_role['id']}").json()["role"]
        assert r_after_1["knowledge_base_id"] == kb2["id"]
        assert r_after_1["knowledge_bindings"] == [{"type": "local", "id": kb2["id"]}]

        # Delete kb2 -> knowledge_base_id becomes None and knowledge_bindings becomes []
        del2 = client.delete(f"/api/v1/admin/knowledge-bases/{kb2['id']}")
        assert del2.status_code == 200, del2.text
        r_after_2 = client.get(f"/api/v1/admin/roles/{default_role['id']}").json()["role"]
        assert r_after_2["knowledge_base_id"] is None
        assert r_after_2["knowledge_bindings"] == []


def test_p1_device_cannot_bind_or_assign_disabled_role(tmp_path: Path, monkeypatch) -> None:
    with _make_client(tmp_path, monkeypatch) as client:
        avatars = client.get("/api/v1/admin/avatars").json()["avatars"]
        voices = client.get("/api/v1/admin/voices").json()["voices"]
        default_role = client.get("/api/v1/admin/roles").json()["roles"][0]

        r_dis = client.post(
            "/api/v1/admin/roles",
            json={
                "name": "待停用角色",
                "avatar_id": avatars[0]["id"],
                "voice_id": voices[0]["id"],
                "system_prompt": "hi",
                "is_enabled": False,
            },
        ).json()["role"]

        # Create device bound to disabled role -> 422 ROLE_DISABLED
        dc_err = client.post(
            "/api/v1/admin/devices",
            json={"device_name": "Kiosk-Bad", "device_type": "web_kiosk", "role_id": r_dis["id"]},
        )
        assert dc_err.status_code == 422, dc_err.text
        assert dc_err.json()["code"] == "ROLE_DISABLED"

        # Create device bound to enabled default role -> 201
        dc_ok = client.post(
            "/api/v1/admin/devices",
            json={"device_name": "Kiosk-Good", "device_type": "web_kiosk", "role_id": default_role["id"]},
        )
        assert dc_ok.status_code == 201, dc_ok.text
        dev_id = dc_ok.json()["device"]["id"]

        # Assign disabled role to existing device -> 422 ROLE_DISABLED
        assign_err = client.post(
            f"/api/v1/admin/devices/{dev_id}/role",
            json={"role_id": r_dis["id"]},
        )
        assert assign_err.status_code == 422, assign_err.text
        assert assign_err.json()["code"] == "ROLE_DISABLED"


def test_p2_default_model_config_cannot_be_deleted(tmp_path: Path, monkeypatch) -> None:
    with _make_client(tmp_path, monkeypatch) as client:
        default_llm = client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "llm",
                "provider_id": "openai_compat",
                "name": "Default LLM",
                "params": {"base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini"},
                "is_default": True,
            },
        ).json()["model_config"]
        assert default_llm["is_default"] is True

        del_def = client.delete(f"/api/v1/admin/model-configs/{default_llm['id']}")
        assert del_def.status_code == 422, del_def.text
        assert "默认模型配置不能直接删除" in del_def.json()["message"]

        # Non-default model config can still be deleted cleanly
        extra = client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "llm",
                "provider_id": "openai_compat",
                "name": "Extra LLM",
                "params": {"base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini"},
            },
        ).json()["model_config"]
        del_ok = client.delete(f"/api/v1/admin/model-configs/{extra['id']}")
        assert del_ok.status_code == 200


def test_gpu_stage_status_and_avatars_filter_unbaked_while_mock_keeps_all(
    tmp_path: Path, monkeypatch
) -> None:
    worker_items = [
        {"avatar_id": f"demo_{s}", "model": "musetalk"}
        for s in ("idle", "welcome", "thinking", "explain_base", "explain_left", "explain_right", "explain", "happy", "nod")
    ]
    stats = _install_fake_worker_http(monkeypatch, worker_avatars=worker_items)

    with _make_client(tmp_path, monkeypatch) as client:
        rt_state = client.app.state.runtime

        # 1. Mock mode: zero Worker calls, all enabled avatars remain selectable
        st_mock = client.get("/api/v1/status").json()
        assert stats["calls"] == 0
        assert "female" in st_mock["available_avatars"]
        assert "male" in st_mock["available_avatars"]
        assert st_mock["demo_avatars"]["male"]["needs_bake"] is False

        # 2. GPU mode: 1 batch Worker call; unbaked realistic avatars flagged needs_bake=True & excluded from available_avatars
        rt_state.runtime_mode = {"mode": "gpu", "effective_backend": "musetalk-1.5"}
        rt_state.config.lipsync.livetalking.base_url = "http://127.0.0.1:8010"

        st_gpu = client.get("/api/v1/status").json()
        assert stats["calls"] == 1
        assert "female" in st_gpu["available_avatars"]
        assert "male" not in st_gpu["available_avatars"]
        assert st_gpu["demo_avatars"]["female"]["needs_bake"] is False
        assert st_gpu["demo_avatars"]["female"]["effective_enabled"] is True
        assert st_gpu["demo_avatars"]["male"]["needs_bake"] is True
        assert st_gpu["demo_avatars"]["male"]["effective_enabled"] is False
        if "stylized_3d" in st_gpu["demo_avatars"]:
            # Zero-bake 3D avatar remains available in GPU mode
            assert "stylized_3d" in st_gpu["available_avatars"]
            assert st_gpu["demo_avatars"]["stylized_3d"]["needs_bake"] is False

        av_gpu = client.get("/api/v1/avatars").json()
        assert "female" in av_gpu["available"]
        assert "male" not in av_gpu["available"]
        assert av_gpu["avatars"]["male"]["needs_bake"] is True

        # 3. Switching a live GPU session to a zero-bake 3D avatar degrades cleanly to local mock (no error, no degraded=True)
        sid = client.post("/api/v1/session", json={"backend": "mock"}).json()["session_id"]
        rec = rt_state.sessions[sid]
        rec.lipsync.backend = "musetalk-1.5"
        if "stylized_3d" in st_gpu["demo_avatars"]:
            idle_3d = st_gpu["demo_avatars"]["stylized_3d"]["states"]["idle"]["avatar_id"]
            assert rt_state.is_zero_bake_avatar_id(idle_3d) is True
            sw = client.post(
                f"/api/v1/session/{sid}/avatar",
                json={"avatar_id": idle_3d, "immediate": True},
            )
            assert sw.status_code == 200, sw.text
            sw_body = sw.json()
            assert sw_body["avatar_id"] == idle_3d
            assert sw_body["degraded"] is False
            assert sw_body["skipped"] is False
            assert sw_body["reason"] == "zero_bake_local_mode"
            assert rt_state.sessions[sid].lipsync.backend == "mock"
