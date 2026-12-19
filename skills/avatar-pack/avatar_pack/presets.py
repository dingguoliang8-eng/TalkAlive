from __future__ import annotations

from typing import Any

from .errors import InputError


PRESET_REGISTRY: dict[str, dict[str, Any]] = {
    "aliyun_dashscope": {
        "id": "aliyun_dashscope",
        "label": "Aliyun DashScope (China Mainland / Intl Flagship)",
        "status": "experimental",
        "tier": "quality_first_default",
        "provider_kind": "aliyun_dashscope",
        "image_model": "wan2.7-image-pro",
        "supported_image_models": [
            "wan2.7-image-pro",
            "qwen-image-3.0-pro",
            "qwen-image-2.0-pro",
            "wan2.6-image",
        ],
        "video_model": "wan2.7-i2v",
        "supported_video_models": [
            "wan2.7-i2v",
            "wan3.0-video-prime",
            "wan3.0-video",
            "wan2.2-kf2v-flash",
        ],
        "region": "cn",
        "duration": 4,
        # `frames` is the normalized *master* length (4s x 24fps = 96), which is what ProjectSpec
        # defaults to. wan2.7-i2v itself renders natively at 30fps (4s x 30fps = 120 frames); the
        # pipeline resamples that raw clip down to the 24fps master, so the two numbers are not in conflict.
        "frames": 96,
        "native_fps": 30,
        "native_frames": 120,
        "resolution": "1080P",
        "review": True,
        "api_key_env": "DASHSCOPE_API_KEY",
        "estimated_cost_usd_per_image": 0.04,
        # wan2.7-i2v is lower cost than wan3.0-video-prime (~$0.55/clip)
        "estimated_cost_usd_per_video": 0.40,
        "example_spec": "examples/project.aliyun_dashscope.yaml",
        "notes": (
            "Domestic flagship default (Wan2.7 suite): wan2.7-image-pro (async 2K Plan B 2-Ref "
            "strict role-isolation with 5600K 3:1 sculpted lighting; switchable to "
            "qwen-image-3.0-pro / qwen-image-2.0-pro / wan2.6-image) + wan2.7-i2v (4s 1080P "
            "unified video-synthesis async API with live-verified closed-lip Chinese positive "
            "prompt; switchable to wan3.0-video-prime / wan3.0-video or legacy 5s economy "
            "wan2.2-kf2v-flash with auto frames=120)."
        ),
    },
    "google_gemini": {
        "id": "google_gemini",
        "label": "Google Gemini API (Overseas Flagship)",
        "status": "experimental",
        "tier": "quality_first_default",
        "provider_kind": "google_gemini",
        "image_model": "gemini-nano-banana-3",
        "supported_image_models": [
            "gemini-nano-banana-3",
            "gemini-3-pro-image",
            "gemini-3.1-flash-image",
        ],
        "video_model": "gemini-omni-1.2-flash",
        "supported_video_models": [
            "gemini-omni-1.2-flash",
        ],
        "region": "intl",
        "duration": 4,
        "frames": 96,
        "resolution": "1080P",
        "review": True,
        "api_key_env": "GEMINI_API_KEY",
        "estimated_cost_usd_per_image": 0.13,
        "estimated_cost_usd_per_video": 0.60,
        "example_spec": "examples/project.google_gemini.yaml",
        "notes": (
            "Overseas flagship default via AI Studio Paid Key (GEMINI_API_KEY) for both "
            "2K 9:16 image generation (LANCZOS4 -> 1080x1920) and 4s 1080p Interactions API video. "
            "Also supports backend='vertex_adc'. VERTEX_API_KEY Express Mode is image-only and "
            "blocked before Step 1 video."
        ),
    },
    "google_gflow": {
        "id": "google_gflow",
        "label": "Google Flow CLI (Google AI Pro/Ultra Personal Subscription Local Adapter)",
        "status": "experimental",
        "tier": "personal_subscription_adapter",
        "provider_kind": "google_gflow",
        "image_model": "nano2",
        "supported_image_models": ["nano3", "nano2", "nano-2.1", "nano-pro", "nano2-lite", "imagen4"],
        "video_model": "omni-1.2-flash",
        "supported_video_models": ["omni-1.2-flash"],
        "region": "intl",
        "duration": 4,
        "frames": 96,
        "resolution": "1080P",
        "review": True,
        "api_key_env": None,
        "env_vars": ["GFLOW_PROFILE", "GFLOW_PROJECT", "GFLOW_CLI_MAX_CREDITS"],
        "estimated_cost_usd_per_image": 0.0,
        "estimated_cost_usd_per_video": 0.0,
        "example_spec": "examples/project.google_gflow.yaml",
        "notes": (
            "Local cost-saving adapter for Google AI Pro/Ultra personal subscriptions via local "
            "`gflow` CLI (shell=False). Inject profile/project/max-credits via YAML or env vars."
        ),
    },
    "minimax_h3": {
        "id": "minimax_h3",
        "label": "MiniMax H3 Video V2",
        "status": "experimental",
        "tier": "cloud_video_api",
        "provider_kind": "minimax_h3",
        "image_model": None,
        "supported_image_models": [],
        "video_model": "MiniMax-H3",
        "supported_video_models": ["MiniMax-H3", "MiniMax-H3-Highspeed", "MiniMax-H3-Lite"],
        "region": "intl",
        "duration": 6,
        "frames": 96,
        "resolution": "768P",
        "review": True,
        "api_key_env": "MINIMAX_API_KEY",
        "estimated_cost_usd_per_image": 0.0,
        "estimated_cost_usd_per_video": 0.45,
        "example_spec": "examples/project.minimax_h3.yaml",
        "notes": "MiniMax Video Generation V2 async API (intl / cn).",
    },
    "muse2api": {
        "id": "muse2api",
        "label": "muse2api Gateway (Image Generation / Reference Edit)",
        "status": "experimental",
        "tier": "gateway_image_only",
        "provider_kind": "muse2api",
        "image_model": "muse-image",
        "supported_image_models": ["muse-image"],
        "video_model": None,
        "supported_video_models": [],
        "region": "intl",
        "duration": 4,
        "frames": 96,
        "resolution": "1080P",
        "review": True,
        "api_key_env": "MUSE2API_API_KEY",
        "env_vars": ["MUSE2API_BASE_URL", "MUSE2API_API_KEY", "MUSE2API_ALLOW_LOCAL"],
        "estimated_cost_usd_per_image": 0.0,
        "estimated_cost_usd_per_video": 0.0,
        "example_spec": "examples/project.muse2api.yaml",
        "notes": (
            "Image-only: async POST /v1/images/tasks -> poll -> GET /v1/media/<file>. "
            "muse-video is not verified and refuses explicitly; pair with a separate video_provider. "
            "Plain http / loopback gateways require allow_local: true or MUSE2API_ALLOW_LOCAL=1. "
            "Unit cost is pool-billed outside avatar-pack, so the budget gate sees 0."
        ),
    },
    "local_import": {
        "id": "local_import",
        "label": "Local Import (Zero-Cost Offline / Verified Packaging Route)",
        "status": "verified",
        "tier": "offline_local",
        "provider_kind": "local_import",
        "image_model": None,
        "supported_image_models": [],
        "video_model": None,
        "supported_video_models": [],
        "region": "intl",
        "duration": 4,
        "frames": 96,
        "resolution": "1080P",
        "review": False,
        "api_key_env": None,
        "estimated_cost_usd_per_image": 0.0,
        "estimated_cost_usd_per_video": 0.0,
        "example_spec": "examples/project.local_import.yaml",
        "notes": "Verified end-to-end packaging route for pre-generated local 9-state clips.",
    },
}

CLOUD_PAID_PRESETS = frozenset({"aliyun_dashscope", "google_gemini", "google_gflow", "minimax_h3", "muse2api"})


def get_preset(name: str) -> dict[str, Any]:
    preset = PRESET_REGISTRY.get(name)
    if preset is None:
        raise InputError(
            f"unknown preset {name!r}; choose from {sorted(PRESET_REGISTRY.keys())}"
        )
    return dict(preset)


def list_presets() -> list[dict[str, Any]]:
    return [dict(item) for item in PRESET_REGISTRY.values()]
