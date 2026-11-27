###############################################################################
#  Copyright (C) 2026 TalkAlive Contributors
#  Licensed under the Apache License, Version 2.0.
###############################################################################
"""Pure-PyTorch affine warp matching kornia warp_affine(align_corners=True, padding_mode='fill')."""

from __future__ import annotations

import torch
import torch.nn.functional as F


def _norm_mat(h: int, w: int, device: torch.device, dtype: torch.dtype) -> torch.Tensor:
    m = torch.eye(3, device=device, dtype=dtype).unsqueeze(0)
    m[:, 0, 0] = 2.0 / max(w - 1, 1)
    m[:, 1, 1] = 2.0 / max(h - 1, 1)
    m[:, 0, 2] = -1.0
    m[:, 1, 2] = -1.0
    return m


def pure_torch_warp_affine(
    src: torch.Tensor,
    M: torch.Tensor,
    dsize: tuple[int, int],
    fill_value: torch.Tensor,
) -> torch.Tensor:
    """Pure-PyTorch equivalent of kornia warp_affine(align_corners=True, padding_mode='fill')."""
    B, C, Hs, Ws = src.shape
    Hd, Wd = dsize
    bottom = (
        torch.tensor([0.0, 0.0, 1.0], device=M.device, dtype=torch.float32)
        .view(1, 1, 3)
        .expand(B, 1, 3)
    )
    M33 = torch.cat([M.float(), bottom], dim=1)
    dst_norm = (
        _norm_mat(Hd, Wd, M.device, torch.float32)
        @ M33
        @ torch.linalg.inv(_norm_mat(Hs, Ws, M.device, torch.float32))
    )
    src_norm = torch.linalg.inv(dst_norm)

    xs = torch.linspace(-1.0, 1.0, Wd, device=src.device, dtype=torch.float32)
    ys = torch.linspace(-1.0, 1.0, Hd, device=src.device, dtype=torch.float32)
    by, bx = torch.meshgrid(ys, xs, indexing="ij")
    m = src_norm
    grid = torch.stack(
        [
            m[:, 0, 0, None, None] * bx + m[:, 0, 1, None, None] * by + m[:, 0, 2, None, None],
            m[:, 1, 0, None, None] * bx + m[:, 1, 1, None, None] * by + m[:, 1, 2, None, None],
        ],
        dim=-1,
    ).to(dtype=src.dtype)

    out = F.grid_sample(src, grid, mode="bilinear", padding_mode="zeros", align_corners=True)
    ones = torch.ones_like(src)
    inv_ones = 1.0 - F.grid_sample(
        ones, grid, mode="bilinear", padding_mode="zeros", align_corners=True
    )
    fv = fill_value.view(1, C, 1, 1).to(device=src.device, dtype=src.dtype)
    return out + inv_ones * fv
