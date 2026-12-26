###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
#  Modified by TalkAlive Contributors (2026):
#    - Removed Flask, admin UI, and business-specific hooks
#    - Merged all 4 TalkAlive GPU worker patches:
#      1. PCM v1 WebSocket ingest (/api/pcm_stream)
#      2. Frame-anchor seamless /set_avatar transition (immediate flag)
#      3. MuseTalk 1.5 inference refinement (PIL RGB, LANCZOS4 + USM, SyncNet removed)
#      4. QuickTalk experimental backend (disabled by default; ENABLE_QUICKTALK=1)
#    - Added research/non-commercial compliance notices on engine enable/reject
#
#  Licensed under the Apache License, Version 2.0 (the "License");
#  you may not use this file except in compliance with the License.
#  You may obtain a copy of the License at
#
#       http://www.apache.org/licenses/LICENSE-2.0
#
#  Unless required by applicable law or agreed to in writing, software
#  distributed under the License is distributed on an "AS IS" BASIS,
#  WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#  See the License for the specific language governing permissions and
#  limitations under the License.
###############################################################################

from __future__ import annotations

import asyncio
from collections import OrderedDict
import copy
import importlib
import json
import os
from pathlib import Path
import re
from threading import Lock

from aiohttp import web

import registry
from server.pcm_stream import PCM_VERSION, supports_pcm
from server.routes import setup_routes
from server.rtc_manager import RTCManager
from server.session_manager import session_manager
from utils.logger import logger

opt = None
AVATAR_ROOT = Path("data/avatars")
AVATAR_CACHE_LIMIT = int(os.environ.get("AVATAR_CACHE_LIMIT", "48"))

QUICKTALK_COMPLIANCE_NOTICE = (
    "[COMPLIANCE NOTICE] QuickTalk weights carry no explicit commercial license and "
    "offline baking depends on non-commercial InsightFace. For research and "
    "non-commercial evaluation only. Set ENABLE_QUICKTALK=1 to explicitly opt in."
)
WAV2LIP_COMPLIANCE_NOTICE = (
    "[COMPLIANCE NOTICE] Wav2Lip-256/384 weights are restricted by the LRS2 dataset "
    "license and are intended for non-commercial research only."
)
MUSETALK_COMPLIANCE_NOTICE = (
    "[COMPLIANCE NOTICE] MuseTalk 1.5 code is MIT-licensed; verify upstream HDTF and "
    "face-parsing (CelebAMask-HQ) training-data restrictions before commercial use."
)

global_models: dict = {}
global_avatar_loaders: dict = {}
global_avatars: OrderedDict = OrderedDict()
avatar_cache_lock = Lock()
default_avatar_key = None
rtc_manager = None


def _env_flag(name: str, default: str = "0") -> bool:
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes", "on")


DEFAULT_ALLOWED_ORIGINS = ("http://127.0.0.1:8000", "http://localhost:8000")


def is_musetalk_enabled() -> bool:
    return _env_flag("ENABLE_MUSETALK", "1")


def is_quicktalk_enabled() -> bool:
    return _env_flag("ENABLE_QUICKTALK", "0")


def is_wav2lip_enabled() -> bool:
    return _env_flag("ENABLE_WAV2LIP", "0")


def enabled_dual_models() -> tuple[str, ...]:
    models = []
    if is_musetalk_enabled():
        models.append("musetalk")
    if is_quicktalk_enabled():
        models.append("quicktalk")
    if is_wav2lip_enabled():
        models.append("wav2lip")
    return tuple(models)


def resolve_allowed_origins() -> tuple[str, ...]:
    raw = os.environ.get("ALLOWED_ORIGINS", "").strip()
    if not raw:
        return DEFAULT_ALLOWED_ORIGINS
    origins = tuple(item.strip() for item in raw.split(",") if item.strip())
    return origins or DEFAULT_ALLOWED_ORIGINS


def emit_compliance_notice(model_type: str) -> str:
    notices = {
        "quicktalk": QUICKTALK_COMPLIANCE_NOTICE,
        "wav2lip": WAV2LIP_COMPLIANCE_NOTICE,
        "musetalk": MUSETALK_COMPLIANCE_NOTICE,
    }
    msg = notices.get(model_type, "")
    if msg:
        logger.warning("%s", msg)
    return msg


def validate_model_enabled(model_type: str) -> None:
    if model_type == "musetalk" and not is_musetalk_enabled():
        emit_compliance_notice("musetalk")
        raise ValueError("MuseTalk model is disabled (set ENABLE_MUSETALK=1 to enable)")
    if model_type == "quicktalk" and not is_quicktalk_enabled():
        notice = emit_compliance_notice("quicktalk")
        raise ValueError(f"QuickTalk model is disabled. {notice}")


def flag_as_bool(value, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("false", "0", "no", "off"):
            return False
        if text in ("true", "1", "yes", "on"):
            return True
    return default


def _allowed_avatar_roots() -> tuple[Path, ...]:
    raw = os.environ.get("AVATAR_ALLOWED_ROOTS", "").strip()
    if not raw:
        return ()
    roots = []
    for part in raw.split(os.pathsep):
        text = part.strip()
        if not text:
            continue
        p = Path(text).resolve()
        if p.is_dir():
            roots.append(p)
    return tuple(roots)


def avatar_directory(avatar_id: str, avatar_root: Path | None = None) -> Path:
    root = avatar_root if avatar_root is not None else AVATAR_ROOT
    if not isinstance(avatar_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", avatar_id):
        raise ValueError("Invalid avatar ID")
    folder = root / avatar_id
    resolved_root = root.resolve()
    resolved = folder.resolve()
    if resolved.parent == resolved_root:
        return folder
    if folder.is_symlink() and resolved.is_dir():
        for allowed_root in _allowed_avatar_roots():
            if resolved != allowed_root and resolved.is_relative_to(allowed_root):
                return folder
    raise ValueError(
        f"Invalid avatar directory for '{avatar_id}': target escapes '{resolved_root}'. "
        "Use a real subdirectory under data/avatars with internal symlinks, "
        "or add the target parent directory to AVATAR_ALLOWED_ROOTS."
    )


def detect_avatar_model(avatar_id: str, avatar_root: Path | None = None) -> str:
    """Detect engine type from baked avatar directory structure."""
    folder = avatar_directory(avatar_id, avatar_root=avatar_root)
    has_frames = (folder / "full_imgs").is_dir()
    if has_frames and (folder / "quicktalk_bundle.pt").is_file():
        return "quicktalk"
    has_coords = (folder / "coords.pkl").is_file()
    if has_coords and has_frames:
        if (
            all((folder / name).is_file() for name in ("latents.pt", "mask_coords.pkl"))
            and (folder / "mask").is_dir()
        ):
            return "musetalk"
        if (folder / "face_imgs").is_dir():
            return "wav2lip"
    raise ValueError(f"Unsupported or incomplete avatar: {avatar_id}")


def get_cached_avatar(model_type: str, avatar_id: str):
    key = (model_type, avatar_id)
    with avatar_cache_lock:
        if key not in global_avatars:
            global_avatars[key] = global_avatar_loaders[model_type](avatar_id)
        global_avatars.move_to_end(key)
        if len(global_avatars) > AVATAR_CACHE_LIMIT:
            oldest = next(k for k in global_avatars if k != default_avatar_key)
            del global_avatars[oldest]
        return global_avatars[key]


def build_avatar_session(sessionid: str, params: dict):
    opt_this = copy.deepcopy(opt)
    opt_this.sessionid = sessionid
    avatar_id = params.get("avatar")
    if avatar_id is not None and not isinstance(avatar_id, str):
        raise ValueError("Invalid avatar ID")
    avatar_id = (avatar_id or "").strip() or opt.avatar_id
    avatar_directory(avatar_id)
    dual_models = enabled_dual_models()
    model_type = detect_avatar_model(avatar_id) if opt.model in dual_models else opt.model
    validate_model_enabled(model_type)
    if model_type not in global_models:
        raise ValueError(
            f"Avatar '{avatar_id}' requires model '{model_type}', which is not loaded "
            f"(loaded: {sorted(global_models)})"
        )
    opt_this.model = model_type
    opt_this.avatar_id = avatar_id

    if supports_pcm(params.get("pcm_stream_version"), avatar_id, model_type):
        if model_type == "quicktalk":
            opt_this.batch_size = max(1, int(os.environ.get("QUICKTALK_BATCH_SIZE", "4")))
        else:
            opt_this.batch_size = max(1, int(os.environ.get("PCM_STREAM_BATCH_SIZE", "8")))

    avatar_this = get_cached_avatar(model_type, avatar_id)
    if model_type == "wav2lip" and len(avatar_this) >= 2 and avatar_this[1]:
        face0 = avatar_this[1][0]
        if getattr(face0, "shape", None) is not None and face0.shape[0] == 384:
            opt_this.batch_size = max(1, int(os.environ.get("W2L384_BATCH_SIZE", "4")))

    custom_config = params.get("custom_config", "")
    if isinstance(custom_config, str) and custom_config.strip():
        try:
            opt_this.customopt = json.loads(custom_config)
        except Exception as exc:
            logger.warning("Invalid custom_config ignored: %s", exc)
    elif isinstance(custom_config, list):
        opt_this.customopt = custom_config

    avatar_session = registry.create(
        "avatar",
        model_type,
        opt=opt_this,
        model=global_models[model_type],
        avatar=avatar_this,
    )

    def _load_same_model_avatar(sub_id: str):
        avatar_directory(sub_id)
        sub_model = detect_avatar_model(sub_id) if opt.model in dual_models else opt.model
        if sub_model != model_type:
            raise ValueError(f"Model mismatch for sub-avatar {sub_id}: {sub_model} != {model_type}")
        return get_cached_avatar(model_type, sub_id)

    if hasattr(avatar_session, "configure_multi_avatar"):
        avatar_session.configure_multi_avatar(avatar_id, avatar_this, loader=_load_same_model_avatar)
        multi_cfg = params.get("multiavatar_config", "")
        entries = []
        if isinstance(multi_cfg, str) and multi_cfg.strip():
            try:
                entries = json.loads(multi_cfg)
            except Exception as exc:
                logger.warning("Invalid multiavatar_config ignored: %s", exc)
        elif isinstance(multi_cfg, list):
            entries = multi_cfg
        auto_avatar_ids = []
        for entry in entries if isinstance(entries, list) else []:
            sub_id = (
                str(entry.get("avatarid") or entry.get("avatarId") or "").strip()
                if isinstance(entry, dict)
                else ""
            )
            if sub_id:
                try:
                    avatar_session.preload_sub_avatar(sub_id)
                    auto_avatar_ids.append(sub_id)
                except Exception as exc:
                    logger.warning("Skip preload sub-avatar %s: %s", sub_id, exc)
        if auto_avatar_ids and hasattr(avatar_session, "configure_auto_avatars"):
            avatar_session.configure_auto_avatars(auto_avatar_ids)

    auto_choreography = flag_as_bool(params.get("auto_choreography"), True)
    if hasattr(avatar_session, "set_auto_choreography"):
        avatar_session.set_auto_choreography(auto_choreography)

    return avatar_session


async def offer(request):
    return await rtc_manager.handle_offer(request)


async def whep(request):
    return await rtc_manager.handle_whep(request)


async def on_shutdown(_app):
    if rtc_manager is not None:
        await rtc_manager.shutdown()


def create_web_app(opt_obj, rtc_mgr, avatar_root: Path | None = None) -> web.Application:
    from tools.bake_avatar import cleanup_staging_dirs

    appasync = web.Application(client_max_size=1024**2 * 210)
    appasync["opt"] = opt_obj
    appasync["rtc_manager"] = rtc_mgr
    root = avatar_root if avatar_root is not None else AVATAR_ROOT
    cleanup_staging_dirs(root)
    appasync["avatar_root"] = root
    appasync["global_avatars"] = global_avatars
    appasync["avatar_cache_lock"] = avatar_cache_lock
    appasync["detect_avatar_model"] = lambda aid: detect_avatar_model(aid, avatar_root=root)

    appasync.on_shutdown.append(on_shutdown)
    appasync.router.add_post("/offer", offer)
    setup_routes(appasync)

    try:
        import aiohttp_cors

        allowed_origins = resolve_allowed_origins()
        cors_defaults = {
            origin: aiohttp_cors.ResourceOptions(
                allow_credentials=(origin != "*"),
                expose_headers="*",
                allow_headers="*",
            )
            for origin in allowed_origins
        }
        cors = aiohttp_cors.setup(appasync, defaults=cors_defaults)
        for route in list(appasync.router.routes()):
            cors.add(route)
    except ImportError:
        logger.warning("aiohttp_cors not installed; skipping CORS wrapper")

    whep_resource = appasync.router.add_resource("/whep")
    whep_resource.add_route("POST", whep)
    whep_resource.add_route("OPTIONS", lambda _: web.Response(status=200))
    return appasync


def resolve_startup_models(requested_model: str, avatar_id: str, avatar_root: Path | None = None) -> tuple[tuple[str, ...], str]:
    """Validate requested model and default avatar before loading GPU weights."""
    dual_models = enabled_dual_models()
    if requested_model not in ("musetalk", "quicktalk", "wav2lip"):
        raise ValueError(f"Unsupported model: {requested_model}")
    validate_model_enabled(requested_model)

    model_types = dual_models if requested_model in dual_models else (requested_model,)
    for mt in model_types:
        validate_model_enabled(mt)

    default_model = detect_avatar_model(avatar_id, avatar_root=avatar_root)
    validate_model_enabled(default_model)
    if default_model not in model_types:
        raise ValueError(
            f"Default avatar '{avatar_id}' requires model '{default_model}', "
            f"which is not in enabled models {model_types}"
        )
    return model_types, default_model


def main():
    global rtc_manager, opt, default_avatar_key
    from config import parse_args

    opt = parse_args()
    avatar_modules = {
        "musetalk": "avatars.musetalk_avatar",
        "quicktalk": "avatars.quicktalk_avatar",
        "wav2lip": "avatars.wav2lip_avatar",
    }

    model_types, default_model = resolve_startup_models(opt.model, opt.avatar_id)
    default_avatar_key = (default_model, opt.avatar_id)

    for model_type in model_types:
        emit_compliance_notice(model_type)
        avatar_mod = importlib.import_module(avatar_modules[model_type])
        global_avatar_loaders[model_type] = avatar_mod.load_avatar
        if model_type in ("musetalk", "quicktalk"):
            model = avatar_mod.load_model()
            avatar_mod.warm_up(opt.batch_size, model)
        else:
            model = avatar_mod.load_model("./models/wav2lip.pth")
            avatar_mod.warm_up(opt.batch_size, model, 256)
        global_models[model_type] = model
        logger.info("Model ready: %s", model_type)

    get_cached_avatar(*default_avatar_key)
    logger.info("Default avatar ready: %s (%s)", opt.avatar_id, default_model)

    session_manager.set_max_session(opt.max_session)
    session_manager.init_builder(build_avatar_session)
    rtc_manager = RTCManager(opt)
    appasync = create_web_app(opt, rtc_manager)

    listen_host = (getattr(opt, "listenhost", None) or os.environ.get("LISTEN_HOST", "127.0.0.1")).strip() or "127.0.0.1"
    logger.info("Starting TalkAlive LiveTalking GPU worker on http://%s:%d", listen_host, opt.listenport)
    web.run_app(appasync, host=listen_host, port=opt.listenport)


if __name__ == "__main__":
    import torch.multiprocessing as mp
    from dotenv import load_dotenv

    mp.set_start_method("spawn")
    load_dotenv()
    main()
