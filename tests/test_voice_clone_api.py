"""TDD tests for capability-driven voice cloning API, security guards, deletion cleanup, and runtime isolation."""

from __future__ import annotations

import asyncio
import io
import json
import sqlite3
import struct
import wave
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from runtime.admin.security import ADMIN_TOKEN_HEADER_NAME
from runtime.config import load_config
from runtime.providers.tts.base import BaseTTSProvider
from runtime.providers.tts.clone_common import DEFAULT_MAX_REF_AUDIO_BYTES, TTSProviderError
from runtime.providers.tts.edge_tts import EdgeTTSProvider
from runtime.providers.tts.f5_tts import F5TTSProvider
from runtime.providers.tts.off import OffTTSProvider
from runtime.providers.tts.openai_tts import OpenAITTSProvider
from runtime.providers.tts.qwen3_tts import Qwen3TTSProvider
from runtime.server import create_app


def _make_wav_bytes(duration_ms: int = 100, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    n_samples = max(1, (sample_rate * duration_ms) // 1000)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = struct.pack("<" + "h" * n_samples, *([0] * n_samples))
        wf.writeframes(frames)
    return buf.getvalue()


def _make_client(tmp_path: Path, *, admin_token: str = "", monkeypatch=None) -> TestClient:
    if monkeypatch is not None:
        monkeypatch.setenv("TALKALIVE_DB_PATH", str(tmp_path / "talkalive.db"))
        if admin_token:
            monkeypatch.setenv("TALKALIVE_ADMIN_TOKEN", admin_token)
        else:
            monkeypatch.delenv("TALKALIVE_ADMIN_TOKEN", raising=False)
    cfg = load_config()
    cfg.admin.db_path = str(tmp_path / "talkalive.db")
    cfg.admin.admin_token = admin_token
    cfg.tts.enabled = False
    cfg.tts.provider = "off"
    cfg.asr.enabled = False
    cfg.asr.provider = "off"
    cfg.lipsync.backend = "mock"
    app = create_app(cfg)
    app.state.runtime.store.base_dir = Path(__file__).resolve().parent.parent
    return TestClient(app, base_url="http://127.0.0.1:8000")


def test_tts_provider_supports_voice_clone_flags_and_api_exposure(tmp_path: Path, monkeypatch) -> None:
    assert BaseTTSProvider.supports_voice_clone is False
    assert EdgeTTSProvider.supports_voice_clone is False
    assert OpenAITTSProvider.supports_voice_clone is False
    assert OffTTSProvider.supports_voice_clone is False
    assert F5TTSProvider.supports_voice_clone is True
    assert Qwen3TTSProvider.supports_voice_clone is True

    with _make_client(tmp_path, monkeypatch=monkeypatch) as client:
        # /api/v1/admin/providers
        prov_resp = client.get("/api/v1/admin/providers")
        assert prov_resp.status_code == 200
        tts_items = {item["id"]: item for item in prov_resp.json()["tts"]["items"]}
        assert tts_items["f5_tts"]["supports_voice_clone"] is True
        assert tts_items["qwen3_tts"]["supports_voice_clone"] is True
        assert tts_items["edge_tts"]["supports_voice_clone"] is False
        assert tts_items["openai_tts"]["supports_voice_clone"] is False
        assert tts_items["off"]["supports_voice_clone"] is False

        # /api/v1/admin/providers/schema
        schema_resp = client.get("/api/v1/admin/providers/schema")
        assert schema_resp.status_code == 200
        schema_tts = {item["provider_id"]: item for item in schema_resp.json()["schemas"]["tts"]}
        assert schema_tts["f5_tts"]["supports_voice_clone"] is True
        assert schema_tts["qwen3_tts"]["supports_voice_clone"] is True
        assert schema_tts["edge_tts"]["supports_voice_clone"] is False

        # /api/v1/admin/model-configs (seeded + created f5_tts instance)
        created = client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "tts",
                "provider_id": "f5_tts",
                "name": "本地 F5",
                "mode": "local",
                "params": {"base_url": "http://127.0.0.1:9880"},
                "is_enabled": True,
            },
        )
        assert created.status_code == 201, created.text
        assert created.json()["model_config"]["supports_voice_clone"] is True

        mc_list = client.get("/api/v1/admin/model-configs?slot=tts").json()["model_configs"]
        by_pid = {m["provider_id"]: m for m in mc_list}
        assert by_pid["f5_tts"]["supports_voice_clone"] is True
        assert by_pid["edge_tts"]["supports_voice_clone"] is False
        assert by_pid["off"]["supports_voice_clone"] is False


def test_voice_clone_upload_security_and_non_clone_rejection(tmp_path: Path, monkeypatch) -> None:
    wav_bytes = _make_wav_bytes()
    with _make_client(tmp_path, monkeypatch=monkeypatch) as client:
        ref_dir = tmp_path / "ref_audio"

        # Non-clone providers rejected with 400
        for bad_provider in ("edge_tts", "openai_tts", "off", "unknown_tts"):
            resp = client.post(
                "/api/v1/admin/voices/clone",
                data={"display_name": "测试音色", "provider": bad_provider},
                files={"audio": ("sample.wav", wav_bytes, "audio/wav")},
            )
            assert resp.status_code == 400, f"{bad_provider} should return 400, got {resp.status_code}: {resp.text}"

        # Empty/too-long display_name rejected with 400
        assert (
            client.post(
                "/api/v1/admin/voices/clone",
                data={"display_name": "   ", "provider": "f5_tts"},
                files={"audio": ("sample.wav", wav_bytes, "audio/wav")},
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/v1/admin/voices/clone",
                data={"display_name": "a" * 65, "provider": "f5_tts"},
                files={"audio": ("sample.wav", wav_bytes, "audio/wav")},
            ).status_code
            == 400
        )

        # Forged suffix rejected
        assert (
            client.post(
                "/api/v1/admin/voices/clone",
                data={"display_name": "坏后缀", "provider": "f5_tts"},
                files={"audio": ("payload.sh", wav_bytes, "audio/wav")},
            ).status_code
            == 400
        )

        # Path traversal filename rejected
        assert (
            client.post(
                "/api/v1/admin/voices/clone",
                data={"display_name": "穿越", "provider": "f5_tts"},
                files={"audio": ("../../escape.wav", wav_bytes, "audio/wav")},
            ).status_code
            == 400
        )

        # Disguised HTML/script with .wav extension rejected by magic-byte check
        assert (
            client.post(
                "/api/v1/admin/voices/clone",
                data={"display_name": "伪造音频", "provider": "f5_tts"},
                files={"audio": ("fake.wav", b"<html><script>alert(1)</script></html>", "audio/wav")},
            ).status_code
            == 400
        )

        # Oversized (> 10 MiB) rejected
        oversized = b"RIFF" + b"\x00\x00\x00\x00" + b"WAVE" + (b"\x00" * DEFAULT_MAX_REF_AUDIO_BYTES)
        big_resp = client.post(
            "/api/v1/admin/voices/clone",
            data={"display_name": "超大音频", "provider": "f5_tts"},
            files={"audio": ("big.wav", oversized, "audio/wav")},
        )
        assert big_resp.status_code == 413

        # Cross-origin blocked
        assert (
            client.post(
                "/api/v1/admin/voices/clone",
                data={"display_name": "跨站", "provider": "f5_tts"},
                files={"audio": ("sample.wav", wav_bytes, "audio/wav")},
                headers={"Origin": "https://evil.example.com"},
            ).status_code
            == 403
        )

        # Nothing written on rejected attempts
        if ref_dir.exists():
            assert list(ref_dir.iterdir()) == []

        # Valid WAV upload succeeds with 201 and stores UUID filename only
        ok = client.post(
            "/api/v1/admin/voices/clone",
            data={
                "display_name": "展厅女声克隆",
                "provider": "f5_tts",
                "ref_text": "你好，这是参考音频文本。",
                "language": "zh",
            },
            files={"audio": ("my_secret_recording.wav", wav_bytes, "audio/wav")},
        )
        assert ok.status_code == 201, ok.text
        vc = ok.json()["voice"]
        assert vc["is_builtin"] is False
        assert vc["provider"] == "f5_tts"
        assert vc["display_name"] == "展厅女声克隆"
        stored_name = vc["config"]["ref_audio_path"]
        assert "my_secret_recording" not in stored_name
        assert "/" not in stored_name and "\\" not in stored_name
        assert stored_name.endswith(".wav")
        assert vc["config"]["ref_text"] == "你好，这是参考音频文本。"
        saved_file = ref_dir / stored_name
        assert saved_file.is_file()
        assert saved_file.read_bytes() == wav_bytes


def test_voice_clone_requires_admin_token_when_enabled(tmp_path: Path, monkeypatch) -> None:
    token = "secret-admin-tok-999"
    with _make_client(tmp_path / "tok", admin_token=token, monkeypatch=monkeypatch) as client:
        wav_bytes = _make_wav_bytes()
        unauth = client.post(
            "/api/v1/admin/voices/clone",
            data={"display_name": "未授权", "provider": "f5_tts"},
            files={"audio": ("sample.wav", wav_bytes, "audio/wav")},
        )
        assert unauth.status_code == 401

        auth_ok = client.post(
            "/api/v1/admin/voices/clone",
            data={"display_name": "授权克隆", "provider": "qwen3_tts"},
            files={"audio": ("sample.wav", wav_bytes, "audio/wav")},
            headers={ADMIN_TOKEN_HEADER_NAME: token},
        )
        assert auth_ok.status_code == 201, auth_ok.text


def test_delete_cloned_voice_respects_role_ref_and_cleans_file_safely(tmp_path: Path, monkeypatch) -> None:
    with _make_client(tmp_path, monkeypatch=monkeypatch) as client:
        wav_bytes = _make_wav_bytes()
        vc = client.post(
            "/api/v1/admin/voices/clone",
            data={"display_name": "待删音色", "provider": "f5_tts", "ref_text": "hello"},
            files={"audio": ("voice.wav", wav_bytes, "audio/wav")},
        ).json()["voice"]
        saved_file = tmp_path / "ref_audio" / vc["config"]["ref_audio_path"]
        assert saved_file.is_file()

        # Bind to a role -> DELETE must return 409 and keep file on disk
        av = client.get("/api/v1/admin/avatars").json()["avatars"][0]
        role = client.post(
            "/api/v1/admin/roles",
            json={
                "name": "绑定克隆测试角色",
                "avatar_id": av["id"],
                "voice_id": vc["id"],
                "system_prompt": "你是测试角色。",
            },
        ).json()["role"]

        blocked = client.delete(f"/api/v1/admin/voices/{vc['id']}")
        assert blocked.status_code == 409, blocked.text
        assert saved_file.is_file()

        # Reassign / delete role, then DELETE succeeds and removes file
        assert client.delete(f"/api/v1/admin/roles/{role['id']}").status_code == 200
        deleted = client.delete(f"/api/v1/admin/voices/{vc['id']}")
        assert deleted.status_code == 200, deleted.text
        assert not saved_file.exists()

        # Tampered path traversal in DB config_json must NOT delete outside ref_audio/
        outside_file = tmp_path / "important.wav"
        outside_file.write_bytes(wav_bytes)
        vc2 = client.post(
            "/api/v1/admin/voices/clone",
            data={"display_name": "篡改测试", "provider": "f5_tts"},
            files={"audio": ("voice2.wav", wav_bytes, "audio/wav")},
        ).json()["voice"]
        with sqlite3.connect(tmp_path / "talkalive.db") as conn:
            conn.execute(
                "UPDATE voices SET config_json = ? WHERE id = ?",
                (json.dumps({"ref_audio_path": "../important.wav"}), vc2["id"]),
            )
            conn.commit()
        del2 = client.delete(f"/api/v1/admin/voices/{vc2['id']}")
        assert del2.status_code == 200
        assert outside_file.is_file()


def test_runtime_wires_cloned_voice_per_role_without_mutating_global_state(tmp_path: Path, monkeypatch) -> None:
    with _make_client(tmp_path, monkeypatch=monkeypatch) as client:
        state = client.app.state.runtime
        wav_a = _make_wav_bytes(duration_ms=100)
        wav_b = _make_wav_bytes(duration_ms=180)

        mc_f5 = client.post(
            "/api/v1/admin/model-configs",
            json={
                "slot": "tts",
                "provider_id": "f5_tts",
                "name": "本地 F5 服务",
                "mode": "local",
                "params": {"base_url": "http://127.0.0.1:9880", "model": "F5-TTS"},
                "is_enabled": True,
                "is_default": True,
            },
        ).json()["model_config"]

        vc_a = client.post(
            "/api/v1/admin/voices/clone",
            data={"display_name": "克隆甲", "provider": "f5_tts", "ref_text": "文本甲"},
            files={"audio": ("a.wav", wav_a, "audio/wav")},
        ).json()["voice"]
        vc_b = client.post(
            "/api/v1/admin/voices/clone",
            data={"display_name": "克隆乙", "provider": "f5_tts", "ref_text": "文本乙"},
            files={"audio": ("b.wav", wav_b, "audio/wav")},
        ).json()["voice"]

        av = client.get("/api/v1/admin/avatars").json()["avatars"][0]
        role_a = client.post(
            "/api/v1/admin/roles",
            json={
                "name": "角色甲",
                "avatar_id": av["id"],
                "voice_id": vc_a["id"],
                "tts_config_id": mc_f5["id"],
                "system_prompt": "甲",
            },
        ).json()["role"]
        role_b = client.post(
            "/api/v1/admin/roles",
            json={
                "name": "角色乙",
                "avatar_id": av["id"],
                "voice_id": vc_b["id"],
                "tts_config_id": mc_f5["id"],
                "system_prompt": "乙",
            },
        ).json()["role"]

        factory_a, _ = state._resolve_tts_factory_for_role(role_a)
        factory_b, _ = state._resolve_tts_factory_for_role(role_b)
        inst_a = factory_a()
        inst_b = factory_b()

        assert inst_a is not inst_b
        assert inst_a.ref_audio_path.endswith(vc_a["config"]["ref_audio_path"])
        assert inst_a.ref_text == "文本甲"
        assert inst_b.ref_audio_path.endswith(vc_b["config"]["ref_audio_path"])
        assert inst_b.ref_text == "文本乙"
        assert Path(inst_a.ref_audio_root).resolve() == (tmp_path / "ref_audio").resolve()

        # Global config and stored model_config params stay untouched
        assert state.config.tts.f5_tts.ref_audio_path == ""
        assert state.config.tts.f5_tts.ref_text == ""
        stored_mc = state.store.get_model_config(mc_f5["id"])
        assert "ref_audio_path" not in (stored_mc["params"] or {})

        # Preview endpoint passes isolated ref_audio_path & ref_text
        captured = {}

        async def _fake_synth_mp3(self, text: str, voice: str | None = None) -> bytes:
            captured["ref_audio_path"] = self.ref_audio_path
            captured["ref_audio_root"] = self.ref_audio_root
            captured["ref_text"] = self.ref_text
            return b"ID3fake-mp3"

        with patch.object(F5TTSProvider, "synthesize_mp3", _fake_synth_mp3):
            prev = client.post(
                "/api/v1/tts/preview",
                json={"text": "试听一下", "voice_id": vc_a["id"], "tts_config_id": mc_f5["id"]},
            )
            assert prev.status_code == 200, prev.text
            assert prev.content == b"ID3fake-mp3"
            assert captured["ref_audio_path"].endswith(vc_a["config"]["ref_audio_path"])
            assert captured["ref_text"] == "文本甲"
            assert state.config.tts.f5_tts.ref_audio_path == ""

        # Missing ref_audio file returns clear error (400 in preview, TTSProviderError in factory)
        (tmp_path / "ref_audio" / vc_b["config"]["ref_audio_path"]).unlink()
        missing_prev = client.post(
            "/api/v1/tts/preview",
            json={"text": "缺失测试", "voice_id": vc_b["id"], "tts_config_id": mc_f5["id"]},
        )
        assert missing_prev.status_code == 400
        assert "参考音频" in missing_prev.json()["detail"]

        factory_missing, _ = state._resolve_tts_factory_for_role(role_b)
        try:
            factory_missing()
            raise AssertionError("Expected TTSProviderError for missing ref_audio")
        except TTSProviderError as exc:
            assert exc.code == "invalid_ref_audio"
