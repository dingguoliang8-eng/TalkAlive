---
name: avatar-pack
description: Build, seam-lock, verify with 4 hard quality gates, and prepare seamless 9-state 1080p start-end-locked I2V digital human video packs for TalkAlive (recommended Vertex gemini-omni-1.2-flash native 1080p or local_import).
---

# TalkAlive 9-State Seamless Avatar Pack Skill (`avatar-pack`)

`avatar-pack` 面向 **原生 1080×1920 首尾同帧硬锁 I2V** 路线（推荐 Vertex `gemini-omni-1.2-flash` 原生 1080p，同时保留 `local_import` 通用本地导入与 `http_template` 接口），将 9 态动作底片标准化为**任意两态硬切零跳变**的实时数字人底片包，并通过 **4 条硬质量门禁**、12 段无损直拼与 SHA-256 校验后，导出 25fps / 100 帧 LiveTalking 适配器以供 `musetalk` / `quicktalk` / `wav2lip` 引擎烘焙。

## 一、核心路线与 9 态动作规范

### 原生 1080×1920 首尾同帧硬锁 I2V 流水线

```text
单张 1080×1920 锚点图 (common_anchor.png)
  → 原生 1080p 首尾同帧硬锁 I2V 生成（推荐 Vertex gemini-omni-1.2-flash）或 local_import 导入
  → BT.709 归一化 (1080×1920, 24fps, 96 帧, CRF=8)
  → 轻量余弦锁边 + 首尾双 I 帧 (seamlock)
  → 4 条硬门禁核验 + 12 段无损直拼 (verify；任一门禁不通过即 FAIL，供自动重抽)
  → 导出 25fps / 100 帧 LiveTalking 适配器与 SHA-256 烘焙闸门 (export-adapter / bake)
```

### 外观白名单与配饰黑名单（已内置 `prompts_9states.json`）

- **外观白名单**：固定人物五官/发型/肤质、固定服装材质与领口剪裁、固定全身/胸像站位与机位、**全程眼神直视镜头**、全片闭唇无齿无音轨。
- **配饰黑名单**：**裸手腕**（严禁手表、智能手表、手环、手链、袖扣）、严禁戒指/胸针/墨镜/新增道具，杜绝跨段凭空多出配饰或衣褶轮廓漂移。

| 状态 ID | 语义 | 情绪分组 | 关键拍摄/生成约束 |
| :--- | :--- | :--- | :--- |
| `idle` | 呼吸待机 | `neutral` | **优先使用真实动态待机片**（`raw/<character_id>_idle.mp4` 或 `raw/idle.mp4`），获得自然眨眼与微呼吸；未提供时自动退回本地确定性 `synth_idle` 兜底 |
| `welcome` | 挥手欢迎 | `welcome` | 人物右手（观众视角左侧）抬手欢迎，裸手腕无手表，不遮嘴/眼，闭唇微笑，首尾自然回归锚点 |
| `thinking` | 思考倾听 | `thinking` | 轻微侧头思考手势，手低于下巴，严禁托腮/遮嘴，`\|yaw\| <= 16°` |
| `explain_base` | 基础讲解 | `explain` | 胸腹前自然开口语手势，作为说话主基态，裸手腕且全程直视镜头 |
| `explain_left` | 引导左向 | `explain` | 人物右手（观众视角左侧）引导，切勿镜像 |
| `explain_right` | 引导右向 | `explain` | 人物左手（观众视角右侧）引导，切勿镜像 |
| `explain` | 强调讲解 | `explain` | 双手胸前强调重点，幅度自然且全程不挡面部 |
| `happy` | 开心赞许 | `happy` | 闭唇亲和微笑（**零露齿、零张口**，避免与实时修嘴冲突） |
| `nod` | 点头认可 | `nod` | 轻柔肯定点头，避免大幅低头遮眼 |

> **清晰度建议（生成/拍摄前必读）**：为避免口型推理阶段大幅上采样导致嘴部发糊，采用**胸像或中近景构图**，使 1080×1920 原生画面中**人脸框宽度 ≥ 384 px**（理想 ≥ 512 px），且全片闭唇、无音轨、固定机位。

## 二、4 条硬质量门禁与机械规格（`verify.py`）

任一条硬门禁不通过即整体 `FAIL`（并在 `qa/qa_report.json` 中标明 `failed_gates` 与 `failed_states`，供自动重抽失败状态）：

| 门禁维度 | 24fps 母带 (`qa/qa_report.json`) | 25fps 适配器 (`qa/adapter_report.json`) |
| :--- | :--- | :--- |
| 分辨率 / 帧率 / 帧数 | `1080x1920`, `24/1`, `96` 帧 (4.00s) | `1080x1920`, `25/1`, `100` 帧 (4.00s) |
| 编码规范 | H.264 High, `yuv420p`, `bt709`, `-bf 0`, 无音轨 | H.264, `yuv420p`, `-bf 0`, 无音轨 |
| 关键帧与首尾锚点锁边 | 仅首尾双 I 帧 (`[0, N-1]`)；`SSIM >= 0.990`, `MAD <= 0.65`（含 CRF=8 动态 GOP 量化容差） | 仅首尾双 I 帧 (`[0, N-1]`)；`SSIM >= 0.993`, `MAD <= 0.45` |
| **门禁 1｜中段清晰度** | 以 `anchor_ref` 为基准，主体中段任意帧人脸锐度（Laplacian Variance）`>= 85%`（边界锁边过渡区硬底线 `>= 55%`），拦死“清晰→发糊→清晰”闪烁 | — |
| **门禁 2｜过渡段重影** | 12 段无损直拼每个切点前后 **±12 帧**的线性叠化双边缘重影得分（`lin_err <= 0.32` 且双影 `<= 0.30`）、帧间跳变残差（`step MAD <= 8.0`）与切点邻域残差校验（区分真叠化重影与自然连续运动） | 12 段无损直拼帧数与关键帧精确匹配 |
| **门禁 3｜跨段全身外观一致性** | 跨段比对全身外轮廓（边界 `IoU >= 0.85` / 全片 `>= 0.65`）、衣着区域色差（`ΔE <= 8.0`）与纹理相似度（`>= 0.75`）、手腕区域（首尾静止 `p95 ΔE <= 12.0` / 高差面积 `<= 8%` + 中段宽臂/前臂 `p95 ΔE <= 35.0`，拦死抬手中段手表）+ **只读内脸 ArcFace**（跨态互比 `>= 0.80`，单段对静止锚点 `mean >= 0.72` / `min >= 0.60`，权重缺失直接报错） | — |
| **门禁 4｜首尾姿态回归** | 校验动作首尾各帧（避开 `f[0]`/`f[-1]`）的**头位**（中心偏移 `<= 2.5%` / 尺度差 `<= 4%`）、**肩线**（垂直偏移 `<= 2.5%` / `IoU >= 0.85`）、**手位**（手部活动区 `IoU >= 0.85` / `MAD <= 8.0`）及邻帧 `SSIM >= 0.90`，确保自然回归待机锚点、不靠长叠化硬拉 | — |
| 口型安全 CV（可选 `[cv]`） | `MAR <= 0.08`（硬上限 `0.12`）、手不遮嘴、`\|yaw\| <= 16°` | 路由覆盖全 9 态且 `worker_model` 与目标引擎一致 |
| **烘焙硬闸门 (`bake`)** | 强制校验两份报告均为 `PASS` + 引擎路由一致 + **所有母片与 25fps 片段 `sha256` 未篡改**；任一项不满足立即拒绝（退出码 `2`） | 同左 |

## 三、可插拔 `VideoGenProvider` 与权重合规边界

`avatar_pack` 通过标准 Protocol `VideoGenProvider` 解耦外部素材来源：

```python
class VideoGenProvider(Protocol):
    name: str
    def generate_image(self, prompt: str, refs: list[Path], out_file: Path, **kwargs) -> dict: ...
    def generate_video(self, prompt: str, start_img: Path, end_img: Path | None, out_file: Path, **kwargs) -> dict: ...
    def doctor(self) -> dict: ...
```

内置两种 Provider：
1. **`local_import`（默认，零成本本地闭环）**：直接导入由原生 1080p 首尾同帧 I2V（推荐 Vertex `gemini-omni-1.2-flash`）或其他本地来源产出的 9 段视频（`demo_<state>.mp4` 或 `<state>.mp4`）与锚点图 `anchor.png`。
2. **`http_template`（社区扩展模板）**：标准 HTTP JSON 适配器，在 YAML 中配置 `endpoint_url`、`api_key_env` 与请求路径，即可对接 Vertex / Kling / Veo / Wan 或自建网关。

> **第三方模型权重合规边界**：本仓库**不提交任何第三方模型权重**。
> - **只读内脸 ArcFace 身份比对（`face_id.py`，不做换脸）**：使用 InsightFace `buffalo_l`（默认 `~/.insightface/models/buffalo_l/`，环境变量 `TALKALIVE_INSIGHTFACE_ROOT`；仅限非商用研究许可，请遵守上游 InsightFace 许可证）。权重缺失时 `verify` 直接报错退出，仅离线合成单测可显式传 `--allow-heuristic-face`。

## 四、实操步骤（默认样例前缀 `demo`）

### 1. 安装与环境自检

```bash
pip install -e ./skills/avatar-pack
# 如需启用 MediaPipe 人脸/闭唇/遮挡 CV 质检，可额外安装：
# pip install -e "./skills/avatar-pack[cv]"

avatar-pack doctor
```

### 2. 准备本地素材与配置

将 9 段 1080×1920 首尾同帧 I2V 视频与锚点图放入 `./my_videos/`，按 `demo_<state>.mp4`（或 `<state>.mp4`）与 `anchor.png` 命名，编辑 `examples/project.local_import.yaml`：

```yaml
character_id: demo
output_root: ./dist
frames: 96
fps: 24
provider:
  kind: local_import
  import_dir: ./my_videos
  anchor_image: ./my_videos/anchor.png
bake:
  engine: musetalk
  worker_root: ./backends/livetalking
```

### 3. 一键构建、4 条硬门禁质检与 25fps 适配器验收

```bash
# （可选）锚点图预检，核查分辨率与推荐人脸宽度 >= 384px
avatar-pack precheck ./my_videos/anchor.png --mode photo

# 导入原始视频（build 阶段也会自动补齐 local_import）
avatar-pack videos --spec ./project.local_import.yaml

# 归一化 -> 冻结 common_anchor.png -> 轻量锁边 + 首尾 I 帧
# -> 4 条硬门禁核验 (qa/qa_report.json) -> 导出 25fps/100f 适配器 (qa/adapter_report.json)
avatar-pack build --spec ./project.local_import.yaml

# 单独复核母带（4 条硬门禁）与 25fps 适配器
avatar-pack verify --pack-dir ./dist/demo_v1 --prefix demo
avatar-pack verify-adapter --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk

# 单态重抽返修（严格复用已冻结的 anchors/common_anchor.png，避免其余 8 态漂移）
avatar-pack rebuild --spec ./project.local_import.yaml --only-states explain_right
```

### 4. 引擎烘焙门禁检查与 GPU 离线烘焙执行

```bash
# 1) CPU 友好干跑：核验全部硬门禁（qa_report PASS + adapter_report PASS + 引擎路由一致 + 全部文件 sha256）
avatar-pack bake --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk --dry-run

# 2) 在具备 CUDA GPU 与权重的机器上执行真实逐态烘焙
avatar-pack bake --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk \
  --worker-root ./backends/livetalking --models-dir ./weights --output-dir ./data/avatars
```

## 五、输出目录结构 (`<character_id>_v1/`)

```text
demo_v1/
├── manifest.json                         # 权威清单（含各态 sha256 与质检摘要）
├── anchors/common_anchor.png             # 冻结公共锚点（1080×1920）
├── clips/demo_<state>.mp4                # 9 条 24fps/96f 无缝母带
├── qa/
│   ├── qa_report.json                    # 机械编码 + 4 条硬门禁 + 12 段直拼质检报告
│   ├── adapter_report.json               # 25fps/100f 适配器与路由质检报告
│   ├── splice_verify.mp4                 # 12 段无损直拼验证片
│   ├── seam_contact_sheet.png            # 9 态中帧总览图
│   └── face_audit_sheet.png              # 1:1 脸部特写审计拼图（含只读 Face-ID 与最差锐度比标注）
└── adapters/livetalking/
    ├── clips_25fps/demo_<state>.mp4      # 9 条 25fps/100f 烘焙输入片段
    ├── avatar_emotions.fragment.json     # TalkAlive 情绪路由片段
    └── adapter_manifest.json             # 适配器清单与 sha256
```
