# Dify / n8n HTTP Request Node — TalkAlive `/speak` 集成指南

使用 Dify Workflow 或 n8n 的 **HTTP Request** 节点，即可让任意上游业务系统（CRM、客服工单、订单通知、AI Agent 工作流）直接驱动 TalkAlive 数字人播报。

## 1. 节点配置

- **Method**: `POST`
- **URL**: `https://<your-talkalive-host>/api/v1/session/{{session_id}}/speak`
- **Headers**:
  - `Content-Type`: `application/json`
  - `Authorization`: `Bearer {{TALKALIVE_ADMIN_TOKEN}}`（本机回环 `127.0.0.1` 零配置模式可省略；公网模式须传 Admin Token、归属设备 Token 或显式开启 `allow_speak_inject=true` 的短效会话令牌 `tast_*`）
- **Body (JSON)**:

```json
{
  "text": "{{#llm.text#}}",
  "mode": "echo",
  "emo": "explain",
  "interrupt": false,
  "priority": "normal",
  "lang": "zh"
}
```

## 2. 模式与字段说明

| 字段 | 说明 |
| :--- | :--- |
| `mode: "echo"` | 跳过 TalkAlive 内部 LLM / 知识库 / 工具，直接净化文本并驱动数字人播报（Mock 模式由前端单次合成，不触发后端重复计费；GPU 模式经 WebRTC 实时推流）。 |
| `mode: "chat"` | 将 `text` 作为用户提问送入 TalkAlive 角色完整对话链路。 |
| `emo` | 可选情绪标签（须在当前角色 `EmotionProfile` 内，如 `welcome` / `explain` / `nod` / `happy` / `thinking`）。 |
| `interrupt: true` | 清空队列并立即打断当前播报（确认触发后打断停播 `<300ms`，端到端对话响应视 TTS/LLM 栈为默认 `2.5–4.5s` 或 4090 全本地流式 `0.8–1.5s`）。 |

## 3. 响应与限流

- 成功返回 `202 Accepted`：`{ "ok": true, "session_id": "...", "turn_id": "...", "queued": false, "queue_position": 0, "emo": "explain" }`。
- 单会话队列上限默认 `8`（`TALKALIVE_SPEAK_MAX_QUEUE`），超限返回 `429 SPEAK_QUEUE_FULL` 并附 `Retry-After: 2`。
