---
name: avatar-pack
description: Build, seam-lock, run deterministic ffprobe/keyframe spec verification, and drive multimodal visual-Agent review loops for seamless 9-state 1080p start-end-locked I2V digital human packs in TalkAlive.
---

# TalkAlive 9-State Seamless Avatar Pack Skill (`avatar-pack`)

`avatar-pack` 采用 **「原生 1080×1920 首尾同帧硬锁 I2V + 极简代码硬规格校验 + 视觉 Agent 审片闭环」** 路线（推荐 Vertex `gemini-omni-1.2-flash` 原生 1080p，保留 `local_import` 通用本地导入与 `http_template` 接口）。

代码层只做 **100% 确定性的封装/流硬规格与无损拼接关键帧校验**（零误杀、无脆弱像素启发式规则、无第三方换脸/人脸识别权重依赖）；所有画质、身份、服饰手腕与过渡自然度体检全部交由具备视频理解能力的多模态视觉 Agent（如 Gemini）目视审片并驱动单态重抽。

## 一、核心流水线与 9 态动作规范

```text
单张 1080×1920 定妆锚点图 (common_anchor.png)
  → 原生 1080p 首尾同帧硬锁 I2V 生成（推荐 Vertex gemini-omni-1.2-flash）或 local_import 导入
  → BT.709 归一化 (1080×1920, 24fps, 96 帧, CRF=8, faststart) + 轻量首尾锁边与双 I 帧
  → 极简代码硬规格校验 + 12 段无损直拼预览 (verify -> qa/qa_report.json + qa/splice_verify.mp4)
  → 视觉 Agent 开放式审片闭环（定妆锚点图 + 单态视频 / 拼接预览 -> 发现硬伤即修正提示词或重抽单态）
  → 全部过审后导出 25fps/100f 适配器、执行 SHA-256 烘焙并呈人工终审
```

### 外观白名单与配饰黑名单（已内置 `prompts_9states.json`）

- **外观白名单**：固定人物五官/发型/肤质、固定服装材质与领口剪裁、固定全身/胸像站位与机位、**全程眼神直视镜头**、全片闭唇无齿无音轨。
- **配饰黑名单**：**裸手腕**（严禁手表、智能手表、手环、手链、袖扣）、严禁戒指/胸针/墨镜/新增道具，杜绝跨段凭空增删配饰或衣褶轮廓漂移。

| 状态 ID | 语义 | 情绪分组 | 关键拍摄/生成约束 |
| :--- | :--- | :--- | :--- |
| `idle` | 呼吸待机 | `neutral` | **优先使用真实动态待机片**（`raw/<character_id>_idle.mp4` 或 `raw/idle.mp4`），获得自然眨眼与微呼吸；未提供时自动退回本地确定性 `synth_idle` 兜底 |
| `welcome` | 挥手欢迎 | `welcome` | 人物右手（观众视角左侧）抬手欢迎，裸手腕无手表，不遮嘴/眼，闭唇微笑，首尾自然回归锚点 |
| `thinking` | 思考倾听 | `thinking` | 轻微侧头思考手势，手低于下巴，严禁托腮/遮嘴 |
| `explain_base` | 基础讲解 | `explain` | 胸腹前自然开口语手势，作为说话主基态，裸手腕且全程直视镜头 |
| `explain_left` | 引导左向 | `explain` | 人物右手（观众视角左侧）引导，切勿镜像 |
| `explain_right` | 引导右向 | `explain` | 人物左手（观众视角右侧）引导，切勿镜像 |
| `explain` | 强调讲解 | `explain` | 双手胸前强调重点，幅度自然且全程不挡面部 |
| `happy` | 开心赞许 | `happy` | 闭唇亲和微笑（**零露齿、零张口**，避免与实时修嘴冲突） |
| `nod` | 点头认可 | `nod` | 轻柔肯定点头，避免大幅低头遮眼 |

> **构图建议**：为避免口型推理阶段大幅上采样导致嘴部发糊，建议采用**胸像或中近景构图**（1080×1920 下人脸框尽量宽大清晰），全片闭唇、无音轨、固定机位。

## 二、极简代码硬规格校验（`verify.py`）

代码层只校验 **100% 确定性、零误杀** 的工程硬指标，并产出供视觉 Agent 审片的拼接预览：

| 校验项 | 24fps 母带 (`qa/qa_report.json`) | 25fps 适配器 (`qa/adapter_report.json`) |
| :--- | :--- | :--- |
| 分辨率 / 帧率 / 帧数与时长 | `1080x1920`, `24/1`, `96` 帧 (`4.00s`) | `1080x1920`, `25/1`, `100` 帧 (`4.00s`) |
| 编码与封装规范 | H.264 High, `yuv420p`, `bt709`, `-bf 0`, 无音轨, `faststart` (`moov` 在 `mdat` 之前) | H.264, `yuv420p`, `-bf 0`, 无音轨 |
| 关键帧与无损直拼 | 每态仅首尾双 I 帧 (`[0, N-1]`)；12 段 `ffmpeg -c copy` 无损直拼帧数精确匹配且每个切点边界均为关键帧（兼容 `ffprobe 4.4.2` SEI 输出） | 同左，且路由覆盖全 9 态、`worker_model` 与目标引擎一致 |
| 审片产物输出 | 输出 `qa/splice_verify.mp4`（12 段拼接预览）与 `qa/seam_contact_sheet.png`（9 态中帧总览），并在 `qa_report.json` 的 `visual_review_targets` 列出锚点图、拼接预览与全部单态路径 | — |
| **烘焙硬闸门 (`bake`)** | 强制校验两份报告均为 `PASS` + 引擎路由一致 + **所有母片与 25fps 片段 `sha256` 未篡改**；任一项不满足立即拒绝（退出码 `2`） | 同左 |

## 三、视觉 Agent 开放式审片 + 自动重抽闭环

在代码层 `verify` 通过后，**必须**将 `visual_review_targets` 中的 **定妆锚点图（`anchors/common_anchor.png`）+ 单态视频 / 12 段拼接预览（`qa/splice_verify.mp4`）** 直接提交给具备原生视频理解能力的多模态视觉 Agent（如 Gemini）目视体检，不再依赖任何脆弱的 OpenCV 像素阈值。

### 开放式审片清单（4 大维度）
1. **身份与全程清晰度**：人脸五官与锚点图一致，无变脸、无中段发糊或“清晰→发糊→清晰”闪烁；
2. **服装、发型、手腕与配饰**：服装材质、颜色、领口、发型与锚点图一致；**手腕保持裸露**，无凭空增删手表、手环、戒指或其它饰品；
3. **肢体、手指自然度与眼神**：手臂与手指无畸形/多指/穿模，**眼神全程直视镜头**、表情自然、闭唇无露齿；
4. **动作完成度与拼接过渡**：动作语义到位且首尾自然回待机锚点，12 段拼接切点顺滑无重影、溶图或闪切。

### 闭环返修规则
- **定位即重抽**：视觉 Agent 发现任何肉眼硬伤时，明确指出**具体状态名、时间点与问题类型**，据此微调提示词或直接重抽该单态（严格遵守单次任务的预算上限，避免无限循环）；
- **单态无漂移替换**：替换失败状态的原始视频后，运行 `avatar-pack rebuild --spec <spec.yaml> --only-states <state>`（严格复用已冻结的 `anchors/common_anchor.png`），再次交由视觉 Agent 复审；
- **过审后烘焙与人工终审**：全部 9 态及 12 段拼接预览经视觉 Agent 审片通过后，再执行 `export-adapter` / `verify-adapter` / `bake`，最终呈人工终审验收。

## 四、可插拔 `VideoGenProvider`

`avatar_pack` 通过标准 Protocol `VideoGenProvider` 解耦外部素材来源：

1. **`local_import`（默认，零成本本地闭环）**：导入由原生 1080p 首尾同帧 I2V（推荐 Vertex `gemini-omni-1.2-flash`）或其他本地来源产出的 9 段视频（`demo_<state>.mp4` 或 `<state>.mp4`）与定妆锚点图 `anchor.png`。
2. **`http_template`（社区扩展模板）**：标准 HTTP JSON 适配器，在 YAML 中配置 `endpoint_url`、`api_key_env` 与请求路径，即可对接 Vertex / Kling / Veo / Wan 或自建网关。

## 五、实操步骤（默认样例前缀 `demo`）

```bash
# 1. 安装与环境自检（仅依赖 ffmpeg / ffprobe，无第三方换脸或人脸识别权重）
pip install -e ./skills/avatar-pack
avatar-pack doctor

# 2. 导入原始视频并构建母带 + 极简硬规格校验 + 导出拼接预览与 25fps 适配器
avatar-pack build --spec ./skills/avatar-pack/examples/project.local_import.yaml

# 3. 将 anchors/common_anchor.png + qa/splice_verify.mp4（及异常单态 clips/demo_<state>.mp4）
#    交由多模态视觉 Agent 按上方 4 大维度审片；若某态有硬伤，替换原片后单态返修：
avatar-pack rebuild --spec ./skills/avatar-pack/examples/project.local_import.yaml --only-states explain_right

# 4. 全部过审后复核适配器并执行烘焙（支持 --dry-run 校验全部 SHA-256 闸门）
avatar-pack verify-adapter --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk
avatar-pack bake --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk --dry-run
```

## 六、输出目录结构 (`<character_id>_v1/`)

```text
demo_v1/
├── manifest.json                         # 权威清单（含各态 sha256 与规格校验摘要）
├── anchors/common_anchor.png             # 冻结定妆锚点（1080×1920）
├── clips/demo_<state>.mp4                # 9 条 24fps/96f 无缝母带
├── qa/
│   ├── qa_report.json                    # ffprobe 硬规格 + 无损直拼报告 + visual_review_targets
│   ├── adapter_report.json               # 25fps/100f 适配器与路由质检报告
│   ├── splice_verify.mp4                 # 12 段无损直拼预览片（交视觉 Agent 审片）
│   └── seam_contact_sheet.png            # 9 态中帧总览图
└── adapters/livetalking/
    ├── clips_25fps/demo_<state>.mp4      # 9 条 25fps/100f 烘焙输入片段
    ├── avatar_emotions.fragment.json     # TalkAlive 情绪路由片段
    └── adapter_manifest.json             # 适配器清单与 sha256
```
