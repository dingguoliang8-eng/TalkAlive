# custom_scene_template（scene-pack/v1 自定义场景）

纯数据场景包：`scene.json` + 图片，**不执行任何脚本**。

1. 把 `standard_template.jpg` 换成你自己的 9:16 站姿模板图（须有合法授权），并改写 `scene.json` 里的 `compliance`（`template_source` / `template_license`）。
2. 按需改写 `name_*`、`poses.*.prompt_2ref/3ref`、`states`（必须含 `idle`）、`emotion_routing`（只能引用已定义的状态）。
3. 校验：`avatar-pack scene validate <本目录>`（加 `--json` 输出机器可读结果）。
4. 使用：`avatar-pack anchor-prompt --scene-preset <本目录> ...`；
   或放到 `~/.talkalive/scenes/custom_scene_template/`（可用 `TALKALIVE_SCENES_DIR` 改位置）后直接 `--scene-preset custom_scene_template`。

规则：只允许 `.json` / 图片 / `.md` / `.txt`；图片路径必须在本目录内（禁止 `..` 与绝对路径）；禁止符号链接。
