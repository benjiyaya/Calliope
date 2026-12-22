"""NVIDIA Video Effects SDK bridge: one frame in -> one upscaled frame out.

Optional dependency (never vendored): ``nvidia-vfx`` (proprietary SDK bindings)
plus ``cupy-cuda13x`` (the DLPack CUDA array the SDK consumes). Both are
imported lazily so the backend still starts — and the capability endpoint
explains what is missing — without them.
"""
from __future__ import annotations

import threading
from typing import Any

from calliope.upscale.sizing import MAX_EDGE, QUALITY_MODES

_caps_lock = threading.Lock()
_caps_cache: dict[str, Any] | None = None


def probe_capabilities(*, refresh: bool = False) -> dict[str, Any]:
    """Is the native RTX VSR path usable on this machine? Cached."""
    global _caps_cache
    with _caps_lock:
        if _caps_cache is not None and not refresh:
            return dict(_caps_cache)
        result: dict[str, Any]
        try:
            import cupy as cp  # noqa: F401
        except Exception as exc:  # noqa: BLE001 - optional dependency
            result = {
                "available": False,
                "reason": "cupy is not installed — run: pip install cupy-cuda13x",
                "error": str(exc),
            }
        else:
            try:
                import nvvfx  # noqa: F401
            except Exception as exc:  # noqa: BLE001 - optional dependency
                result = {
                    "available": False,
                    "reason": "nvidia-vfx is not installed — run: pip install nvidia-vfx",
                    "error": str(exc),
                }
            else:
                try:
                    count = int(cp.cuda.runtime.getDeviceCount())
                    if count < 1:
                        raise RuntimeError("no CUDA device found")
                    props = cp.cuda.runtime.getDeviceProperties(0)
                    raw_name = props.get("name") if isinstance(props, dict) else None
                    if isinstance(raw_name, bytes):
                        name = raw_name.decode("utf-8", "replace")
                    else:
                        name = str(raw_name or "NVIDIA GPU")
                    sdk = str(nvvfx.get_sdk_version())
                except Exception as exc:  # noqa: BLE001
                    result = {
                        "available": False,
                        "reason": f"NVIDIA CUDA device unavailable: {exc}",
                        "error": str(exc),
                    }
                else:
                    result = {
                        "available": True,
                        "reason": "",
                        "device": name,
                        "sdk": sdk,
                        "max_edge": MAX_EDGE,
                        "quality": ["low", "medium", "high", "ultra"],
                    }
        _caps_cache = result
        return dict(result)


def reset_capabilities_cache() -> None:
    global _caps_cache
    with _caps_lock:
        _caps_cache = None


class SuperResEngine:
    """Blocking frame processor: RGB24 bytes → upscaled RGB24 bytes.

    The SDK returns a capsule over memory it reuses on the next call, so every
    output is copied off the GPU immediately (``cp.from_dlpack(...).copy()``).
    """

    def __init__(
        self,
        in_width: int,
        in_height: int,
        out_width: int,
        out_height: int,
        *,
        quality: str = "HIGHBITRATE_HIGH",
        strength: float = 1.0,
        device: int = 0,
    ) -> None:
        self.in_width = in_width
        self.in_height = in_height
        self.out_width = out_width
        self.out_height = out_height
        self.quality = quality
        self.strength = float(max(0.0, min(1.0, strength)))
        self.device = device
        self._cp = None
        self._sr = None

    def open(self) -> "SuperResEngine":
        import cupy as cp
        from nvvfx import QualityLevel, VideoSuperRes

        if self.quality not in QUALITY_MODES.values():
            raise ValueError(f"Unknown VSR quality mode {self.quality!r}")
        self._cp = cp
        with cp.cuda.Device(self.device):
            self._sr = VideoSuperRes(
                quality=QualityLevel[self.quality],
                strength=self.strength,
                device=self.device,
            )
            self._sr.output_width = self.out_width
            self._sr.output_height = self.out_height
            self._sr.load()
        return self

    def process(self, frame_rgb24: bytes) -> bytes:
        """Upscale ONE frame (host RGB24 bytes → host RGB24 bytes)."""
        if self._sr is None or self._cp is None:
            raise RuntimeError("SuperResEngine.open() was not called")
        cp = self._cp
        expected = self.in_width * self.in_height * 3
        if len(frame_rgb24) != expected:
            raise ValueError(f"frame size mismatch: {len(frame_rgb24)} != {expected}")
        with cp.cuda.Device(self.device):
            host = cp.frombuffer(frame_rgb24, dtype=cp.uint8).reshape(
                self.in_height, self.in_width, 3
            )
            # The SDK requires a contiguous (3, H, W) float32 CUDA tensor.
            gpu = cp.ascontiguousarray(host.transpose(2, 0, 1), dtype=cp.float32)
            gpu *= 1.0 / 255.0
            out = cp.from_dlpack(self._sr.run(gpu).image).copy()
            rgb = cp.clip(out, 0.0, 1.0) * 255.0 + 0.5
            rgb = cp.ascontiguousarray(rgb.astype(cp.uint8).transpose(1, 2, 0))
            return cp.asnumpy(rgb).tobytes()

    def close(self) -> None:
        try:
            if self._sr is not None:
                self._sr.close()
        finally:
            self._sr = None

    def __enter__(self) -> "SuperResEngine":
        return self.open()

    def __exit__(self, *_exc: Any) -> None:
        self.close()
