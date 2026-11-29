"""Shared pieces of the built-in TX waveforms: limits, sample grid, hashing and spec types."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import numpy as np
import numpy.typing as npt

QPSK_SPS = 8
QPSK_RRC_BETA = 0.35
QPSK_RRC_SPAN = 8  # symbols

# Sent samples are snapped to multiples of 2**-24 of full scale, truncating toward zero. Float64
# results differ between machines (BLAS dot kernels, SIMD sin/cos) at noise level, and float32 keeps
# that noise where terms cancel (values near 1e-19), so unsnapped bytes and their SHA-256 differ
# between machines. The grid is about 1/1000 of one 14-bit DAC step.
SAMPLE_GRID = 2.0**-24

BURST_INDEX_MAX = 10_000
N_PAYLOAD_MIN, N_PAYLOAD_MAX = 16, 512
REPETITIONS_MAX = 100


Complex = npt.NDArray[np.complex128]


@lru_cache(maxsize=1)
def _rrc_taps() -> npt.NDArray[np.float64]:
    """Root-raised-cosine taps with unit energy. Kept as a scalar loop, like the reference,
    so every tap is computed by the same operations in the same order."""
    sps, beta, span = QPSK_SPS, QPSK_RRC_BETA, QPSK_RRC_SPAN
    n = np.arange(-span * sps // 2, span * sps // 2 + 1) / sps
    taps = np.empty_like(n)
    for i, t in enumerate(n):
        if np.isclose(t, 0.0):
            taps[i] = 1 - beta + 4 * beta / np.pi
        elif np.isclose(abs(t), 1 / (4 * beta)):
            taps[i] = (
                beta
                / np.sqrt(2)
                * (
                    (1 + 2 / np.pi) * np.sin(np.pi / (4 * beta))
                    + (1 - 2 / np.pi) * np.cos(np.pi / (4 * beta))
                )
            )
        else:
            taps[i] = (
                np.sin(np.pi * t * (1 - beta)) + 4 * beta * t * np.cos(np.pi * t * (1 + beta))
            ) / (np.pi * t * (1 - (4 * beta * t) ** 2))
    unit: npt.NDArray[np.float64] = taps / np.sqrt(np.sum(taps**2))
    unit.setflags(write=False)
    return unit


def rrc_taps() -> npt.NDArray[np.float64]:
    """A copy of the aura_qpsk_v1 shaping filter (65 taps, unit energy)."""
    return _rrc_taps().copy()


def snap_to_grid(values: Complex) -> npt.NDArray[np.complex64]:
    """Snap to multiples of SAMPLE_GRID, truncating toward zero, so magnitudes never grow.

    Adding 0.0 turns -0.0 into 0.0, so the bytes do not depend on the sign of a zero either.
    Every grid value within full scale is exact in float32.
    """
    if not np.all(np.isfinite(values)) or np.max(np.abs(values), initial=0.0) > 1:
        raise ValueError("Samples must be finite and within full scale")
    real = np.trunc(values.real / SAMPLE_GRID) * SAMPLE_GRID + 0.0
    imag = np.trunc(values.imag / SAMPLE_GRID) * SAMPLE_GRID + 0.0
    snapped = np.empty(len(values), dtype=np.complex64)
    snapped.real, snapped.imag = real, imag
    return snapped


def sha256_complex64(samples: npt.NDArray[np.complex64]) -> str:
    """SHA-256 of little-endian complex64 (float32 I, float32 Q), the bytes the DAC is sent."""
    return hashlib.sha256(samples.astype("<c8").tobytes()).hexdigest()


@dataclass(frozen=True)
class Waveform:
    """One burst of a built-in waveform, scaled so its peak magnitude is the amplitude."""

    name: str
    samples: npt.NDArray[np.complex64]
    samples_per_symbol: int
    details: Mapping[str, Any]


def _require_int(name: str, value: object, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{name} must be an integer from {low} to {high}")
    return value


@dataclass(frozen=True)
class WaveformSpec:
    name: str
    description: str
    samples_per_symbol: int
    # Half of the nominal occupied bandwidth, as a fraction of the sample rate.
    half_bandwidth_fraction: float
    generate: Callable[[float, int, int], Waveform]
