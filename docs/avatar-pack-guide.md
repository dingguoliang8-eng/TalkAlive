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
1. 先执行 avatar-pack doctor，并严格执行 Step 0.0「Agent 看图初筛硬门槛」（可辅以 avatar-pack precheck ./my_photo.png --mode source），亲自看图给出 PASS_DIRECT / PASS_FOR_STEP0 / REJECT 三档裁决；若命中硬伤立即拦停并告诉我换图建议；
   - 若通过初筛，与我确认 Step 0 三项自选（定妆来源 upload/generate、景别比例 full_body 全身黄金比例 / half_body 半身、背景选择自定义 background_image / 默认柔光渐变棚拍），通过 avatar-pack anchor-prompt 生成标准定妆锚点图，过 precheck 后发给我审脸确认，我确认后再进入 9 态生视频；
2. 走【官方已实测验收路线：我已用 Google Omni 1.2 Flash 导出的本地 ./input_videos 目录 / 或走开放基座扩展路线，经 local_import 或 http_template 接入我指定的开源/闭源生视频模型】生成或导入全部 9 态，必须包含真实动态呼吸待机 idle，严禁退回 synth_idle_fallback；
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
2. **② 景别比例（`framing: full_body | half_body`）**：
   - **全身照（`full_body` · 女主播同款黄金比例）**：9:16 `1080×1920` 站姿占满画幅高度 **`91%–93%`**，头顶留白 **`~5%`**（杜绝头顶空墙显得人小），完整露出双鞋自然踩地、脚底留白 **`~4%–5%`** 并带自然地面接触阴影与轻微地平线过渡，原生人脸高度 **`~185–200 px`**（缩至 `540×960` 仍保持 `>= 95 px`）；
   - **半身照（`half_body` · 胸腰以上半身比例）**：9:16 `1080×1920` 居中腰部/中胸以上半身构图，头顶留白 **`~10%–12%`**，双肩与上臂/手势活动区完整在画内，原生人脸宽度 **`>= 384 px`**（理想 `>= 512 px`）。
3. **③ 背景选择（`background_image` / 默认棚拍）**：
   - **自定义背景图（`background_image`，兼容旧字段 `stage_background`）**：按 `[source_photo, background_image]` 顺序传图，选用 `custom_background_prompt`，严守人物身份骨相与服饰一致、完成专业出镜精修并自然融合进背景（锁定机位透视与环境柔光，禁止生硬抠图贴纸感）；
   - **Skill 默认女主播同级棚拍背景（不传背景图）**：选用 `default_studio_prompt`，采用高级**柔光浅蓝灰/中性灰渐变摄影棚背景 + 柔和散景光晕层次**（绝对静止、零杂物零文字零漂移，告别呆板白墙证件照感）。

```bash
# 1. 按选定景别（full_body / half_body）与背景获取 Step 0 固化提示词与 framing_spec
avatar-pack anchor-prompt --source-photo ./raw_photo.jpg --framing full_body
avatar-pack anchor-prompt --source-photo ./raw_photo.jpg --framing half_body --background-image ./my_bg.png --json

# 2. 对生成的（或上传的）定妆锚点图做 precheck，并由你本人目视审脸确认后再进入 9 态生视频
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

### Step 3：生成 9 态底片（必须含真动态 `idle`）

9 个标准状态分别为：
- **核心待机**：`idle`（**务必生成真实动态呼吸/眨眼视频**，不要空缺）
- **8 个动作态**：`welcome`、`thinking`、`explain_base`、`explain_left`、`explain_right`、`explain`、`happy`、`nod`

所有状态提示词规范（含闭唇、裸手腕、直视镜头、首尾回正约束）均内置在 `skills/avatar-pack/avatar_pack/resources/prompts_9states.json`。请按以下两条路线二选一：

#### 路线 1（唯一官方已实测验收推荐）：`Google Omni 1.2 Flash`

仓库自带的官方女生 9 态 Demo（`assets/demo-avatar/`）即由 **Google Omni 1.2 Flash** 端到端实测验收产出，也是当前**唯一完成视觉终审验收的推荐路线**：

1. 在 **Google Flow**（Frames 首尾帧模式，或 Vertex AI）中，将同一张合规 `anchor.png` 同时设为**首帧（Start Frame）和尾帧（End Frame）**，选择 **`4s` / `9:16`**，关闭音频生成；
2. 依次按 9 态动作描述生成全部 9 条静音视频（含真动态 `idle`），下载并命名为 `demo_idle.mp4`、`demo_welcome.mp4`、`demo_thinking.mp4`、`demo_explain_base.mp4`、`demo_explain_left.mp4`、`demo_explain_right.mp4`、`demo_explain.mp4`、`demo_happy.mp4`、`demo_nod.mp4`（或去掉前缀直接 `<state>.mp4`），连同 `anchor.png` 放入 `./input_videos/`；
3. 复制并修改本地导入配置 [`skills/avatar-pack/examples/project.local_import.yaml`](../skills/avatar-pack/examples/project.local_import.yaml)（默认已设 `1080×1920 / 96f @ 24fps` 与 `use_imported_idle: true`）：

```bash
cp skills/avatar-pack/examples/project.local_import.yaml ./my_avatar.yaml
# 按需修改 my_avatar.yaml 中的 character_id、source_photo、provider.import_dir
```

#### 路线 2（开放基座扩展）：自由接入任意开源 / 闭源生视频模型横评

`skills/avatar-pack` 是**模型无关的 9 态数字人基座包**，不绑定单一模型。除官方已验收的 `Google Omni 1.2 Flash` 外，你也可以通过以下 3 种标准接口自由接入任意开源或闭源生视频模型自行测试横评（统一复用 9 态提示词、首尾锁边、双门禁与视觉审片闭环）：
- **零代码本地导入（`local_import`）**：在任意平台、本地 GPU 工作流或 ComfyUI 生成 9 条首尾同图闭唇静音竖屏视频，放进目录直接套用 [`examples/project.local_import.yaml`](../skills/avatar-pack/examples/project.local_import.yaml)；
- **通用 HTTP 模板网关（`http_template`）**：改写 [`examples/project.http_template.yaml`](../skills/avatar-pack/examples/project.http_template.yaml) 中的 `endpoint_url`、`api_key_env` 与请求字段，对接任意外部 API 网关；
- **自定义 Python Provider（`VideoGenProvider`）**：实现标准 Protocol 即可无缝复用全部建包、质检、适配与烘焙能力。

> 完整实验性 / 社区可扩展模型矩阵（待最终画质验收，含开源本地 GPU 与闭源云端 API 生态）与许可边界，请查阅 [`skills/avatar-pack/SKILL.md`](../skills/avatar-pack/SKILL.md)。

> 🔜 **下版本预告**：即将上线经实机画质终审验收的 **「开源 + 闭源」多模型稳定版 `avatar-pack` Skill 预设**（覆盖本地开源模型与主流商业云端 API，1 张照片稳定开箱即用；各具体型号将在完成实机画质终审后正式纳入稳定预设）。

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

#### 方式 5A：无 GPU 笔记本 Web Mock 预览替换（立即在浏览器看效果）

> **内置双官方样例包**：仓库现已内置**两套官方免版权 9 态样例底片包**——默认女主播 [`assets/demo-avatar/`](../assets/demo-avatar/manifest.json) 与通过本 `avatar-pack` Skill 端到端实测复现产出的男主播 [`assets/demo-avatar-male/`](../assets/demo-avatar-male/manifest.json)（2.01 MB，含真动态 `idle`），可直接对比效果或直接替换体验。

如果你想先在普通电脑上用 `LIPSYNC_BACKEND=mock` 预览自己的 9 态数字人：

1. 备份仓库默认的 `assets/demo-avatar/`（可选）；
2. 将 `./dist/my_avatar_v1/adapters/livetalking/clips_25fps/` 下的 9 条 `25fps` 视频复制到 `assets/demo-avatar/`（如果 `character_id` 不是 `demo`，可同步更新 `assets/demo-avatar/manifest.json` 中 `states.<state>.video` 文件名，或直接将文件命名为 `demo_<state>.mp4`）；
3. 启动 `./scripts/quickstart.sh`（Windows 运行 `.\scripts\quickstart.bat`），打开 `http://localhost:8000` 点击 **「本地演练」** 即可看到你的专属 9 态形象无缝切态。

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
