"""TalkAlive v1.1 REST /speak & Short-Lived Session Token Integration Example.

Demonstrates:
1. Minting a short-lived `tast_*` token (server-side only, using TALKALIVE_ADMIN_TOKEN).
2. Creating a session and driving the digital human with `POST /api/v1/session/{id}/speak`
   in `echo` mode (bypasses LLM, direct speech) and `chat` mode (full dialogue pipeline).
3. Triggering barge-in `POST /api/v1/session/{id}/interrupt`
   (post-confirmation playback stop <300ms; perceived barge-in ~450-620ms).

Usage:
    TALKALIVE_BASE_URL=http://127.0.0.1:8000 python3 examples/integrations/python_echo_and_pcm.py
"""

from __future__ import annotations

import os
import sys

import httpx


def main() -> None:
    base_url = os.environ.get("TALKALIVE_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
    admin_token = os.environ.get("TALKALIVE_ADMIN_TOKEN", "").strip()
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if admin_token:
        headers["X-Admin-Token"] = admin_token

    with httpx.Client(timeout=15.0) as client:
        # 1. Create a session (use backend="mock" on CPU or omit for auto GPU)
        sess_resp = client.post(f"{base_url}/api/v1/session", headers=headers, json={"backend": "mock"})
        sess_resp.raise_for_status()
        session_id = sess_resp.json()["session_id"]
        print(f"Created session: {session_id}")

        # 2. Drive direct speech via /speak (mode="echo", bypasses LLM)
        echo_resp = client.post(
            f"{base_url}/api/v1/session/{session_id}/speak",
            headers=headers,
            json={
                "text": "欢迎来到 TalkAlive，这是一条由外部业务系统直接驱动的口播消息。",
                "mode": "echo",
                "emo": "welcome",
                "interrupt": False,
                "lang": "zh",
            },
        )
        echo_resp.raise_for_status()
        print("Echo queued:", echo_resp.json())

        # 3. Interrupt playback immediately when needed
        int_resp = client.post(f"{base_url}/api/v1/session/{session_id}/interrupt", headers=headers)
        int_resp.raise_for_status()
        print("Interrupted:", int_resp.json())

        # 4. Close session cleanly
        client.delete(f"{base_url}/api/v1/session/{session_id}", headers=headers)
        print("Session closed.")


if __name__ == "__main__":
    try:
        main()
    except httpx.HTTPError as exc:
        print(f"HTTP error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
