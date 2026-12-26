"""``scene-pack/v1``: a pure-data (JSON + images) custom scene package, plus its strict validator.

A scene pack is a directory::

    my_scene/
      scene.json              # required, schema "scene-pack/v1"
      standard_template.jpg   # required, referenced by scene.json (no ".." / absolute paths)
      README.md               # optional docs (.md / .txt are allowed)

Nothing in a scene pack is ever executed: only ``.json`` / image / ``.md`` / ``.txt`` files are
accepted, symlinks are rejected, unknown ``scene.json`` fields are rejected and every referenced
path must stay inside the scene directory. Built-in scenes under ``resources/scenes`` predate the
schema marker and are accepted as *legacy* (warnings instead of errors); any other location must
declare ``"schema": "scene-pack/v1"`` and a ``compliance`` block.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from PIL import Image

from .errors import InputError

SCENE_PACK_SCHEMA = "scene-pack/v1"
LEGACY_SCHEMA_VERSIONS = frozenset({"1.0", "1.1"})
SCENE_JSON = "scene.json"

ALLOWED_FILE_SUFFIXES = frozenset({".json", ".jpg", ".jpeg", ".png", ".webp", ".md", ".txt"})
IMAGE_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".webp"})
IGNORED_FILE_NAMES = frozenset({".DS_Store"})
MAX_SCENE_JSON_BYTES = 1024 * 1024
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_FILES = 200

SCENE_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
STATE_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")

FRAMINGS = ("half_body", "three_quarter", "full_body")
POSES = ("natural_hands", "folded_hands")
BACKGROUNDS = (
    "hologram_pure_black",
    "hologram_dark",
    "studio_light",
    "studio_white",
    "custom_background",
    "green_screen",
)
TEMPLATE_SOURCES = ("synthetic", "licensed", "owner_authorized")
MAX_REGEX_LEN = 200

_TOP_LEVEL_KEYS = frozenset(
    {
        "schema", "schema_version", "id", "name_zh", "name_en", "description_zh", "description_en",
        "standard_template", "templates", "dark_templates", "default_framing", "default_background",
        "supported_backgrounds", "default_pose", "negative_prompt", "negative_prompt_light_bg", "poses",
        "background_directives", "framing_prompts", "states", "emotion_routing", "splice_sequence",
        "keyword_rules", "compliance",
    }
)
_POSE_KEYS = frozenset(
    {"id", "label_zh", "label_en", "description_zh", "description_en", "prompt_2ref", "prompt_3ref", "negative_prompt"}
)
_STATE_KEYS = frozenset(
    {
        "id", "label_zh", "label_en", "description_zh", "description_en", "required", "silent", "is_heavy",
        "repeat_mode", "aliases", "image_prompt", "video_prompt_5seg", "negative_prompt",
    }
)
_COMPLIANCE_KEYS = frozenset({"template_source", "template_license", "contains_real_person", "notes"})
_KEYWORD_RULE_KEYS = frozenset({"pattern", "emo"})


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"duplicate key {key!r}")
        out[key] = value
    return out


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _check_rel_path(scene_dir: Path, rel: Any, where: str, errors: list[str]) -> Path | None:
    """Validate one template reference. Returns the resolved path when it is safe, else None."""
    if not _is_text(rel):
        errors.append(f"{where}: must be a non-empty relative path string")
        return None
    text = str(rel).strip()
    candidate = Path(text)
    if candidate.is_absolute() or text.startswith(("/", "~")) or "\\" in text or re.match(r"^[A-Za-z]:", text):
        errors.append(f"{where}: path must be relative to the scene directory: {text!r}")
        return None
    if ".." in candidate.parts:
        errors.append(f"{where}: path must not contain '..': {text!r}")
        return None
    resolved = (scene_dir / candidate).resolve()
    if scene_dir not in resolved.parents:
        errors.append(f"{where}: path escapes the scene directory: {text!r}")
        return None
    if candidate.suffix.lower() not in IMAGE_SUFFIXES:
        errors.append(f"{where}: must be an image ({', '.join(sorted(IMAGE_SUFFIXES))}): {text!r}")
        return None
    return resolved


def _check_image_file(path: Path, where: str, rel: str, errors: list[str], warnings: list[str], *, required: bool) -> None:
    sink = errors if required else warnings
    if not path.is_file() or path.stat().st_size == 0:
        sink.append(f"{where}: image file missing or empty: {rel!r}")
        return
    try:
        with Image.open(path) as img:
            img.verify()
    except Exception:
        errors.append(f"{where}: not a readable image: {rel!r}")


def _check_templates(
    scene_dir: Path, value: Any, name: str, errors: list[str], warnings: list[str]
) -> None:
    if value is None:
        return
    if not isinstance(value, dict):
        errors.append(f"{name}: must be an object mapping framing to a path or a pose->path object")
        return
    for framing, entry in value.items():
        if framing not in FRAMINGS:
            errors.append(f"{name}.{framing}: framing must be one of {list(FRAMINGS)}")
            continue
        items = {None: entry} if isinstance(entry, str) else entry
        if not isinstance(items, dict):
            errors.append(f"{name}.{framing}: must be a path string or a pose->path object")
            continue
        for pose, rel in items.items():
            where = f"{name}.{framing}" + (f".{pose}" if pose is not None else "")
            if pose is not None and pose not in (*POSES, "default"):
                errors.append(f"{where}: pose must be one of {[*POSES, 'default']}")
                continue
            resolved = _check_rel_path(scene_dir, rel, where, errors)
            if resolved is not None:
                _check_image_file(resolved, where, str(rel), errors, warnings, required=False)


def _check_states(data: dict[str, Any], errors: list[str]) -> list[str]:
    raw = data.get("states")
    if raw is None:
        return []
    if not isinstance(raw, list) or not raw:
        errors.append("states: must be a non-empty list")
        return []
    ids: list[str] = []
    for idx, item in enumerate(raw):
        where = f"states[{idx}]"
        if not isinstance(item, dict):
            errors.append(f"{where}: must be an object")
            continue
        sid = item.get("id")
        if not isinstance(sid, str) or not STATE_ID_RE.fullmatch(sid):
            errors.append(f"{where}.id: {sid!r} must match {STATE_ID_RE.pattern}")
            continue
        where = f"states[{idx}] ({sid})"
        if sid in ids:
            errors.append(f"{where}: duplicate state id")
        ids.append(sid)
        for key in sorted(set(item) - _STATE_KEYS):
            errors.append(f"{where}: unknown field {key!r}")
        for flag in ("required", "silent", "is_heavy"):
            if flag in item and not isinstance(item[flag], bool):
                errors.append(f"{where}.{flag}: must be boolean")
        if "aliases" in item and not (
            isinstance(item["aliases"], list) and all(isinstance(a, str) for a in item["aliases"])
        ):
            errors.append(f"{where}.aliases: must be a list of strings")
        if not _is_text(item.get("image_prompt")):
            errors.append(f"{where}.image_prompt: required non-empty string")
        video = item.get("video_prompt_5seg")
        if not (_is_text(video) or (isinstance(video, dict) and _is_text(video.get("core_action")))):
            errors.append(f"{where}.video_prompt_5seg: required (string, or object with core_action)")
    if "idle" not in ids:
        errors.append("states: must include an 'idle' state")
    return ids


def _check_routing(data: dict[str, Any], state_ids: list[str], errors: list[str]) -> set[str]:
    """Validate emotion_routing / splice_sequence / keyword_rules; return known emotion keys."""
    from .scenes import DEFAULT_SCENE_EMOTION_ROUTING, DEFAULT_SCENE_STATE_ORDER

    known_states = set(state_ids or DEFAULT_SCENE_STATE_ORDER)
    routing = data.get("emotion_routing")
    emotions: set[str]
    if routing is None:
        emotions = {("neutral" if s == "idle" else s) for s in state_ids} or set(DEFAULT_SCENE_EMOTION_ROUTING)
    elif not isinstance(routing, dict) or not routing:
        errors.append("emotion_routing: must be a non-empty object mapping emotion -> [state ids]")
        emotions = set()
    else:
        emotions = set(routing)
        for emotion, targets in routing.items():
            where = f"emotion_routing.{emotion}"
            if not isinstance(targets, list) or not targets or not all(isinstance(t, str) for t in targets):
                errors.append(f"{where}: must be a non-empty list of state ids")
                continue
            for target in targets:
                if target not in known_states:
                    errors.append(f"{where}: references unknown state {target!r}")
    splice = data.get("splice_sequence")
    if splice is not None:
        if not isinstance(splice, list) or not splice or not all(isinstance(s, str) for s in splice):
            errors.append("splice_sequence: must be a non-empty list of state ids")
        else:
            for target in splice:
                if target not in known_states:
                    errors.append(f"splice_sequence: references unknown state {target!r}")
    rules = data.get("keyword_rules")
    if rules is not None:
        if not isinstance(rules, list):
            errors.append("keyword_rules: must be a list")
        else:
            for idx, rule in enumerate(rules):
                where = f"keyword_rules[{idx}]"
                if not isinstance(rule, dict) or set(rule) != _KEYWORD_RULE_KEYS:
                    errors.append(f"{where}: must be an object with exactly 'pattern' and 'emo'")
                    continue
                pattern = rule["pattern"]
                if not _is_text(pattern) or len(pattern) > MAX_REGEX_LEN:
                    errors.append(f"{where}.pattern: non-empty string up to {MAX_REGEX_LEN} chars")
                else:
                    try:
                        re.compile(pattern)
                    except re.error as exc:
                        errors.append(f"{where}.pattern: invalid regex ({exc})")
                if rule["emo"] not in emotions:
                    errors.append(f"{where}.emo: {rule['emo']!r} is not an emotion_routing key")
    return emotions


def _check_compliance(data: dict[str, Any], errors: list[str]) -> None:
    block = data.get("compliance")
    if not isinstance(block, dict):
        errors.append("compliance: required object (template_source, template_license)")
        return
    for key in sorted(set(block) - _COMPLIANCE_KEYS):
        errors.append(f"compliance: unknown field {key!r}")
    if block.get("template_source") not in TEMPLATE_SOURCES:
        errors.append(f"compliance.template_source: must be one of {list(TEMPLATE_SOURCES)}")
    if not _is_text(block.get("template_license")):
        errors.append("compliance.template_license: required non-empty string (license / provenance of the template image)")
    if "contains_real_person" in block and not isinstance(block["contains_real_person"], bool):
        errors.append("compliance.contains_real_person: must be boolean")
    elif block.get("contains_real_person") is True and block.get("template_source") != "owner_authorized":
        errors.append("compliance: a template depicting a real person requires template_source 'owner_authorized'")


def _scan_files(scene_dir: Path, errors: list[str]) -> None:
    count = 0
    for path in sorted(scene_dir.rglob("*")):
        rel = path.relative_to(scene_dir).as_posix()
        if path.name in IGNORED_FILE_NAMES:
            continue
        if path.is_symlink():
            errors.append(f"{rel}: symlinks are not allowed in a scene pack")
            continue
        if path.is_dir():
            continue
        count += 1
        suffix = path.suffix.lower()
        if suffix not in ALLOWED_FILE_SUFFIXES:
            errors.append(f"{rel}: file type {suffix or '(none)'!r} not allowed (data only: json, images, md, txt)")
            continue
        size = path.stat().st_size
        if suffix in IMAGE_SUFFIXES and size > MAX_IMAGE_BYTES:
            errors.append(f"{rel}: image larger than {MAX_IMAGE_BYTES // (1024 * 1024)} MiB")
        if path.name == SCENE_JSON and path.parent == scene_dir and size > MAX_SCENE_JSON_BYTES:
            errors.append(f"{rel}: larger than {MAX_SCENE_JSON_BYTES // 1024} KiB")
    if count > MAX_FILES:
        errors.append(f"scene pack has more than {MAX_FILES} files")


def validate_scene_pack(path: str | Path) -> dict[str, Any]:
    """Strictly validate a scene pack directory. Never raises for content problems.

    Returns ``{"ok", "schema", "path", "scene_id", "legacy", "states", "errors", "warnings"}``.
    """
    from .scenes import SCENES_ROOT

    errors: list[str] = []
    warnings: list[str] = []
    report: dict[str, Any] = {
        "ok": False,
        "schema": SCENE_PACK_SCHEMA,
        "path": str(path),
        "scene_id": None,
        "legacy": False,
        "states": [],
        "errors": errors,
        "warnings": warnings,
    }
    raw_dir = Path(path).expanduser()
    if raw_dir.is_symlink():
        errors.append("scene directory must not be a symlink")
        return report
    scene_dir = raw_dir.resolve()
    report["path"] = str(scene_dir)
    if not scene_dir.is_dir():
        errors.append(f"scene directory not found: {path}")
        return report
    meta_path = scene_dir / SCENE_JSON
    if not meta_path.is_file():
        errors.append(f"missing {SCENE_JSON}")
        return report
    _scan_files(scene_dir, errors)
    if meta_path.stat().st_size > MAX_SCENE_JSON_BYTES:
        return report
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"), object_pairs_hook=_no_duplicate_keys)
    except (ValueError, UnicodeDecodeError) as exc:
        errors.append(f"{SCENE_JSON}: cannot parse JSON ({exc})")
        return report
    if not isinstance(data, dict):
        errors.append(f"{SCENE_JSON}: must be a JSON object")
        return report

    legacy_allowed = scene_dir.parent == SCENES_ROOT.resolve()
    schema = data.get("schema")
    if schema is None and legacy_allowed and str(data.get("schema_version")) in LEGACY_SCHEMA_VERSIONS:
        report["legacy"] = True
        warnings.append(f"legacy built-in scene.json without \"schema\": \"{SCENE_PACK_SCHEMA}\"; compliance not enforced")
    elif schema != SCENE_PACK_SCHEMA:
        errors.append(f"schema: must be {SCENE_PACK_SCHEMA!r}")
    for key in sorted(set(data) - _TOP_LEVEL_KEYS):
        errors.append(f"unknown field {key!r}")

    scene_id = data.get("id")
    if not isinstance(scene_id, str) or not SCENE_ID_RE.fullmatch(scene_id):
        errors.append(f"id: must match {SCENE_ID_RE.pattern}")
    else:
        report["scene_id"] = scene_id
    for key in ("name_zh", "name_en"):
        if not _is_text(data.get(key)):
            errors.append(f"{key}: required non-empty string")
    for key in ("description_zh", "description_en", "negative_prompt", "negative_prompt_light_bg"):
        if key in data and not isinstance(data[key], str):
            errors.append(f"{key}: must be a string")

    # Templates: every path stays inside the scene dir; the standard template must exist.
    std_rel = data.get("standard_template")
    std = _check_rel_path(scene_dir, std_rel, "standard_template", errors)
    if std is not None:
        _check_image_file(std, "standard_template", str(std_rel), errors, warnings, required=True)
    _check_templates(scene_dir, data.get("templates"), "templates", errors, warnings)
    _check_templates(scene_dir, data.get("dark_templates"), "dark_templates", errors, warnings)

    framing = data.get("default_framing", "full_body")
    if framing not in FRAMINGS:
        errors.append(f"default_framing: must be one of {list(FRAMINGS)}")
    background = data.get("default_background", "hologram_pure_black")
    if background not in BACKGROUNDS:
        errors.append(f"default_background: must be one of {list(BACKGROUNDS)}")
    supported = data.get("supported_backgrounds")
    if supported is not None:
        if not isinstance(supported, list) or not supported or any(b not in BACKGROUNDS for b in supported):
            errors.append(f"supported_backgrounds: must be a non-empty list drawn from {list(BACKGROUNDS)}")
        elif background not in supported:
            errors.append("supported_backgrounds: must include default_background")
    directives = data.get("background_directives")
    if directives is not None:
        if not isinstance(directives, dict):
            errors.append("background_directives: must be an object")
        else:
            for bg, item in directives.items():
                if bg not in BACKGROUNDS or not isinstance(item, dict) or set(item) - {"2ref", "3ref"}:
                    errors.append(f"background_directives.{bg}: invalid background or fields (allowed: 2ref, 3ref)")

    poses = data.get("poses")
    if not isinstance(poses, dict) or not poses:
        errors.append("poses: required non-empty object")
    else:
        for pose_id, pose in poses.items():
            where = f"poses.{pose_id}"
            if pose_id not in POSES:
                errors.append(f"{where}: pose must be one of {list(POSES)}")
                continue
            if not isinstance(pose, dict):
                errors.append(f"{where}: must be an object")
                continue
            for key in sorted(set(pose) - _POSE_KEYS):
                errors.append(f"{where}: unknown field {key!r}")
            if pose.get("id", pose_id) != pose_id:
                errors.append(f"{where}.id: must equal the pose key")
            for key in ("prompt_2ref", "prompt_3ref"):
                if not _is_text(pose.get(key)):
                    errors.append(f"{where}.{key}: required non-empty string")
        default_pose = data.get("default_pose", "natural_hands")
        if default_pose not in poses:
            errors.append(f"default_pose: {default_pose!r} is not defined in poses")
    framing_prompts = data.get("framing_prompts")
    if framing_prompts is not None and (
        not isinstance(framing_prompts, dict) or any(k not in FRAMINGS for k in framing_prompts)
    ):
        errors.append(f"framing_prompts: must be an object keyed by {list(FRAMINGS)}")

    state_ids = _check_states(data, errors)
    report["states"] = state_ids
    _check_routing(data, state_ids, errors)
    if not report["legacy"]:
        _check_compliance(data, errors)

    report["ok"] = not errors
    return report


def assert_valid_scene_pack(path: str | Path) -> dict[str, Any]:
    """Validate and return the report; raise :class:`InputError` listing every error otherwise."""
    report = validate_scene_pack(path)
    if not report["ok"]:
        raise InputError(
            f"invalid scene-pack at {path}: " + "; ".join(report["errors"]),
            details={"errors": list(report["errors"])},
        )
    return report


# --------------------------------------------------------------------------- init template
def _template_scene(scene_id: str) -> dict[str, Any]:
    studio_light_2 = "【背景与布光】干净高级的浅灰蓝至中性灰无缝柔光摄影棚渐变背景，保留脚下柔和自然接触阴影，面部柔和精致商业光。"
    studio_light_3 = "【图3仅定背景与光场】采用图3的无缝柔光摄影棚背景，保留脚下柔和自然接触阴影，面部柔和精致商业光。"
    prompt_2 = (
        "双图严格角色隔离参考重拍一张9:16竖幅商用数字人半身定妆照：【图1】提供唯一的人物身份、容貌骨相、"
        "真实性别、发型与全套穿搭，严禁套用图2的任何五官、性别、发型或衣着；【图2】仅提供站姿、构图与镜头距离参考；"
        "正视镜头自然闭唇微笑，裸手腕无饰物，双手自然入画且远离口鼻。" + studio_light_2
    )
    prompt_3 = (
        "三图分工参考重拍一张9:16竖幅商用数字人半身定妆照：【图1仅定人物与衣着】100%保留图1唯一人物的真实性别、"
        "五官骨相、发型与原服装；【图2仅定站姿与构图】；正视镜头自然闭唇微笑，裸手腕无饰物。" + studio_light_3
    )

    def state(
        sid: str, label_zh: str, label_en: str, *, silent: bool, image: str, action_en: str, action_zh: str, neg: str
    ) -> dict[str, Any]:
        return {
            "id": sid,
            "label_zh": label_zh,
            "label_en": label_en,
            "required": True,
            "silent": silent,
            "image_prompt": image,
            "video_prompt_5seg": {"core_action": action_en, "dashscope_core_action": action_zh},
            "negative_prompt": neg,
        }

    neg = "open mouth, talking, teeth, hand covering mouth or chin, camera movement, background drift"
    base = "Same exact person, outfit, and static background as the anchor. "
    return {
        "schema": SCENE_PACK_SCHEMA,
        "schema_version": "1.1",
        "id": scene_id,
        "name_zh": "自定义场景（请改名）",
        "name_en": "Custom Scene (rename me)",
        "description_zh": "scene-pack/v1 空白模板：改写提示词、替换 standard_template.jpg 与 compliance 后即可使用。",
        "description_en": "Blank scene-pack/v1 template: edit the prompts, replace standard_template.jpg and compliance, then use it.",
        "standard_template": "standard_template.jpg",
        "templates": {"half_body": "standard_template.jpg", "full_body": "standard_template.jpg"},
        "default_framing": "half_body",
        "default_background": "studio_light",
        "supported_backgrounds": ["studio_light", "studio_white"],
        "default_pose": "natural_hands",
        "negative_prompt": "混入图2五官，混入图2性别，混入图2发型，混入图2衣服，换脸，串脸，串衣，戴手表或首饰，露齿",
        "negative_prompt_light_bg": "混入图2五官，混入图2性别，混入图2发型，混入图2衣服，换脸，串脸，串衣，脏灰底，露齿",
        "poses": {
            "natural_hands": {
                "id": "natural_hands",
                "label_zh": "自然站姿（默认）",
                "label_en": "Natural Stance (Default)",
                "prompt_2ref": prompt_2,
                "prompt_3ref": prompt_3,
            }
        },
        "background_directives": {
            "studio_light": {"2ref": studio_light_2, "3ref": studio_light_3},
            "studio_white": {
                "2ref": "【背景与纯白商业棚拍布光】干净均匀的高级纯白无缝商业影棚背景，面部柔和精致商业光。",
                "3ref": "【图3仅定背景与光场】采用图3的纯白无缝商业影棚背景，面部柔和精致商业光。",
            },
        },
        "states": [
            state(
                "idle", "待机", "Idle", silent=True,
                image=base + "Relaxed front-facing stance, gentle closed-lip smile, direct eye contact.",
                action_en="Natural breathing and soft blinking while holding the anchor pose with lips gently closed.",
                action_zh="保持初始站姿自然呼吸与轻柔眨眼，嘴唇轻闭", neg=neg,
            ),
            state(
                "welcome", "欢迎", "Welcome", silent=False,
                image=base + "One hand raised to chest height in a friendly greeting, lips gently closed.",
                action_en="Raise one hand to chest height in a friendly greeting, then return to the anchor pose.",
                action_zh="单手抬至胸前做友好问候手势，随后平滑回到初始站姿", neg=neg,
            ),
            state(
                "explain", "讲解", "Explain", silent=False,
                image=base + "Open relaxed hands at lower-chest height, direct eye contact, lips gently closed.",
                action_en="Make a natural conversational gesture with open hands at lower-chest height, then return to the anchor pose.",
                action_zh="双手在胸下腹前做自然讲解手势，随后平滑回到初始站姿", neg=neg,
            ),
        ],
        "emotion_routing": {"neutral": ["idle"], "welcome": ["welcome"], "explain": ["explain"]},
        "splice_sequence": ["idle", "welcome", "explain", "idle"],
        "keyword_rules": [{"pattern": "(欢迎|大家好|hello|welcome)", "emo": "welcome"}],
        "compliance": {
            "template_source": "synthetic",
            "template_license": "placeholder gray image generated by `avatar-pack scene init`; replace with your own licensed template",
            "contains_real_person": False,
        },
    }


TEMPLATE_README = """# {scene_id}（scene-pack/v1 自定义场景）

纯数据场景包：`scene.json` + 图片，**不执行任何脚本**。

1. 把 `standard_template.jpg` 换成你自己的 9:16 站姿模板图（须有合法授权），并改写 `scene.json` 里的 `compliance`（`template_source` / `template_license`）。
2. 按需改写 `name_*`、`poses.*.prompt_2ref/3ref`、`states`（必须含 `idle`）、`emotion_routing`（只能引用已定义的状态）。
3. 校验：`avatar-pack scene validate <本目录>`（加 `--json` 输出机器可读结果）。
4. 使用：`avatar-pack anchor-prompt --scene-preset <本目录> ...`；
   或放到 `~/.talkalive/scenes/{scene_id}/`（可用 `TALKALIVE_SCENES_DIR` 改位置）后直接 `--scene-preset {scene_id}`。

规则：只允许 `.json` / 图片 / `.md` / `.txt`；图片路径必须在本目录内（禁止 `..` 与绝对路径）；禁止符号链接。
"""


def _placeholder_jpeg(path: Path) -> None:
    Image.new("RGB", (90, 160), (128, 128, 128)).save(path, format="JPEG", quality=60)


def init_scene_pack(target_dir: str | Path, scene_id: str | None = None) -> dict[str, Any]:
    """Create a blank, immediately valid ``scene-pack/v1`` directory. Refuses to overwrite files."""
    from .scenes import SCENES_ROOT

    target = Path(target_dir).expanduser()
    sid = scene_id or re.sub(r"[^a-z0-9_]+", "_", target.name.lower()).strip("_")
    if not SCENE_ID_RE.fullmatch(sid or ""):
        raise InputError(f"cannot derive a valid scene id from {target.name!r}; pass --id (^[a-z][a-z0-9_]{{1,63}}$)")
    if (SCENES_ROOT / sid / SCENE_JSON).is_file():
        raise InputError(f"scene id {sid!r} collides with a built-in scene; choose another --id")
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise InputError(f"target directory exists and is not empty: {target}")
    target.mkdir(parents=True, exist_ok=True)
    (target / SCENE_JSON).write_text(
        json.dumps(_template_scene(sid), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    _placeholder_jpeg(target / "standard_template.jpg")
    (target / "README.md").write_text(TEMPLATE_README.format(scene_id=sid), encoding="utf-8")
    return {"scene_id": sid, "path": str(target.resolve()), "files": [SCENE_JSON, "standard_template.jpg", "README.md"]}
