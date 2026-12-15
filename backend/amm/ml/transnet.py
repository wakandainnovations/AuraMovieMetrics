"""TransNetV2 shot-boundary model (the `transnetv2-pytorch` port, bundled weights), made fast.

The port runs its (2+1)D convolutions as `nn.Conv3d`. On ARM CPUs PyTorch has no fast 3-D kernel
and falls back to `slow_conv3d_forward` (~125 fps on an M3 Pro). Every TransNetV2 conv is separable,
either (1,3,3) spatial or (3,1,1) dilated temporal, so `fast_convs()` swaps each for an exactly
equivalent 2-D convolution and folds BatchNorm3d into a per-channel affine. Outputs equal the
original within float rounding (max |Δ| 6e-7 on Sintel).

Measured on an M3 Pro (Sintel proxy): original CPU 120 fps, rewritten CPU 165 fps, rewritten MPS
665 fps (max |Δ| vs CPU 1.3e-7). The original model on MPS crashes the process in
`batch_norm_mps` on 5-D tensors; the rewrite has no 3-D convs or 3-D batch norm. MPS is used only
when `amm.ml.device.mps_usable()` passes (see there).

Inference streams: `ShotBoundaryModel.predict_stream(frames)` takes an iterator of uint8 frame
chunks shaped [n, 27, 48, 3] and yields per-frame (single, many_hot) probabilities, with the same
window (100), step (50) and edge padding (25 copies) as the reference implementation.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from typing import Any

import numpy as np

os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")

WINDOW = 100
STEP = 50
PAD = 25
INPUT_HW = (27, 48)


def _modules() -> tuple[Any, Any, Any]:
    import torch
    import torch.nn.functional as F
    from torch import nn

    return torch, F, nn


def fast_convs(model: Any) -> Any:
    """Replace Conv3d (separable kernels) with conv2d equivalents; fold BatchNorm3d. In place."""
    torch, F, nn = _modules()

    class Spatial(nn.Module):  # type: ignore[misc,name-defined]
        """(1,k,k) Conv3d over [B,C,T,H,W] == Conv2d over [B*T,C,H,W]."""

        def __init__(self, conv: Any) -> None:
            super().__init__()
            self.weight = nn.Parameter(conv.weight.detach()[:, :, 0].contiguous(), False)
            self.bias = None if conv.bias is None else nn.Parameter(conv.bias.detach(), False)
            self.padding = (int(conv.padding[1]), int(conv.padding[2]))

        def forward(self, x: Any) -> Any:
            b, c, t, h, w = x.shape
            y = x.permute(0, 2, 1, 3, 4).reshape(b * t, c, h, w)
            y = F.conv2d(y, self.weight, self.bias, padding=self.padding)
            o = y.shape[1]
            return y.reshape(b, t, o, h, w).permute(0, 2, 1, 3, 4)

    class Temporal(nn.Module):  # type: ignore[misc,name-defined]
        """(k,1,1) dilated Conv3d == Conv2d with a (k,1) kernel over [B,C,T,H*W]."""

        def __init__(self, conv: Any) -> None:
            super().__init__()
            self.weight = nn.Parameter(conv.weight.detach()[..., 0].contiguous(), False)
            self.bias = None if conv.bias is None else nn.Parameter(conv.bias.detach(), False)
            self.padding = (int(conv.padding[0]), 0)
            self.dilation = (int(conv.dilation[0]), 1)

        def forward(self, x: Any) -> Any:
            b, c, t, h, w = x.shape
            y = F.conv2d(
                x.reshape(b, c, t, h * w),
                self.weight,
                self.bias,
                padding=self.padding,
                dilation=self.dilation,
            )
            return y.reshape(b, y.shape[1], t, h, w)

    class Affine(nn.Module):  # type: ignore[misc,name-defined]
        """Eval-mode BatchNorm3d as x * scale + shift (per channel)."""

        def __init__(self, bn: Any) -> None:
            super().__init__()
            scale = bn.weight.detach() / torch.sqrt(bn.running_var.detach() + bn.eps)
            shift = bn.bias.detach() - bn.running_mean.detach() * scale
            self.scale = nn.Parameter(scale.view(1, -1, 1, 1, 1), False)
            self.shift = nn.Parameter(shift.view(1, -1, 1, 1, 1), False)

        def forward(self, x: Any) -> Any:
            return x * self.scale + self.shift

    def swap(parent: Any) -> None:
        for name, child in list(parent.named_children()):
            if isinstance(child, nn.Conv3d):
                k = tuple(child.kernel_size)
                if k[0] == 1 and child.dilation[0] == 1 and child.stride == (1, 1, 1):
                    setattr(parent, name, Spatial(child))
                elif k[1:] == (1, 1) and child.stride == (1, 1, 1):
                    setattr(parent, name, Temporal(child))
            elif isinstance(child, nn.BatchNorm3d):
                setattr(parent, name, Affine(child))
            else:
                swap(child)

    swap(model)
    return model


class ShotBoundaryModel:
    """Loaded once per stage run; `close()` frees it (one heavy model at a time)."""

    def __init__(self, device: str = "cpu", threads: int = 0, fast: bool = True) -> None:
        import contextlib
        import io

        torch, _, _ = _modules()
        from transnetv2_pytorch import TransNetV2

        # the port prints banners on construction and turns on deterministic algorithms globally
        with contextlib.redirect_stdout(io.StringIO()):
            model = TransNetV2(device="cpu")
        torch.use_deterministic_algorithms(False)
        if threads > 0:
            torch.set_num_threads(threads)
        if device != "cpu" and not fast:
            raise ValueError("the original TransNetV2 graph crashes on MPS; use fast=True")
        self.model = (fast_convs(model) if fast else model).to(device)
        self.model.eval()
        self.device = device
        self.torch = torch

    def close(self) -> None:
        from amm.ml.device import free_device_memory

        self.model = None
        free_device_memory()

    def _infer(self, windows: list[Any]) -> tuple[np.ndarray, np.ndarray]:
        torch = self.torch
        with torch.inference_mode():
            single, many = self.model.predict_raw(torch.stack(windows).to(self.device))
        lo, hi = PAD, PAD + STEP
        return (
            single[:, lo:hi, 0].reshape(-1).float().cpu().numpy(),
            many[:, lo:hi, 0].reshape(-1).float().cpu().numpy(),
        )

    def predict_stream(
        self,
        chunks: Iterator[np.ndarray],
        batch: int = 1,
        on_frames: Callable[[int], None] | None = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Per-frame (single-frame, many-hot) transition probabilities for the whole stream.

        Matches `TransNetV2.predict_frames`: the stream is padded with 25 copies of its first frame
        and 25-74 copies of its last, then scored in 100-frame windows every 50 frames, keeping
        each window's middle 50 outputs."""
        torch = self.torch
        buf: Any = None  # uint8 tensor [n, 27, 48, 3], the unscored tail plus 50 frames of context
        total = 0
        singles: list[np.ndarray] = []
        manys: list[np.ndarray] = []
        pending: list[Any] = []

        def flush() -> None:
            if pending:
                s, m = self._infer(pending)
                singles.append(s)
                manys.append(m)
                pending.clear()

        for chunk in chunks:
            if chunk.size == 0:
                continue
            t = torch.from_numpy(np.array(chunk, dtype=np.uint8, copy=True))
            if buf is None:
                buf = torch.cat([t[:1].expand(PAD, *t.shape[1:]), t], 0)
            else:
                buf = torch.cat([buf, t], 0)
            total += len(chunk)
            while len(buf) >= WINDOW:
                pending.append(buf[:WINDOW].clone())
                buf = buf[STEP:]
                if len(pending) >= batch:
                    flush()
            if on_frames is not None:
                on_frames(total)
        if buf is None or total == 0:
            return np.zeros(0, np.float32), np.zeros(0, np.float32)
        # tail: pad with the last frame so the remaining real frames get full windows
        last = buf[-1:]
        need = PAD + STEP - (total % STEP or STEP)
        buf = torch.cat([buf, last.expand(need, *last.shape[1:])], 0)
        while len(buf) >= WINDOW:
            pending.append(buf[:WINDOW].clone())
            buf = buf[STEP:]
        flush()
        single = np.concatenate(singles)[:total]
        many = np.concatenate(manys)[:total]
        return single, many
