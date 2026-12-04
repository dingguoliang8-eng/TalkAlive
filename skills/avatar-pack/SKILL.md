---
name: avatar-pack
description: Build, seam-lock, verify, and prepare seamless 9-state digital human video packs for TalkAlive using pluggable VideoGenProvider adapters (default zero-cost local_import or custom HTTP APIs).
---

# TalkAlive 9-State Seamless Avatar Pack Skill (`avatar-pack`)

`avatar-pack` 将用户自带的本地视频（或任意外部图生视频 API 生成的 9 态素材）标准化为**任意两态硬切零跳变**的 9 态实时数字人底片包，并通过机械编码、SSIM/MAD 锁边、12 段无损直拼与 SHA-256 硬门禁后，导出 25fps / 100 帧 LiveTalking 适配器以供 `musetalk` / `quicktalk` / `wav2lip` 引擎烘焙。

## 一、核心契约与 9 态动作规范

**统一同域锚点与一致性流水线**：
所有 9 条动作视频的首帧（frame `0`）与末帧（frame `N-1`）都锁死在同一张冻结锚点 `anchors/common_anchor.png`，并强制闭合 GOP 与首尾双 I 帧，确保运行期在 `N-1 → 0` 帧锚点无缝切态。为杜绝跨色域硬覆写引起的「4 秒周期变脸 / 变色 / 轮廓重影」，标准处理链路为：

```text
同域公共锚点 (canonical_anchor)
  → 几何仿射对齐 (align: scale + translate)
  → 逐帧人脸身份锁定 (face-lock: InsightFace + inswapper_128, 可选强一致模式)
  → 逐帧时间平滑肤色/曝光对齐 (per-frame Gaussian-smoothed Lab)
  → 逐帧静态背景锁定 (lock-bg: MediaPipe portrait matting + 静态锚点背景合成)
  → 余弦锁边 + 首尾 I 帧 (seamlock)
  → 真 Face-ID + 逐帧肤色/背景/几何门禁 + 1:1 脸部特写审计拼图 (verify)
```

- **同域公共锚点（推荐默认 `canonical_ref`）**：从同域参考视频（优先 `idle.mp4`，无动态待机片时取首条动作片）抽取静止首帧作为 `common_anchor.png`，取代拿不同色域的外部静态 I2I PNG 直接覆写 V2V 视频首尾帧（仍保留 `--reuse-anchor` / `anchor_image` 兼容旧参数）。
- **逐帧人脸身份锁定（`--face-lock` / `avatar-pack face-lock`）**：基于 `InsightFace`（`buffalo_l` 检测与 ArcFace 特征）+ `inswapper_128.onnx`，结合 ROI 轻锐化与内脸肤色 Lab 无缝融合，将全片五官与脸型强锁定至 `common_anchor.png`，根治 V2V 中段变脸。
- **逐帧时间平滑肤色/曝光对齐 + 静态背景锁定（`--lock-bg`）**：逐帧跟踪人脸肤色与前景相对锚点的亮度/对比度/色温偏差并经时间域高斯滤波平滑校正，压平中段发白过曝；再通过人像前景分割（`selfie_segmenter.tflite`，Apache-2.0，带时间域平滑与羽化）将背景逐帧锁定回 `common_anchor.png` 的纯净静态背景，消除背景明暗渐变与闪烁。

| 状态 ID | 语义 | 情绪分组 | 关键拍摄/生成约束 |
| :--- | :--- | :--- | :--- |
| `idle` | 呼吸待机 | `neutral` | **优先使用真实动态待机片**（`raw/<character_id>_idle.mp4` 或 `raw/idle.mp4`），获得自然眨眼与微呼吸活人质感；仅未提供原始待机片时才退回本地确定性 `synth_idle` 零成本兜底 |
| `welcome` | 挥手欢迎 | `welcome` | 人物右手（观众视角左侧）抬手欢迎，不遮嘴/眼，闭唇微笑 |
| `thinking` | 思考倾听 | `thinking` | 轻微侧头思考手势，手低于下巴，严禁托腮/遮嘴，`\|yaw\| <= 16°` |
| `explain_base` | 基础讲解 | `explain` | 胸腹前自然开口语手势，作为说话主基态 |
| `explain_left` | 引导左向 | `explain` | 人物右手（观众视角左侧）引导，切勿镜像 |
| `explain_right` | 引导右向 | `explain` | 人物左手（观众视角右侧）引导，切勿镜像 |
| `explain` | 强调讲解 | `explain` | 双手胸前强调重点，幅度自然且全程不挡面部 |
| `happy` | 开心赞许 | `happy` | 闭唇亲和微笑（**零露齿、零张口**，避免与实时修嘴冲突） |
| `nod` | 点头认可 | `nod` | 轻柔肯定点头，避免大幅低头遮眼 |

> **清晰度建议（拍摄/生成前必读）**：为避免口型推理阶段大幅上采样导致嘴部发糊，建议采用**胸像或中近景构图**，使 1080×1920 原生画面中**人脸框宽度 ≥ 384 px**（理想 ≥ 512 px），且全片闭唇、无音轨、固定机位。

## 二、质量硬门禁阈值

| 门禁维度 | 24fps 母带 (`qa/qa_report.json`) | 25fps 适配器 (`qa/adapter_report.json`) |
| :--- | :--- | :--- |
| 分辨率 / 帧率 / 帧数 | `1080x1920`, `24/1`, `96` 帧 (4.00s) | `1080x1920`, `25/1`, `100` 帧 (4.00s) |
| 编码规范 | H.264 High, `yuv420p`, `bt709`, `-bf 0`, 无音轨 | H.264, `yuv420p`, `-bf 0`, 无音轨 |
| 关键帧 | 仅首尾双 I 帧 (`[0, N-1]`) | 仅首尾双 I 帧 (`[0, N-1]`) |
| 锚点与切点锁边 | `SSIM >= 0.993`, `MAD <= 0.45` | `SSIM >= 0.993`, `MAD <= 0.45` |
| **防作弊真实切点门禁** | 未硬覆写邻帧 `f[1]` / `f[-2]` vs 锚点 `SSIM >= 0.90`（堵死仅覆写首尾帧假通过） | — |
| **真 Face-ID 与逐帧一致性门禁** | 默认使用真实 `InsightFace` ArcFace（`buffalo_l`）逐帧密集抽检，余弦相似度 `>= 0.80`（**权重缺失时直接报错，绝不静默降级**，仅显式传 `--allow-heuristic-face` 才允许离线单测兜底）；人脸均亮 `\|ΔL\| <= 4.5`、高光 `p90 \|ΔL\| <= 4.0`、肤色 `ΔE <= 6.0`、长宽比漂移 `<= 8%`；边界人脸尺度差 `<= 4%` / 中心偏移 `<= 2.5%`；背景 `\|ΔL\| <= 4.0` / `ΔE <= 5.0` / 空间 `p95 ΔE <= 5.5`；躯干 `ΔE <= 12.0`；前景轮廓边界 `IoU >= 0.85` / 全片 `>= 0.65` | — |
| **1:1 脸部特写审计拼图** | `verify` 与 `audit-video` 强制输出 `qa/face_audit_sheet.png`（含 `ANCHOR` 与各态首/最差中段/尾帧 1:1 特写，直接叠加真实 Face-ID、`dL`/`p90`/`dE`/`BG` 与红绿 PASS/FAIL 边框） | — |
| 12 段无损直拼 | `ffmpeg -c copy` 帧数与关键帧数精确匹配 | `ffmpeg -c copy` 帧数精确匹配 |
| 口型安全 CV（可选 `[cv]`） | `MAR <= 0.08`（硬上限 `0.12`）、手不遮嘴、`\|yaw\| <= 16°` | 路由覆盖全 9 态且 `worker_model` 与目标引擎一致 |
| **烘焙硬闸门 (`bake`)** | 强制校验两份报告均为 `PASS` + 引擎路由一致 + **所有母片与 25fps 片段 `sha256` 未篡改**；任一项不满足立即拒绝（退出码 `2`） | 同左 |

## 三、可插拔 `VideoGenProvider` 接口

`avatar_pack` 通过标准 Protocol `VideoGenProvider` 解耦外部素材来源，**不绑定任何私有或付费工具**：

```python
class VideoGenProvider(Protocol):
    name: str
    def generate_image(self, prompt: str, refs: list[Path], out_file: Path, **kwargs) -> dict: ...
    def generate_video(self, prompt: str, start_img: Path, end_img: Path | None, out_file: Path, **kwargs) -> dict: ...
    def doctor(self) -> dict: ...
```

内置两种 Provider + 一个极简中立外部换皮命令钩子：
1. **`local_import`（默认，零成本本地闭环）**：直接导入用户自带的 9 段本地视频（`demo_<state>.mp4` 或 `<state>.mp4`，**推荐提供真实动态待机片 `demo_idle.mp4` / `idle.mp4` 获得活人质感**），也可只提供 8 段动作视频 + 1 张锚点图（无原始待机片时由本地 `synth_idle` 零成本兜底）。
2. **`http_template`（社区扩展模板）**：标准 HTTP JSON 适配器，只需在 YAML 中配置 `endpoint_url`、`api_key_env` 与请求路径，即可对接 Kling / Veo / Wan / Runway 或自建 ComfyUI 网关。
3. **`avatar-pack restyle --cmd`（极简中立外部命令钩子）**：不绑定任何特定厂商或私有 SDK，允许直接把任意本地脚本或第三方 V2V CLI 接入 9 态批处理（支持 `{input}`、`{output}`、`{state}`、`{anchor}` 占位符与 `--dry-run` / 断点缓存）：

```bash
# 干跑预览外部换皮命令（不执行）
avatar-pack restyle \
  --input-dir ./motion_pack \
  --output-dir ./restyled_raw \
  --anchor ./ref_character.png \
  --cmd "my-v2v-cli --in {input} --out {output} --ref {anchor}" \
  --dry-run
```

> **色域、对齐、强一致与模型合规说明**：
> - 编码与归一化链路统一强制执行准确的 BT.709（`tv` range）色彩矩阵转换与精确舍入（`CRF=8`），消除多代重编导致的色偏/闪亮；`build` 支持组合开启 `--face-lock` 与 `--lock-bg` 完成端到端强一致处理，同时提供独立子命令 `avatar-pack canonical-anchor`、`avatar-pack align`、`avatar-pack face-lock` 与 `avatar-pack audit-video` 便于单条调试与实片审计。
> - **第三方模型权重合规边界**：本仓库**不提交任何大体积第三方模型权重**，所有模型均通过 CLI 参数、环境变量或本机缓存目录按需加载：
>   - 真 Face-ID（`buffalo_l`，默认 `~/.insightface/models/buffalo_l/`，环境变量 `TALKALIVE_INSIGHTFACE_ROOT`）：InsightFace 预训练模型（**仅限非商用研究许可**，请遵守上游 InsightFace 许可证）。
>   - 逐帧人脸身份锁定（`inswapper_128.onnx`，默认 `~/.insightface/models/inswapper_128.onnx`，环境变量 `TALKALIVE_INSWAPPER_MODEL`）：InsightFace 模型（**仅限非商用研究许可**）。
>   - 逐帧静态背景锁定（`selfie_segmenter.tflite`，默认 `~/.cache/talkalive/models/selfie_segmenter.tflite`，环境变量 `TALKALIVE_MATTING_MODEL`）：Google MediaPipe 官方模型（**Apache-2.0**）。

## 四、`local_import` 实操步骤（默认样例前缀 `demo`）

### 1. 安装与环境自检

```bash
pip install -e ./skills/avatar-pack
# 如需启用 MediaPipe 人脸/闭唇/遮挡 CV 质检，可额外安装：
# pip install -e "./skills/avatar-pack[cv]"

avatar-pack doctor
```

### 2. 准备本地素材与配置

将 8 段动作视频（或 9 段全量视频）放入 `./my_videos/`，按 `demo_<state>.mp4`（或 `<state>.mp4`）命名，复制并编辑 `examples/project.local_import.yaml`：

```yaml
character_id: demo
output_root: ./dist
frames: 96
fps: 24
provider:
  kind: local_import
  import_dir: ./my_videos
  # 推荐默认不填 anchor_image（或设 anchor_mode: canonical_ref），自动从同域参考视频（优先 idle）抽帧作为公共锚点
  # anchor_mode: canonical_ref
  # 如需兼容外部静态图锚点可显式设置：
  # anchor_image: ./my_videos/anchor.png
bake:
  engine: musetalk
  worker_root: ./backends/livetalking
```

### 3. 一键构建、质检与 25fps 适配器验收

```bash
# （可选）原图预检，核查分辨率与推荐人脸宽度 >= 384px
avatar-pack precheck ./my_videos/anchor.png --mode photo

# 导入原始视频（build 阶段也会自动补齐 local_import）
avatar-pack videos --spec ./project.local_import.yaml

# 归一化 -> 冻结 common_anchor.png -> 本地合成呼吸 idle -> 余弦锁边 + 强制 I 帧
# -> 生成 qa/qa_report.json -> 导出 25fps/100f 适配器 -> 生成 qa/adapter_report.json
avatar-pack build --spec ./project.local_import.yaml

# 单独复核 25fps 适配器
avatar-pack verify-adapter --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk

# 单态返修（严格复用已冻结的 anchors/common_anchor.png，避免其余 8 态漂移）
avatar-pack rebuild --spec ./project.local_import.yaml --only-states explain_right
```

### 4. 引擎烘焙门禁检查与 GPU 离线烘焙执行

```bash
# 1) CPU 友好干跑：核验全部硬门禁（qa_report PASS + adapter_report PASS + 引擎路由一致 + 全部文件 sha256）
avatar-pack bake --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk --dry-run

# 2) 在具备 CUDA GPU 与权重的机器上执行真实逐态烘焙（调用 backends/livetalking/tools/bake_avatar.py）
#    自动生成 data/avatars/demo_<state>/ 并完成产物存在性/帧数核验后落盘 qa/bake_report.json
avatar-pack bake --pack-dir ./dist/demo_v1 --avatar-id demo --engine musetalk \
  --worker-root ./backends/livetalking --models-dir ./weights --output-dir ./data/avatars

# 3) Wav2Lip-256 / Wav2Lip-384 烘焙（仅限非商用研究，LRS2 限制）
avatar-pack export-adapter --pack-dir ./dist/demo_v1 --avatar-id demo --engine wav2lip
avatar-pack verify-adapter --pack-dir ./dist/demo_v1 --avatar-id demo --engine wav2lip
avatar-pack bake --pack-dir ./dist/demo_v1 --avatar-id demo --engine wav2lip --wav2lip-size 384 \
  --worker-root ./backends/livetalking --models-dir ./weights --output-dir ./data/avatars

# 4) 实验性 QuickTalk 引擎（仅限学习/非商用研究，必须显式开启 ENABLE_QUICKTALK=1）
avatar-pack export-adapter --pack-dir ./dist/demo_v1 --avatar-id demo --engine quicktalk
avatar-pack verify-adapter --pack-dir ./dist/demo_v1 --avatar-id demo --engine quicktalk
ENABLE_QUICKTALK=1 avatar-pack bake --pack-dir ./dist/demo_v1 --avatar-id demo --engine quicktalk \
  --worker-root ./backends/livetalking --models-dir ./weights --output-dir ./data/avatars
```

> 也可直接单独调用底层烘焙入口执行单态预检或烘焙：
> `python backends/livetalking/tools/bake_avatar.py --engine musetalk --video <clip.mp4> --avatar-id demo_idle --models-dir ./weights --output-dir ./data/avatars [--check-only]`

## 五、输出目录结构 (`<character_id>_v1/`)

```text
demo_v1/
├── manifest.json                         # 权威清单（含各态 sha256 与质检摘要）
├── anchors/common_anchor.png             # 冻结公共锁边锚点
├── clips/demo_<state>.mp4                # 9 条 24fps/96f 无缝母带
├── qa/
│   ├── qa_report.json                    # 母带编码/锁边/12段直拼质检报告
│   ├── adapter_report.json               # 25fps/100f 适配器与路由质检报告
│   ├── splice_verify.mp4                 # 12 段无损直拼验证片
│   ├── seam_contact_sheet.png            # 9 态中帧总览图
│   └── face_audit_sheet.png              # 1:1 脸部特写审计拼图（含真 Face-ID/dL/dE/BG 标注）
└── adapters/livetalking/
    ├── clips_25fps/demo_<state>.mp4      # 9 条 25fps/100f 烘焙输入片段
    ├── avatar_emotions.fragment.json     # TalkAlive 情绪路由片段
    └── adapter_manifest.json             # 适配器清单与 sha256
```
