from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import cv2

from ..errors import InputError
from ..spec import ACTION_STATES, STATE_ORDER, SYNTH_IDLE_FALLBACK_WARNING


class LocalImportProvider:
    """Default zero-dependency provider that imports user-supplied local videos/images.

    Supports either:
      - 9 local videos (`<prefix>_<state>.mp4` or `<state>.mp4`), or
      - 8 action videos + 1 anchor image (local `synth_idle` generates `idle`).
    """

    name = "local_import"

    def __init__(
        self,
        *,
        character_id: str = "demo",
        import_dir: Path | None = None,
        anchor_image: Path | None = None,
        video_map: dict[str, Path] | None = None,
        image_map: dict[str, Path] | None = None,
        states: list[str] | None = None,
    ) -> None:
        self.character_id = character_id
        self.import_dir = Path(import_dir).expanduser().resolve() if import_dir else None
        self.anchor_image = Path(anchor_image).expanduser().resolve() if anchor_image else None
        self.video_map = {k: Path(v).expanduser().resolve() for k, v in (video_map or {}).items()}
        self.image_map = {k: Path(v).expanduser().resolve() for k, v in (image_map or {}).items()}
        self.states = list(states) if states else list(STATE_ORDER)
        self.action_states = [s for s in self.states if s != "idle"]

    def find_local_video(self, state: str) -> Path | None:
        if state in self.video_map:
            candidate = self.video_map[state]
            if candidate.is_file():
                return candidate
        if self.import_dir and self.import_dir.is_dir():
            for name in (
                f"{self.character_id}_{state}.mp4",
                f"{state}.mp4",
                f"{self.character_id}_{state}.mov",
                f"{state}.mov",
            ):
                candidate = self.import_dir / name
                if candidate.is_file():
                    return candidate
        return None

    def find_local_image(self, key: str) -> Path | None:
        if key == "anchor" and self.anchor_image and self.anchor_image.is_file():
            return self.anchor_image
        if key in self.image_map and self.image_map[key].is_file():
            return self.image_map[key]
        if self.import_dir and self.import_dir.is_dir():
            names = (
                ["anchor.png", "anchor.jpg", "common_anchor.png", f"{self.character_id}_anchor.png"]
                if key == "anchor"
                else [
                    f"{self.character_id}_{key}.png",
                    f"{self.character_id}_{key}.jpg",
                    f"{key}.png",
                    f"{key}.jpg",
                ]
            )
            for name in names:
                candidate = self.import_dir / name
                if candidate.is_file():
                    return candidate
        return None

    def _extract_frame(self, video_path: Path, out_file: Path, *, middle: bool = False) -> bool:
        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            return False
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if middle and total > 1:
            cap.set(cv2.CAP_PROP_POS_FRAMES, total // 2)
        ok, frame = cap.read()
        cap.release()
        if not ok or frame is None:
            return False
        out_file.parent.mkdir(parents=True, exist_ok=True)
        return bool(cv2.imwrite(str(out_file), frame))

    def generate_image(
        self,
        prompt: str,
        refs: list[Path],
        out_file: Path,
        **kwargs: Any,
    ) -> dict[str, Any]:
        del prompt  # local_import does not call remote image generation
        state = str(kwargs.get("state") or "anchor")
        out_file = Path(out_file)
        out_file.parent.mkdir(parents=True, exist_ok=True)

        src = self.find_local_image(state)
        if src is not None:
            if src.resolve() != out_file.resolve():
                shutil.copy2(src, out_file)
            return {"ok": True, "provider": self.name, "source": str(src), "path": str(out_file)}

        # Fallback: extract frame from matching local video (or first available video for anchor)
        vid = self.find_local_video(state)
        if vid is None and state == "anchor":
            for candidate_state in self.states:
                vid = self.find_local_video(candidate_state)
                if vid is not None:
                    break
        if vid is not None and self._extract_frame(vid, out_file, middle=(state != "anchor")):
            return {
                "ok": True,
                "provider": self.name,
                "source": str(vid),
                "extracted_from_video": True,
                "path": str(out_file),
            }

        # Fallback to first provided ref image (e.g. source_photo)
        for ref in refs:
            if Path(ref).is_file():
                shutil.copy2(ref, out_file)
                return {
                    "ok": True,
                    "provider": self.name,
                    "source": str(ref),
                    "copied_from_ref": True,
                    "path": str(out_file),
                }

        raise InputError(
            f"local_import could not locate an image or video for state={state!r}. "
            f"Place {self.character_id}_{state}.mp4 (or {state}.mp4) in provider.import_dir "
            "or specify provider.anchor_image / provider.image_map."
        )

    def generate_video(
        self,
        prompt: str,
        start_img: Path,
        end_img: Path | None,
        out_file: Path,
        **kwargs: Any,
    ) -> dict[str, Any]:
        del prompt, start_img, end_img
        state = str(kwargs.get("state") or "")
        if not state:
            raise InputError("local_import generate_video requires state='<state_id>'")
        src = self.find_local_video(state)
        if src is None:
            raise InputError(
                f"local_import missing video for state={state!r} "
                f"(checked video_map and import_dir={self.import_dir})"
            )
        out_file = Path(out_file)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        if src.resolve() != out_file.resolve():
            shutil.copy2(src, out_file)
        return {
            "ok": True,
            "provider": self.name,
            "source": str(src),
            "path": str(out_file),
        }

    def doctor(self) -> dict[str, Any]:
        found_videos = [s for s in self.states if self.find_local_video(s) is not None]
        missing_actions = [s for s in self.action_states if s not in found_videos]
        has_dynamic_idle = "idle" in found_videos
        warnings = [] if has_dynamic_idle else [SYNTH_IDLE_FALLBACK_WARNING]
        return {
            "ok": True,
            "provider": self.name,
            "import_dir": str(self.import_dir) if self.import_dir else None,
            "import_dir_exists": bool(self.import_dir and self.import_dir.is_dir()),
            "anchor_image": str(self.anchor_image) if self.anchor_image else None,
            "found_videos": found_videos,
            "has_dynamic_idle": has_dynamic_idle,
            "missing_action_videos": missing_actions,
            "warnings": warnings,
        }
