"""Opt-in Step 0 recipe for DashScope guided portrait reference editing (Wan2.7 / Qwen 3.0)."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from .errors import InputError, RuntimeFailure

MODEL = "wan2.7-image-pro"
QWEN_ANCHOR_MODEL = "qwen-image-3.0-pro"
GUIDED_MODELS = frozenset({MODEL, QWEN_ANCHOR_MODEL})

STUDIO_RELIGHT_BACKGROUNDS = frozenset({"hologram_pure_black", "hologram_dark"})


def uses_studio_relight_backdrop(background: str) -> bool:
    return background in STUDIO_RELIGHT_BACKGROUNDS


def generation_parameters(
    model: str | None = None,
    *,
    width: int | None = None,
    height: int | None = None,
    zero_ref: bool = False,
) -> dict:
    """Return model-matched Step 0 generation parameters for DashScope guided anchor models."""
    target = str(model or MODEL).strip()
    if target == QWEN_ANCHOR_MODEL:
        # 9 * 170 by 16 * 170 is the largest exact integer 9:16 under the 2048² area limit.
        return {
            "size": "1530*2720",
            "n": 1,
            "watermark": False,
            "seed": 42,
            "prompt_extend": True,
            "prompt_extend_mode": "direct",
            "enable_thinking": True,
        }
    size = "2K"
    if zero_ref and width and height and height > 0:
        if abs((width / height) / (9 / 16) - 1.0) <= 0.02:
            # Explicit 9:16 size for zero-reference wan2.7-image-pro casting (avoids 2048x2048 square output).
            size = "1152*2048"
        else:
            size = f"{int(width)}*{int(height)}"
    return {
        "size": size,
        "n": 1,
        "prompt_extend": False,
        "watermark": False,
    }


def render_studio_relight_backdrop(
    preset: str,
    out_path: str | Path,
    *,
    width: int = 1080,
    height: int = 1920,
) -> Path:
    """Deterministically synthesize a directional dark studio cyclorama light-field (Image 2).

    Supplying a real dark studio light-field as Image 2 steers Qwen Image 3.0 Pro into true
    3D studio relighting instead of flat cutout-on-black compositing, while remaining 100%
    subject-agnostic and keeping zero binary assets in Git.
    """
    if preset not in STUDIO_RELIGHT_BACKGROUNDS:
        raise InputError(f"unsupported studio relight backdrop preset: {preset}")
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    nx = xx / max(1, width - 1)
    ny = yy / max(1, height - 1)
    # Soft key-side studio falloff aligned with a 45-degree left-upper key softbox.
    dx = (nx - 0.44) / 0.52
    dy = (ny - 0.36) / 0.46
    glow = np.exp(-1.55 * (dx * dx + dy * dy))
    edge_x = np.exp(-2.8 * ((nx - 0.5) / 0.55) ** 2)
    edge_y = np.clip(1.0 - np.maximum(0.0, (ny - 0.72) / 0.28) ** 1.6, 0.0, 1.0)
    field = glow * (0.65 + 0.35 * edge_x) * (0.25 + 0.75 * edge_y)
    if preset == "hologram_dark":
        # Deep navy radial-vignette studio backdrop (corners ~RGB[4,10,20], peak ~RGB[22,38,62]).
        r = 4.0 + 18.0 * field
        g = 10.0 + 28.0 * field
        b = 20.0 + 42.0 * field
    else:
        # Ultra-dark neutral studio backdrop (corners RGB[0,0,0], subtle key-side falloff peaking ~RGB[8,8,9])
        # Triggers directional 3D studio relighting without lifting background into visible gray haze.
        r = 8.0 * field
        g = 8.0 * field
        b = 9.0 * field
    bgr = np.stack([b, g, r], axis=-1).clip(0, 255).astype(np.uint8)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(out), bgr, [cv2.IMWRITE_PNG_COMPRESSION, 3]):
        raise RuntimeFailure(f"cannot write studio relight backdrop: {out}")
    return out


_IDENTITY_SINGLE = (
    "以图1中唯一的人物为准，为同一人重新拍摄一张9:16竖幅写实数字人定妆照。"
    "彻底舍弃图1原有的平面室内光、背景和原留白，重新取景并为人脸、身体和衣料统一布光。"
    "身份优先，一眼认出是图1本人，准确保留脸型骨相、五官位置与特征、发型或头饰、可见身材和自然比例。"
    "如佩戴眼镜，保持镜框形状并彻底消除镜片上的白墙或亮斑反光，双眼清澈有神。"
    "保留可见服装的款式、颜色、面料及原有标识与文字的准确拼写，绝不改写或糊化原有文字，不添加品牌或道具。"
    "只在原照裁切处按已有穿着和体型合理补全所需部分。"
    "面向镜头平视直视，眼神亲切自信有神，放松下颌，嘴角带极克制的自然亲和微笑（始终闭唇且无露齿）。双肩舒展挺拔，手远离脸部，腕部无饰物。"
)
_IDENTITY_RELIGHT = (
    "以图1中唯一的人物为主体、以图2为暗棚拍摄光场与空间环境，为同一人在暗调摄影棚中重新打光拍摄一张9:16竖幅写实数字人定妆照。"
    "彻底舍弃图1原有的平面室内光、白墙反光、原背景和原留白，绝不抠图硬贴，必须对人脸、皮肤、头发与全身衣物重新布光以真实融入图2的暗棚空间。"
    "身份优先，一眼认出是图1本人，准确保留脸型骨相、五官位置与特征、发型或头饰、可见身材和自然比例。"
    "如佩戴眼镜，保持镜框形状并彻底消除镜片上的白墙或亮斑反光，双眼清澈有神。"
    "保留可见服装的款式、颜色、面料及原有标识与文字的准确拼写，绝不改写或糊化原有文字，不添加品牌或道具。"
    "只在原照裁切处按已有穿着和体型合理补全所需部分。"
    "面向镜头平视直视，眼神亲切自信有神，放松下颌，嘴角带极克制的自然亲和微笑（始终闭唇且无露齿）。双肩舒展挺拔，手远离脸部，腕部无饰物。"
)
_FRAMING = {
    "full_body": (
        "全身居中直立，双臂自然垂放并与躯干保持轻微空隙，双手五指自然放松微张舒展（不要握拳、不要紧绷僵硬、不要插兜）。"
        "头顶至足底约占画高90%–92%，上、下各留约4%–5%安全边距，双脚及所穿鞋履完整可见、平稳落地，重心稳定。"
        "相机位于人物半高处水平拍摄，用拍摄距离校正近大远小，保持本人的自然头身比、肩宽、躯干与四肢比例。"
    ),
    "three_quarter": (
        "七分身居中正面构图（大腿中段至膝上取景），平视镜头，头顶留白约7%–9%，双肩、双臂与双手自然完整留在画内且手指不裁切底边。"
        "保持本人头颈、肩宽与自然比例，脸部清晰且足够大。"
    ),
    "half_body": (
        "半身近景，平视镜头，胸部至腰部之间自然取景，头顶留白约10%，保留完整头部、双肩和自然手势空间。"
        "让脸清楚且足够大，保持本人头颈和肩宽比例，无需刻意把手伸入画面。"
    ),
}
_FINISH = {
    "natural": "不磨皮，保留原生皮肤质感、肤色、年龄感与真实面部特征。",
    "showroom": (
        "高端商业形象照级专业人像精修（面向展厅与客户）：在严格保持本人五官骨相与高辨识度、绝不换脸的前提下，"
        "显著提升出镜精气神与健康年轻态。进行细腻自然的专业磨皮美颜，明显淡化黑眼圈、眼袋、泪沟、法令纹、抬头纹、颈纹、"
        "面部瑕疵暗斑与唇周暗沉青灰，提亮并均匀肤色使其清透红润紧致有光泽（保留细腻皮肤呼吸感，绝非塑料假面）。"
        "下颌线与肩颈线条更干净利落，唇色自然健康，发型清爽饱满有光泽、碎发服帖，衣物熨烫平整挺括、保留面料自然垂坠与立体质感。"
    ),
}
_SCENE = {
    "hologram_pure_black": (
        "以图2的纯黑无接缝暗棚（#000000）为拍摄环境，整幅背景保持均匀纯黑无灰雾、无地板线、无地平线、无杂物、无强投影。"
        "人物经暗棚立体布光自然融入纯黑空间，深色头发、衣物与鞋履保留清晰的受光面与质感细节，绝无白边描边。"
    ),
    "hologram_dark": (
        "以图2的深蓝径向暗角摄影棚为拍摄环境，人物背后极克制的深蓝微光向四周和底部自然渐隐至近黑，无地平线割裂。"
        "暗棚环境微光自然包裹发丝与衣缘，深色部位保留清晰细节。"
    ),
    "studio_light": "浅蓝灰至中性灰无缝摄影棚背景，明度柔和渐变。",
    "studio_white": "干净均匀的高级纯白无缝商业影棚背景，无灰雾杂物。",
    "green_screen": (
        "背景锁定为均匀柔光哑光纯绿幕 #00FF00（无褶皱、无暗角、无地平线、无反光、无脚底硬阴影），"
        "人物与绿幕保持景深分离，配合微暖/中性极克制轮廓光隔绝绿色环境反光；"
        "严禁出现荧光绿、草绿、薄荷绿、青绿、橄榄绿衣物与反光饰品。"
    ),
    "custom_background": "图2只作为固定背景，保留其场景、色彩、透视与比例。按图2的光向与色温匹配人物的光影和环境反射。",
}


def portrait_recipe(framing: str, background: str, finish: str, *, model: str | None = None) -> dict:
    if finish not in _FINISH or framing not in _FRAMING or background not in _SCENE:
        raise InputError("Unsupported DashScope portrait framing, background or finish")
    uses_relight_ref = uses_studio_relight_backdrop(background)
    identity = _IDENTITY_RELIGHT if uses_relight_ref else _IDENTITY_SINGLE
    if finish == "showroom":
        lighting = (
            "85mm高端商业形象照柔光人像布光，"
            + (
                "顺应图2场景方向的柔和主光，"
                if background == "custom_background"
                else "清透中性5400K大面积柔光箱从相机左前上方约35度柔和打光，配合正面与右侧柔和补光板（柔和立体光比约1.8:1至2.2:1），"
            )
            + "既在颧骨、下颌线、颈部与服装正侧面及褶皱上塑造饱满的3D立体层次（彻底消除纸片人平光感），"
            "又让眼下、泪沟与面部暗部通透干净，不投射显老的硬阴影。眼中有清澈明亮眼神光，肤色白净通透不发黄发暗。"
            "仅在发丝、肩袖及下装外缘给予极克制的暗棚微弱轮廓光，边缘自然融入环境。"
        )
        negatives = [
            "换脸，不像本人，网红锥子脸，过度漂白，塑料蜡像皮肤，张口露齿，目光偏离",
            "显老，苍老疲态，深黑眼圈，重眼袋，深泪沟，深法令纹，明显皱纹，粗大毛孔，嘴周胡茬暗沉，肤色发黄发灰发暗",
            "广角畸变，放大头部，瘦身拉伸，肢体变形，握拳，紧绷双手，多余手指，手表，手链，新增文字水印",
            "平光，白墙正面闪光，纸片人，抠图贴纸感，镜片大块反光，整圈白色描边，死黑阴影，过曝，插画，拼图",
        ]
    else:
        lighting = (
            "85mm人像透视与影棚三点立体布光，"
            + (
                "顺应图2场景方向的柔和主光，"
                if background == "custom_background"
                else "中性5200K主柔光箱从相机左前方约45度略高处打光，右侧弱补光，形成清晰的2.2:1至2.5:1立体明暗光比，"
            )
            + "颧骨、鼻侧、下颌线、颈部以及服装正侧面与褶皱呈现出真实的亮暗转折和立体层次，彻底消除平面纸片感。"
            "眼中有细腻眼神光，亮部保留真实纹理，暗部通透不死黑。仅在需要与暗底分离的发丝、肩袖及下装外缘给予极克制的暗棚微弱侧逆光，边缘自然融入环境。"
        )
        negatives = [
            "换脸，改变年龄，网红脸，过度美白，蜡像皮肤，磨平五官，张口露齿，目光偏离",
            "广角畸变，放大头部，瘦身拉伸，肢体变形，握拳，紧绷双手，多余手指，手表，手链，新增文字水印",
            "平光，白墙正面闪光，纸片人，抠图贴纸感，镜片大块反光，整圈白色描边，死黑阴影，过曝，偏黄，插画，拼图",
        ]
    if background == "green_screen":
        negatives.append(
            "绿幕褶皱，渐变绿，亮面反光绿幕，脚底绿影，发丝泛绿，绿边溢色，绿色衣服，青色反光，半透明边缘"
        )
    contact = (
        "保留脚下自然接触阴影。"
        if framing == "full_body" and background in {"studio_light", "studio_white", "custom_background"}
        else ""
    )
    return {
        "portrait_finish": finish,
        "uses_builtin_relight_backdrop": uses_relight_ref,
        "generation_parameters": generation_parameters(model),
        "positive_prompt": "\n".join(
            (identity, _FRAMING[framing], _FINISH[finish], lighting, _SCENE[background] + contact)
        ),
        "negative_constraints": negatives,
        "review_gate": "Review the master and working copy for identity, proportions, inferred details, "
        "lighting, hands and closed lips. Stop for user review. Never resubmit automatically.",
    }
