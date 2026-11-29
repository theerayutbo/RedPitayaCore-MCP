"""Fixed registry of built-in TX waveforms. Tool input only picks a name and bounded integers.

There is no I/Q upload, file path or expression: every sample comes from a generator in this
module, so what a burst can contain is reviewed here, not chosen by a caller.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from types import MappingProxyType
from typing import Literal, cast, get_args

import numpy as np
import numpy.typing as npt

from .protocol import TX_BLOCK_SAMPLES, ramp_blocks
from .waveform_base import (
    BURST_INDEX_MAX,
    N_PAYLOAD_MAX,
    N_PAYLOAD_MIN,
    QPSK_RRC_BETA,
    QPSK_RRC_SPAN,
    QPSK_SPS,
    REPETITIONS_MAX,
    SAMPLE_GRID,
    Complex,
    Waveform,
    WaveformSpec,
    _require_int,
    _rrc_taps,
    rrc_taps,
    sha256_complex64,
    snap_to_grid,
)
from .waveform_library import library_specs

# aura_qpsk_v1. Symbols and modulate() match AURA's reference (src/aura/acquisition/synthetic_rf.py)
# bit for bit in float64; the sent samples are that output, peak-scaled and snapped to the grid.
QPSK_PN_SEED = 0x5A
QPSK_PN_SYMBOLS = 16
QPSK_PN_REPETITIONS = 4
QPSK_RAMP_SYMBOLS = 8
QPSK_PAYLOAD_SEED = 0xA5

WaveformName = Literal[
    "aura_qpsk_v1",
    "aura_cw_v1",
    "aura_am_v1",
    "aura_dsbsc_v1",
    "aura_ssb_v1",
    "aura_nbfm_v1",
    "aura_wbfm_v1",
    "aura_pm_v1",
    "aura_ook_v1",
    "aura_ask4_v1",
    "aura_bpsk_v1",
    "aura_psk8_v1",
    "aura_pi4qpsk_v1",
    "aura_qam16_v1",
    "aura_qam64_v1",
    "aura_fsk2_v1",
    "aura_fsk4_v1",
    "aura_gmsk_v1",
    "aura_ofdm_v1",
    "aura_dsss_v1",
    "aura_css_v1",
    "aura_pulse_v1",
    "aura_lfm_v1",
    "aura_nlfm_v1",
    "aura_barker13_v1",
    "aura_p4_v1",
    "aura_fmcw_saw_v1",
    "aura_fmcw_tri_v1",
    "aura_fhop_v1",
]

# The waveform interface, including the pieces that now live in waveform_base.
__all__ = [
    "BURST_INDEX_MAX",
    "BurstStream",
    "Complex",
    "N_PAYLOAD_MAX",
    "N_PAYLOAD_MIN",
    "QPSK_PAYLOAD_SEED",
    "QPSK_PN_REPETITIONS",
    "QPSK_PN_SEED",
    "QPSK_PN_SYMBOLS",
    "QPSK_RAMP_SYMBOLS",
    "QPSK_RRC_BETA",
    "QPSK_RRC_SPAN",
    "QPSK_SPS",
    "REPETITIONS_MAX",
    "SAMPLE_GRID",
    "WAVEFORMS",
    "Waveform",
    "WaveformName",
    "WaveformSpec",
    "burst_symbols",
    "modulate",
    "payload_symbols",
    "pn_symbols",
    "qpsk",
    "ramp_symbols",
    "rrc_taps",
    "sha256_complex64",
    "snap_to_grid",
    "waveform_spec",
]


def qpsk(rng: np.random.Generator, n: int) -> Complex:
    b = rng.integers(0, 2, size=(n, 2))
    symbols: Complex = ((1 - 2 * b[:, 0]) + 1j * (1 - 2 * b[:, 1])) / np.sqrt(2)
    return symbols


def pn_symbols() -> Complex:
    """The known 16-symbol PN preamble, shared by every burst."""
    return qpsk(np.random.default_rng(QPSK_PN_SEED), QPSK_PN_SYMBOLS)


def ramp_symbols() -> Complex:
    """Eight symbols alternating (1+1j)/sqrt(2) and (-1-1j)/sqrt(2), starting with the first."""
    ramp: Complex = np.tile(np.array([1 + 1j, -1 - 1j]) / np.sqrt(2), QPSK_RAMP_SYMBOLS // 2)
    return ramp


def payload_symbols(burst_index: int, n_payload: int) -> Complex:
    return qpsk(np.random.default_rng([QPSK_PAYLOAD_SEED, burst_index]), n_payload)


def burst_symbols(burst_index: int, n_payload: int) -> Complex:
    symbols: Complex = np.concatenate(
        [
            ramp_symbols(),
            np.tile(pn_symbols(), QPSK_PN_REPETITIONS),
            payload_symbols(burst_index, n_payload),
        ]
    )
    return symbols


def modulate(symbols: Complex) -> Complex:
    up = np.zeros(len(symbols) * QPSK_SPS, dtype=complex)
    up[::QPSK_SPS] = symbols
    return cast(Complex, np.convolve(up, _rrc_taps(), mode="full"))


def _aura_qpsk_v1(amplitude: float, burst_index: int, n_payload: int) -> Waveform:
    if type(amplitude) not in {int, float} or not (math.isfinite(amplitude) and 0 < amplitude <= 1):
        raise ValueError("Amplitude must be a finite fraction of full scale, above 0, at most 1")
    _require_int("burst_index", burst_index, 0, BURST_INDEX_MAX)
    _require_int("n_payload", n_payload, N_PAYLOAD_MIN, N_PAYLOAD_MAX)
    symbols = burst_symbols(burst_index, n_payload)
    shaped = modulate(symbols)
    peak = float(np.max(np.abs(shaped)))
    samples = snap_to_grid(shaped * (amplitude / peak))
    samples.setflags(write=False)
    sent = samples.astype(np.complex128)
    return Waveform(
        name="aura_qpsk_v1",
        samples=samples,
        samples_per_symbol=QPSK_SPS,
        details={
            "modulation": "QPSK: (1-2*b0 + 1j*(1-2*b1)) / sqrt(2), bits from numpy default_rng",
            "pulse_shape": "root-raised-cosine, unit-energy taps",
            "samples_per_symbol": QPSK_SPS,
            "rrc_beta": QPSK_RRC_BETA,
            "rrc_span_symbols": QPSK_RRC_SPAN,
            "rrc_taps": len(_rrc_taps()),
            "ramp_symbols": QPSK_RAMP_SYMBOLS,
            "pn_symbols": QPSK_PN_SYMBOLS,
            "pn_repetitions": QPSK_PN_REPETITIONS,
            "pn_seed": QPSK_PN_SEED,
            "payload_seed": [QPSK_PAYLOAD_SEED, burst_index],
            "burst_index": burst_index,
            "n_payload": n_payload,
            "burst_symbols": len(symbols),
            "burst_samples": len(samples),
            "peak_magnitude": float(np.max(np.abs(sent))),
            "rms_magnitude": math.sqrt(float(np.mean(sent.real**2 + sent.imag**2))),
            "sample_grid": "multiples of 2**-24 of full scale, truncated toward zero, -0.0 as 0.0",
            "baseband_sha256": sha256_complex64(samples),
            "unscaled_sha256": sha256_complex64(snap_to_grid(shaped)),
            "sha256_format": "little-endian complex64 (float32 I, float32 Q) of one burst on the "
            "sample grid; baseband_sha256 is after peak scaling (what is sent), unscaled_sha256 "
            "is the RRC-filtered symbols before scaling",
        },
    )


# Read-only at runtime. A new waveform needs a code change and review, never tool input.
WAVEFORMS: Mapping[str, WaveformSpec] = MappingProxyType(
    {
        "aura_qpsk_v1": WaveformSpec(
            name="aura_qpsk_v1",
            description="8 ramp symbols, 4 x 16-symbol PN preamble (seed 0x5A), QPSK payload "
            "(seed [0xA5, burst_index]); RRC beta 0.35, 8 samples per symbol, span 8 symbols",
            samples_per_symbol=QPSK_SPS,
            half_bandwidth_fraction=(1 + QPSK_RRC_BETA) / (2 * QPSK_SPS),
            generate=_aura_qpsk_v1,
        ),
        **library_specs(),
    }
)
if set(get_args(WaveformName)) != set(WAVEFORMS):
    raise RuntimeError("WaveformName must list exactly the registered waveforms")


def waveform_spec(name: object) -> WaveformSpec:
    if type(name) is not str or name not in WAVEFORMS:
        raise ValueError(f"Unknown waveform; built-in waveforms are {sorted(WAVEFORMS)}")
    return WAVEFORMS[name]


class BurstStream:
    """Repeated bursts separated by silent gaps, cut into whole 2048-sample TX blocks on demand.

    Nothing is materialised beyond one burst, so long gaps cost no memory. The last block is
    padded with zeros to the block boundary.
    """

    def __init__(
        self, burst: npt.NDArray[np.complex64], sample_rate: int, repetitions: int, gap: int
    ):
        if burst.dtype != np.complex64 or burst.ndim != 1 or len(burst) < 1:
            raise ValueError("A burst must be a non-empty one-dimensional complex64 array")
        _require_int("repetitions", repetitions, 1, REPETITIONS_MAX)
        if type(gap) is not int or gap < 0:
            raise ValueError("The gap must be a whole number of samples, at least 0")
        self.burst = burst
        self.sample_rate = sample_rate
        self.repetitions = repetitions
        self.gap = gap
        self.period = len(burst) + gap
        self.active_samples = repetitions * len(burst) + (repetitions - 1) * gap
        self.blocks = math.ceil(self.active_samples / TX_BLOCK_SAMPLES)
        self.padding_samples = self.blocks * TX_BLOCK_SAMPLES - self.active_samples
        self._silence = bytes(TX_BLOCK_SAMPLES * 8)

    def samples(self, index: int) -> npt.NDArray[np.complex64]:
        if type(index) is not int or not 0 <= index < self.blocks:
            raise IndexError("Block index outside the burst")
        n = np.arange(index * TX_BLOCK_SAMPLES, (index + 1) * TX_BLOCK_SAMPLES)
        offset = n % self.period
        inside = (n < self.active_samples) & (offset < len(self.burst))
        out = np.zeros(TX_BLOCK_SAMPLES, dtype=np.complex64)
        out[inside] = self.burst[offset[inside]]
        return out

    def block(self, index: int) -> bytes:
        """The block as sent: no edge shaping, since the waveform is the measurement."""
        out = self.samples(index)
        if not out.any():
            return self._silence
        return out.astype("<c8").tobytes()

    def falling(self, index: int) -> bytes:
        """The block with a falling edge, for a stop before the end."""
        return ramp_blocks(self.block(index), self.sample_rate)[1]
