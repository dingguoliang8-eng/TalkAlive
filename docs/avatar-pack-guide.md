简体中文 | [English](avatar-pack-guide_en.md)

# 🎨 1 张照片定制你的专属 9 态数字人（`avatar-pack` Skill 保姆级指南）

> **核心结论**：想把自己的形象放进 TalkAlive，**不要自己手搓单段视频直接硬塞**，请直接通过项目内置的 **`skills/avatar-pack`**（AI Agent Skill + 标准化 CLI）来生产。只需 **1 张合规的竖屏半身/胸像照片**，就能稳定产出**无缝切态、真动态呼吸待机、过双门禁质检**的 9 态数字人底片包。

---

## 1. 为什么一定要用 `skills/avatar-pack`（别自己手搓单图视频）

很多开发者第一次做数字人，习惯直接拿生视频模型生成几段普通视频丢进引擎，结果上线就遇到 3 个经典翻车点：

| 常见翻车痛点 | 自己手搓单图视频的后果 | `skills/avatar-pack` 如何解决 |
| :--- | :--- | :--- |
| **1. 切动作闪屏、跳帧、色偏** | 每段视频起止姿势、光线、色彩矩阵（BT.601/BT.709）不一致，状态一切换画面就“啪”地闪一下 | 强制 **9 态首尾同图硬锁** + 统一冻结 `common_anchor.png` + **显式 BT.709（`CRF=8`）** + **10 帧余弦 `seamlock` 与首尾双 I 帧**，12 段无损直拼零闪切 |
| **2. 待机像“纸片人”一动不动** | 偷懒只做 8 个动作态、拿静态照片做 2D 微缩放充当待机，说话一停人物瞬间石化 | 默认**真动态 `idle` 优先**（自然眨眼与微呼吸），云端与本地导入均默认产出真实 `idle`；若误缺 `idle` 回退 `synth_idle_fallback`，会在 CLI、构建报告和 `qa_report.json` 大声告警 |
| **3. 嘴部发糊、闭唇露齿、凭空长手表** | 喂了远景全身小脸照导致 MuseTalk 大幅上采样糊嘴；提示词没写约束导致闭唇段露齿或手腕凭空冒出智能手表 | 生成前先跑 **`avatar-pack precheck`** 拦截不合格底图；内置 9 态闭唇/裸手腕白黑名单提示词；构建后自动输出 `qa/splice_verify.mp4` 交由**多模态视觉 Agent 审片 + 单态返修** |

---

## 2. 方式 A（最推荐）：直接把 Skill 喂给你的 AI Agent 自动帮做

如果你平时使用 **Claude Code / Cursor / Codex / Antigravity / OpenClaw** 等支持 Skill 的 AI 编码/执行 Agent，**完全不需要自己一条条敲命令**——直接加载仓库里的 [`skills/avatar-pack/SKILL.md`](../skills/avatar-pack/SKILL.md)，让 Agent 按规范全自动执行。

### 2.1 在主流 AI 工具中加载 Skill

- **Claude Code / Codex / OpenClaw**：在 TalkAlive 仓库根目录启动会话，直接引用 `@skills/avatar-pack/SKILL.md`（或把 `skills/avatar-pack/` 注册为本地 Skill 目录）。
- **Cursor**：在 Chat / Composer 中输入 `@skills/avatar-pack/SKILL.md` 挂载规则，再粘贴下方提示词。
- **Antigravity**：在项目工作区直接说明“按 `skills/avatar-pack/SKILL.md` 执行”，Agent 会自动读取并按流水线编排 CLI 与视觉审片闭环。

### 2.2 开箱即用的一句话提示词模板（直接抄作业）

把 `<你的照片路径>`、`<角色ID>` 和 `<选定路线>` 替换后发给你的 Agent 即可：

```text
请严格按照 skills/avatar-pack/SKILL.md 的规范，帮我把 ./my_photo.png 做成 TalkAlive 可用的 9 态数字人底片包（character_id: my_avatar）。

要求：
1. 先执行 avatar-pack doctor，并严格执行原图初筛硬门槛（可辅以 avatar-pack precheck ./my_photo.png --mode source），亲自看图给出 PASS_DIRECT / PASS_FOR_STEP0 / REJECT 三档裁决；若命中硬伤立即拦停并告诉我换图建议；
   - 若通过初筛，与我确认定妆三项自选（定妆来源 upload/generate/cast、景别比例 full_body 全身 4%/92%/4% / three_quarter 七分身 / half_body 半身、背景选择 hologram_pure_black / hologram_dark / studio_light / studio_white / green_screen 纯绿幕或自定义 background_image），通过 avatar-pack anchor-prompt 生成标准定妆锚点图，过 precheck（绿幕同时核查四角均匀度）后发给我审脸确认，我确认后再进入多态生视频；
2. 走【主推路线 1：Google Flow / Gemini（google_gflow / google_gemini），或主推路线 2：阿里云百炼 Wan2.7 全家桶（aliyun_dashscope），或开放扩展路线经 local_import / http_template 接入自定义模型】生成或导入全部状态，必须包含真实动态呼吸待机 idle，严禁退回静态待机降级；
3. 运行 avatar-pack build 完成 BT.709 归一化、seamlock 锁边、ffprobe 硬规格校验与 25fps 适配器导出；
4. 检查 anchors/common_anchor.png、qa/splice_verify.mp4 与各单态视频做视觉审片（查身份清晰度、闭唇无露齿、裸手腕无手表、切点无闪跳），发现问题单态返修并运行 avatar-pack rebuild --only-states <state>；
5. 全部过审后运行 avatar-pack verify-adapter 和 avatar-pack bake --dry-run，最后把产出目录与挂载进 TalkAlive 的命令汇总给我。
```

---

## 3. 方式 B（开发者命令行手动跑）：从 1 张照片到 9 态底片完整流程（Step 0 → Step 5）

> 以下所有命令默认在 **TalkAlive 仓库根目录** 执行。

### Step 0.0：Agent 看图初筛硬门槛（调用任何生成模型前必检）

收到用户上传的照片后，**在调用任何生图/生视频模型之前，Agent 必须先亲自“看图”完成 6 项视觉初筛**（单人清晰度、角度眼神、五官与嘴部无遮挡、光线可辨识度、景别需求匹配度——如选全身照却只给了大头照时须明确提示风险或建议改半身照、以及是否已合规直通），并给出明确三档裁决：

- **`PASS_DIRECT`（已合规定妆锚点）**：9:16 高清、正脸直视、闭唇零露齿、裸手腕、光影背景干净 → 可直接走 `upload` 路径（也允许用户选择走 Step 0 精修/换背景/换景别）；
- **`PASS_FOR_STEP0`（适合进 Step 0 精修定妆）**：清晰单人正脸/微侧脸、五官可辨识，但背景杂乱/非 9:16/光线平暗/露齿/戴手表等 → 明确说明 Step 0 将修正的问题，确认三项自选后生成定妆锚点图；
- **`REJECT`（硬拦停，零生成消耗）**：多人未明确主体、严重模糊/低像素、大角度侧脸/俯仰角过大、墨镜/口罩/刘海/手遮挡眼嘴、极端逆光/过曝死白/死黑、严重畸变或卡通化无法还原真脸 → **立即拦停并逐项说明原因与换图建议**，绝不浪费生成额度。

命令行可先运行 `avatar-pack precheck ./raw_photo.jpg --mode source` 做分辨率/清晰度/曝光/人脸检出的客观量化初筛（输出 `verdict: pass_for_step0 | reject` 与具体原因；**机械初筛仅作辅助，不替代 Agent 亲自看图复核**）。

---

### Step 0：定妆锚点图准备（标准前置步骤 · 用户三项自选菜单）

在生成 9 态视频前，必须先锁定一张合规的 **9:16 竖屏定妆锚点图（推荐 `1080×1920`）**。用户可在 Step 0 自由组合以下 **3 项菜单**：

1. **① 定妆来源（`anchor_mode: auto | upload | generate`）**：
   - **直接上传合规定妆图（`upload`）**：配置 `provider.anchor_image` 并跑 `avatar-pack precheck ./anchor.png --mode anchor`；
   - **提供原图由 Skill 生成精修定妆图（`generate`）**：统一遵循**第一优先级：身份骨相绝对保真（严禁换脸/网红脸/塑料磨皮/改变年龄感） + 第二优先级：影棚级专业出镜精修（主光柔光箱 + 自然眼神光 + 轻微发丝轮廓光、保留真实肤质与毛孔的自然气色、整理碎发与衣领褶皱、挺拔放松体态、自然亲和闭唇微笑）**；
   - 默认 `auto`：配置了 `provider.anchor_image` 自动走 `upload`，未配置自动走 `generate`。
2. **② 景别比例（`framing: full_body | three_quarter | half_body`）**：
   - **全身照（`full_body` · 默认 `4% / 92% / 4%` 黄金比例）**：9:16 `1080×1920` 站姿默认按 **`4% / 92% / 4%`**（头顶留白 `4%` / 人物头到鞋底占高 `92%` / 脚底留白 `4%`，紧缩范围 `92%–94%`、头顶与脚底各 `3%–5%`；支持 `framing_ratios` 自定义三元组并由 `normalize_fullbody_framing()` 确定性对齐），完整露出双鞋自然踩地，原生人脸高度 **`~190–210 px`**（缩至 `540×960` 仍保持 `>= 95 px`）；
   - **七分身（`three_quarter` · 大腿中段/膝上取景）**：9:16 `1080×1920` 居中正面构图，头顶留白 **`~7%–9%`**，双肩、双臂与双手自然完整留在画内且手指不裁切底边，原生人脸宽度 **`>= 384 px`**（理想 `>= 512 px`），兼顾手势表现力与高清晰度口型像素；
   - **半身照（`half_body` · 胸腰以上半身比例）**：9:16 `1080×1920` 居中半身近景构图，头顶留白 **`~7%–10%`**（DashScope 胸腰半身近景约 `~10%`），双肩与上臂/手势活动区完整在画内，原生人脸宽度 **`>= 384 px`**（理想 `>= 512 px`）。
3. **③ 背景选择（`background_preset` / 自定义 `background_image`）**：
   - **纯绿幕抠像预设（`green_screen`）**：均匀柔光哑光纯绿幕 `#00FF00` 背景（无褶皱、无暗角、无地平线、无反光、无脚底硬阴影），配微暖/中性轮廓光防绿边溢色，强避绿色/青色系衣物与反光饰品；内置非阻断四角均匀度质检 `check_green_screen_corners`（四角 `G - max(R, B) >= 80` 且绿通道/绿差极差 `<= 25`，不足时写入 `WARN` 建议重出）。导入 TalkAlive Studio 后可直接在 **WebGL2 实时抠像工作台**一键替换背景；
   - **标准内置棚拍预设**：支持 `hologram_pure_black`（全息透明屏纯黑 `#000000`）、`hologram_dark`（深蓝暗棚）、`studio_light`（柔光浅蓝灰/中性灰渐变棚拍）、`studio_white`（纯白商业影棚）；
   - **自定义背景图（`background_image`，兼容旧字段 `stage_background`）**：按 `[source_photo, background_image]` 顺序传图，选用 `custom_background_prompt`，严守人物身份骨相与服饰一致、完成专业出镜精修并自然融合进背景（锁定机位透视与环境柔光，禁止生硬抠图贴纸感）。

```bash
# 1. 按选定景别（full_body / three_quarter / half_body）与背景预设获取 Step 0 固化提示词与 framing_spec
avatar-pack anchor-prompt --source-photo ./raw_photo.jpg --framing full_body
avatar-pack anchor-prompt --source-photo ./raw_photo.jpg --framing three_quarter --background-preset green_screen --json
avatar-pack anchor-prompt --source-photo ./raw_photo.jpg --framing half_body --background-image ./my_bg.png --json

# 2. 对生成的（或上传的）定妆锚点图做 precheck，并由你本人目视审脸确认后再进入多态生视频
avatar-pack precheck ./anchor.png --mode anchor
```

> **审脸确认闸门**：拿到定妆锚点图并通过 `precheck` 后，请务必目视确认**人脸像本人、闭唇零露齿、裸手腕无手表、光影自然**；若在 YAML 中开启 `review: true`，流水线会自动停在审脸确认闸门，确认后传 `--confirm-anchor` 再进入 9 态生视频。

---

### Step 1：安装工具并做环境自检

`avatar-pack` 代码层只依赖 `ffmpeg` / `ffprobe`，无需额外下载人脸识别或换脸权重：

```bash
pip install -e ./skills/avatar-pack
avatar-pack doctor
```

看到 `status: "PASS"` 且 `ffmpeg` / `ffprobe` 均就绪即可继续。

---

### Step 2：准备 1 张合规照片并执行 `precheck`

先对你的单张人物源图执行本地自检：

```bash
avatar-pack precheck ./my_photo.png --mode photo
```

#### 什么照片能过 vs 什么照片必翻车？

| 检查维度 | ✅ 能过的合规照（推荐标准） | ❌ 必翻车的雷区照（严禁使用） |
| :--- | :--- | :--- |
| **画幅与分辨率** | **9:16 竖屏**，`>= 720×1280`，推荐原生 **`1080×1920`** | 横屏 16:9、方图 1:1，或低于 720p 的模糊压缩图 |
| **景别与脸宽** | **半身 / 胸像中近景**（1080×1920 下人脸宽尽量 **`>= 384px`**） | 远景全身照 / 脸只占画面一小块（后续 MuseTalk 强行上采样必糊嘴） |
| **神态与嘴型** | **直视镜头**、**自然闭唇微笑（不露齿）**、表情放松 | 侧脸、低头看手机、大笑露齿或张嘴（与实时修嘴冲突导致双嘴重影） |
| **手腕与饰品** | **裸手腕**、无多余饰品，服装简洁利落、光线均匀 | 戴手表/智能表/手链/大戒指，或强逆光/复杂动态背景 |

---

### Step 3：生成多态底片（双主推已实测路线 + 开放扩展，必须含真动态 `idle`）

标准 9 态（展厅场景）与 8 态（直播场景）均以真动态呼吸待机为核心：
- **核心待机**：`idle`（**务必生成真实动态呼吸/眨眼视频**，不要空缺）
- **动作态**：`welcome`、`thinking`、`explain_base`、`explain_left`、`explain_right`、`explain`、`happy`、`nod`（同时支持 `avatar_style: realistic` 真人闭唇 `closed_lips` 与 `stylized_3d` 3D 卡通免烘焙 `animated_talk` 双模）

所有状态提示词规范均内置在 `skills/avatar-pack/avatar_pack/resources/prompts_9states.json` 与 `prompts.py`（已内置：**去重负面词**、**统一画面坐标系单侧出臂严禁 `hflip` 镜像**、**DashScope 清醒睁眼锁 `awake-eyes`**、**无主体词骨架防名人过滤**、**`welcome` 锁头与 `nod` 超轻微 1cm 平视点头**）。请按以下路线选用：

#### 主推路线 1（已实测打通）：`Google Flow / Gemini`（`google_gflow` / `google_gemini`）

内置的展厅男女主播（`demo-avatar` / `demo-avatar-male`）、桌播主播（`demo-avatar-gflow-livestream`）与 3D 样例（`demo-avatar-3d`）均由该路线端到端实测产出：

1. 使用 `google_gflow`（`nano3` + `omni-1.2-flash`，个人订阅省钱适配器）或 `google_gemini`（`gemini-nano-banana-3` + `gemini-omni-1.2-flash`，`GEMINI_API_KEY`），将同一张合规 `anchor.png` 同时设为**首帧（Start Frame）和尾帧（End Frame）**，生成 **`4s` / `9:16`** 全部静音视频（含真动态 `idle`）；
2. 若在 Google Flow 网页手动导出，将文件命名为 `demo_<state>.mp4`（或 `<state>.mp4`），连同 `anchor.png` 放入 `./input_videos/` 并套用 [`skills/avatar-pack/examples/project.local_import.yaml`](../skills/avatar-pack/examples/project.local_import.yaml)（默认 `1080×1920 / 96f @ 24fps`、`use_imported_idle: true`）：

```bash
cp skills/avatar-pack/examples/project.local_import.yaml ./my_avatar.yaml
# 或直接使用 CLI 预设：examples/project.google_gflow.yaml / examples/project.google_gemini.yaml
```

#### 主推路线 2（已实测打通）：`阿里云百炼 Wan2.7 全家桶`（`aliyun_dashscope`）

国内直连 `DASHSCOPE_API_KEY`，内置的白西装展厅 9 态（`demo-avatar-qwen-showroom`）与美妆直播 8 态（`demo-avatar-qwen-livestream`）均由该路线端到端实测产出：

1. **Step 0 定妆**：默认 `wan2.7-image-pro` 2K 异步接口 + 方案 B 2-Ref 严格角色隔离（兼容切 `qwen-image-3.0-pro`），内置 `state/jobs.json` 异步账本断点续查不重扣；
2. **Step 1 首尾帧生视频**：默认 `wan2.7-i2v`（`4s / 1080P`），内置**清醒睁眼锁（`awake-eyes`）**、纯中文正向无反激发词闭嘴模板，并在 `build` / `rebuild` 自动执行 **`[3:-1]` 首尾亮度跳变裁边**；
3. 复制 [`skills/avatar-pack/examples/project.aliyun_dashscope.yaml`](../skills/avatar-pack/examples/project.aliyun_dashscope.yaml)（支持 `--framing full_body | three_quarter | half_body` 与 `green_screen` 等全部背景预设）执行干跑与生成。

#### 开放基座扩展路线：自由接入任意开源 / 闭源生视频模型横评

`skills/avatar-pack` 是**模型无关的多态数字人基座包**，除上述双主推路线外，仍可通过以下 3 种标准接口自由接入任意开源或闭源生视频模型自行测试横评（统一复用提示词、首尾锁边、双门禁与视觉审片闭环）：
- **零代码本地导入（`local_import`）**：在任意平台、本地 GPU 工作流或 ComfyUI 生成首尾同图静音竖屏视频，直接套用 [`examples/project.local_import.yaml`](../skills/avatar-pack/examples/project.local_import.yaml)；
- **通用 HTTP 模板网关（`http_template`）**：改写 [`examples/project.http_template.yaml`](../skills/avatar-pack/examples/project.http_template.yaml) 中的 `endpoint_url`、`api_key_env` 与请求字段，对接任意外部 API 网关；
- **自定义 Python Provider（`VideoGenProvider`）**：实现标准 Protocol 即可无缝复用全部建包、质检、适配与烘焙能力（含实验性 `Wan2.1-VACE-14B` 与 `MiniMax-H3` 参考实现）。

> 完整模型适配矩阵、各预设参数与许可边界，请查阅 [`skills/avatar-pack/SKILL.md`](../skills/avatar-pack/SKILL.md)（若后续走非商用 `QuickTalk` 烘焙，建议采用 SCRFD `det_10g` 精准 5 点关键点以防点头帧嘴部偏移）。

---

### Step 4：构建母带、双门禁核验与视觉审片

将 Step 3 准备好的配置文件（下面以 `./my_avatar.yaml` 为例，若使用其他自定义 YAML 直接替换为对应路径）喂入 `build`：

```bash
avatar-pack build --spec ./my_avatar.yaml --engine musetalk
```

构建完成后，按顺序核查以下 4 项：

1. **确认真动态 `idle` 生效（未退回纸片人）**：
   查看 `./dist/<character_id>_v1/manifest.json` 与 `qa/qa_report.json`，确认 **`idle_source` 为 `"raw_dynamic"`**，且命令行 stderr 与报告中**无 `synth_idle_fallback` 告警**；
2. **确认代码层双门禁全绿**：
   `qa/qa_report.json`（24fps 母带 BT.709 / 双 I 帧 / 12 段无损直拼）与 `qa/adapter_report.json`（25fps 适配器与路由）均为 **`PASS`**；
3. **目视或视觉 Agent 审片**：
   打开 `./dist/<character_id>_v1/qa/splice_verify.mp4`（12 段拼接预览）和 `qa/seam_contact_sheet.png`（9 态总览），核对 4 大维度：身份全程清晰不闪糊、服装与裸手腕无手表/饰品漂移、眼神直视闭唇无露齿、切点自然无闪跳；
4. **单态返修 + 复核适配器**：
   若仅个别状态（例如 `happy` 露齿或 `explain_right` 手部畸形）不满意，只替换该状态的原片，然后执行单态返修（自动严格复用已冻结的 `anchors/common_anchor.png`，绝不引起其他态漂移）：

```bash
# 仅重做有问题的一个或多个状态
avatar-pack rebuild --spec ./my_avatar.yaml --only-states happy,explain_right --engine musetalk

# 全部过审后复核 25fps 适配器门禁
avatar-pack verify-adapter --pack-dir ./dist/my_avatar_v1 --avatar-id my_avatar --engine musetalk
```

---

### Step 5：挂载替换进 TalkAlive 运行

按你的硬件环境选择以下任一种方式挂载生效：

#### 方式 5A：无 GPU 笔记本 Web Mock 预览与后台直接导入（立即在浏览器看效果）

> **内置 6 套官方免版权示例形象包**：仓库现已内置 **6 套**完整示例包（全部含 `manifest.json`、`SHA256SUMS` 与 `5` 条 `showcase/*.mp4` 有声演示片）：
> 1. [`assets/demo-avatar/`](../assets/demo-avatar/manifest.json)（展厅女顾问 · `realistic` / `closed_lips` / 25fps / **9 态**）
> 2. [`assets/demo-avatar-male/`](../assets/demo-avatar-male/manifest.json)（展厅男顾问 · `realistic` / `closed_lips` / 25fps / **9 态**）
> 3. [`assets/demo-avatar-3d/`](../assets/demo-avatar-3d/manifest.json)（3D 卡通形象 · `stylized_3d` / `animated_talk` / 25fps / **9 态**，免 GPU 烘焙）
> 4. [`assets/demo-avatar-gflow-livestream/`](../assets/demo-avatar-gflow-livestream/manifest.json)（暖光桌播主播 · `realistic` / `closed_lips` / 25fps / **8 态**）
> 5. [`assets/demo-avatar-qwen-showroom/`](../assets/demo-avatar-qwen-showroom/manifest.json)（白西装讲解员 · `realistic` / `closed_lips` / 25fps / **9 态**）
> 6. [`assets/demo-avatar-qwen-livestream/`](../assets/demo-avatar-qwen-livestream/manifest.json)（美妆种草主播 · `realistic` / `closed_lips` / 25fps / **8 态**）

如果你想先在普通电脑上用 `LIPSYNC_BACKEND=mock` 预览自己的数字人：

1. **推荐**：启动 `./scripts/quickstart.sh`（Windows 运行 `.\scripts\quickstart.bat`），打开 `http://127.0.0.1:8000/admin#avatars` 点击 **「导入形象包」**，直接上传打包好的 `.zip` 形象包（若选用了 `green_screen` 绿幕预设，可在形象配置工作台开启 **WebGL2 实时抠像换背景**）；
2. **或本地目录替换**：备份 `assets/demo-avatar/`（可选），将 `./dist/my_avatar_v1/adapters/livetalking/clips_25fps/` 下的 `25fps` 视频复制到 `assets/demo-avatar/` 并同步 `manifest.json`，打开 `http://localhost:8000` 即可预览。

#### 方式 5B：NVIDIA GPU 生产烘焙与正式挂载（MuseTalk 1.5 25fps 实时口型）

```bash
# 1. 先做干跑校验（核查双 PASS 报告、引擎路由与全部 SHA-256 指纹未篡改）
avatar-pack bake \
  --pack-dir ./dist/my_avatar_v1 \
  --avatar-id my_avatar \
  --engine musetalk \
  --dry-run

# 2. 正式离线烘焙 9 态到 ./data/avatars（请先按部署指南下载 ./weights）
avatar-pack bake \
  --pack-dir ./dist/my_avatar_v1 \
  --avatar-id my_avatar \
  --engine musetalk \
  --worker-root ./backends/livetalking \
  --models-dir ./weights \
  --output-dir ./data/avatars
```

随后把生成的 `./dist/my_avatar_v1/adapters/livetalking/avatar_emotions.fragment.json` 合并进你的情绪配置文件（或单独保存为 `./config/my_avatar.emotions.json`），并在 `config/talkalive.local.yaml` 中指向它：

```yaml
emotions:
  profile_path: "config/my_avatar.emotions.json"
  profile_name: "my_avatar"
```

重启 GPU Worker 与 TalkAlive Runtime（详见 [完整部署指南](deployment.md)），即可正式启用你的自定义 25fps 实时数字人。

---

## 4. 常见问题与真实避坑表（FAQ）

| 常见翻车现象 | 真实根因 | 排查与根治办法 |
| :--- | :--- | :--- |
| **待机像“纸片人”一动不动，只看到画面轻微缩放** | 构建时未提供真实动态 `idle` 视频（或 `use_imported_idle: false`），流水线被迫降级为 **`synth_idle_fallback`**（用单张静态图做 2D 呼吸合成） | 检查 `manifest.json` 中的 `idle_source` 与 `qa/qa_report.json` 告警；补齐真实生成的动态呼吸/眨眼 `idle.mp4` 放入原片目录，确认配置 `use_imported_idle: true`，重新执行 `avatar-pack build` 直到 `idle_source == "raw_dynamic"` |
| **说话时嘴部明显发糊，像糊了一层马赛克** | 源照片用了**远景全身小脸照**（人脸框远小于 384px），MuseTalk / Wav2Lip 在裁脸喂入模型时被迫大幅上采样，真实面部像素先天不足 | 更换**9:16 半身/胸像中近景照片**（1080×1920 下人脸宽尽量 `>= 384px`），先过 `avatar-pack precheck <photo.png> --mode photo` 再生成，切勿指望后期超分救回 |
| **状态切换瞬间画面“啪”一下闪跳或颜色突变** | ① 生成视频时未做**首尾同图硬锁**，导致动作结束回不到初始站位；② 绕过了 `avatar-pack build` 的 BT.709 归一化与 10 帧 `seamlock`；③ 单态返修时换了新的 `anchor.png` | 生成阶段务必首尾同图锁死同一张 `anchor.png`；统一走 `avatar-pack build` 完成 BT.709 + `seamlock` + 双 I 帧编码；单态返修必须用 `avatar-pack rebuild --only-states <state>` 复用已冻结的 `common_anchor.png` |
| **闭唇状态里突然露齿笑，或手腕凭空长出手表/手环** | 生视频模型在 `happy` / `welcome` / `explain` 动作中自由发挥，或源图本身就带饰品/微露齿 | 源图确保**闭唇无露齿 + 裸手腕无饰品**；保留 `prompts_9states.json` 中的闭唇与配饰黑名单约束；审片看到露齿或手表后，仅重抽该单态并跑 `avatar-pack rebuild --only-states <state>` |
| **`avatar-pack bake` 报错退出码 `2` 拒绝烘焙** | 烘焙硬闸门拦截：`qa_report.json` / `adapter_report.json` 未双 `PASS`、目标 `--engine` 与导出适配器不一致、或手工改过视频文件导致 SHA-256 校验失败 | 不要手动覆盖 `clips/` 或 `clips_25fps/` 中的成品；修改原片后重新运行 `avatar-pack build` 或 `avatar-pack rebuild --only-states ...`，确认 `verify-adapter` 通过后再执行 `bake` |

---

## 相关文档

- **Skill 完整工程规范与全系模型矩阵**：[`skills/avatar-pack/SKILL.md`](../skills/avatar-pack/SKILL.md) · [`skills/avatar-pack/README.md`](../skills/avatar-pack/README.md)
- **TalkAlive 完整使用教程（6 大槽位与 `[emo:*]` 调优）**：[`docs/usage.md`](usage.md)
- **完整部署指南（CPU / NVIDIA GPU / 权重下载 / 公网 WebRTC）**：[`docs/deployment.md`](deployment.md)
