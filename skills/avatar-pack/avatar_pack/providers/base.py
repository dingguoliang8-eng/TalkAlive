from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class VideoGenProvider(Protocol):
    """Standard pluggable interface for image/video generation or local asset import."""

    name: str

    def generate_image(
        self,
        prompt: str,
        refs: list[Path],
        out_file: Path,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Produce a keyframe or anchor image at `out_file`."""
        ...

    def generate_video(
        self,
        prompt: str,
        start_img: Path,
        end_img: Path | None,
        out_file: Path,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Produce a looping state video clip at `out_file`."""
        ...

    def doctor(self) -> dict[str, Any]:
        """Return readiness diagnostics for this provider."""
        ...
