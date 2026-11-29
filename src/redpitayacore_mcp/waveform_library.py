"""Built-in lab waveforms besides aura_qpsk_v1: common radio modulations and simple radar pulses.

For closed, cabled lab measurements only. Every burst has the same length as an aura_qpsk_v1 burst
with the same n_payload, so a capture window fits all of them. Frequencies below are fractions of
the sample rate. Data modes are seeded by burst_index; the others are the same in every burst.

Each generator returns an unscaled complex baseband burst; :func:`_make` scales its peak to the
requested amplitude and snaps it to the sample grid.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import cast

import numpy as np
import numpy.typing as npt

from .waveform_base import (
    BURST_INDEX_MAX,
    N_PAYLOAD_MAX,
    N_PAYLOAD_MIN,
    QPSK_RRC_BETA,
    QPSK_SPS,
    Complex,
    Waveform,
    WaveformSpec,
    _require_int,
    _rrc_taps,
    sha256_complex64,
    snap_to_grid,
)

SPS = QPSK_SPS
SEED_BASE = 0xB0  # rng seeds are [SEED_BASE, waveform id, burst_index]
RAMP_SYMBOLS = 8
PREAMBLE_SYMBOLS = 64
PRI = 352  # samples between radar pulses
EDGE = 32  # raised-cosine on and off, in samples, for continuous waveforms

Gen = Callable[[int, int, int], Complex]


def _length(n_payload: int) -> int:
    return (RAMP_SYMBOLS + PREAMBLE_SYMBOLS + n_payload) * SPS + 64


def _rng(wid: int, burst_index: int) -> np.random.Generator:
    return np.random.default_rng([SEED_BASE, wid, burst_index])


def _edges(x: Complex, m: int = EDGE) -> Complex:
    up = 0.5 * (1 - np.cos(np.pi * (np.arange(m) + 0.5) / m))
    out = x.copy()
    out[:m] *= up
    out[-m:] *= up[::-1]
    return out


def _rrc_filtered(symbols: Complex) -> Complex:
    up = np.zeros(len(symbols) * SPS, dtype=complex)
    up[::SPS] = symbols
    return cast(Complex, np.convolve(up, _rrc_taps(), mode="full"))


def _linear(symbol_map: Callable[[np.random.Generator, int], npt.NDArray[np.complex128]]) -> Gen:
    def gen(wid: int, burst_index: int, n_payload: int) -> Complex:
        n = RAMP_SYMBOLS + PREAMBLE_SYMBOLS + n_payload
        return _rrc_filtered(symbol_map(_rng(wid, burst_index), n))

    return gen


def _bits(rng: np.random.Generator, n: int, k: int) -> npt.NDArray[np.int64]:
    return rng.integers(0, 2, size=(n, k))


def _bpsk(rng: np.random.Generator, n: int) -> Complex:
    return cast(Complex, (1.0 - 2.0 * _bits(rng, n, 1)[:, 0]).astype(complex))


def _psk8(rng: np.random.Generator, n: int) -> Complex:
    return cast(Complex, np.exp(1j * np.pi / 4 * rng.integers(0, 8, size=n)))


def _pi4qpsk(rng: np.random.Generator, n: int) -> Complex:
    step = np.pi / 4 * (1 + 2 * rng.integers(0, 4, size=n))
    return cast(Complex, np.exp(1j * np.cumsum(step)))


def _qam(side: int) -> Callable[[np.random.Generator, int], Complex]:
    levels = np.arange(-(side - 1), side, 2, dtype=float)
    levels = levels / math.sqrt(2 * float(np.mean(levels**2)))

    def symbols(rng: np.random.Generator, n: int) -> Complex:
        return cast(Complex, rng.choice(levels, n) + 1j * rng.choice(levels, n))

    return symbols


def _ask(levels: tuple[float, ...]) -> Callable[[np.random.Generator, int], Complex]:
    def symbols(rng: np.random.Generator, n: int) -> Complex:
        return cast(Complex, rng.choice(np.array(levels), n).astype(complex))

    return symbols


def _dsss(wid: int, burst_index: int, n_payload: int) -> Complex:
    n = RAMP_SYMBOLS + PREAMBLE_SYMBOLS + n_payload
    rng = _rng(wid, burst_index)
    chips = np.random.default_rng([SEED_BASE, wid, 999]).integers(0, 2, size=8) * 2 - 1
    data = np.repeat(rng.integers(0, 2, size=n // 8 + 1) * 2 - 1, 8)
    return _rrc_filtered((data * np.tile(chips, n // 8 + 1))[:n].astype(complex))


def _phase(increments: npt.NDArray[np.float64]) -> Complex:
    result: Complex = np.exp(2j * np.pi * np.cumsum(increments))
    return result


def _audio(t: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    tones: npt.NDArray[np.float64] = 0.6 * np.sin(2 * np.pi * 0.004 * t) + 0.4 * np.sin(
        2 * np.pi * 0.0109 * t
    )
    return tones


def _analog(kind: str) -> Gen:
    def gen(wid: int, burst_index: int, n_payload: int) -> Complex:
        n = _length(n_payload)
        t = np.arange(n, dtype=float)
        a = _audio(t)
        x: Complex
        if kind == "cw":
            x = np.ones(n, dtype=np.complex128)
        elif kind == "am":
            x = np.asarray(1.0 + 0.7 * a, dtype=np.complex128)
        elif kind == "dsbsc":
            x = np.asarray(a, dtype=np.complex128)
        elif kind == "ssb":
            low: Complex = np.exp(2j * np.pi * 0.004 * t)
            high: Complex = np.exp(2j * np.pi * 0.0109 * t)
            x = 0.6 * low + 0.4 * high
        elif kind == "nbfm":
            x = _phase(0.018 * a)
        elif kind == "wbfm":
            x = _phase(0.11 * a)
        else:  # pm
            x = np.exp(1j * 1.5 * a)
        return _edges(x)

    return gen


def _cpfsk(levels: tuple[float, ...], sps: int) -> Gen:
    def gen(wid: int, burst_index: int, n_payload: int) -> Complex:
        n = _length(n_payload)
        sym = _rng(wid, burst_index).choice(np.array(levels), n // sps + 1)
        return _edges(_phase(np.repeat(sym, sps)[:n]))

    return gen


def _gmsk(wid: int, burst_index: int, n_payload: int) -> Complex:
    n = _length(n_payload)
    sps = 8
    bits = _rng(wid, burst_index).integers(0, 2, size=n // sps + 1) * 2.0 - 1.0
    nrz = np.repeat(bits, sps)[:n]
    sigma = math.sqrt(math.log(2)) / (2 * math.pi * 0.5) * sps
    k = np.arange(-2 * sps, 2 * sps + 1)
    g = np.exp(-0.5 * (k / sigma) ** 2)
    f = np.convolve(nrz, g / g.sum(), mode="same")
    return _edges(_phase(0.25 * f / sps))


def _ofdm(wid: int, burst_index: int, n_payload: int) -> Complex:
    n = _length(n_payload)
    rng = _rng(wid, burst_index)
    nfft, cp, used = 64, 16, 24
    out: list[npt.NDArray[np.complex128]] = []
    while sum(map(len, out)) < n:
        spec = np.zeros(nfft, dtype=complex)
        b = _bits(rng, used, 2)
        qpsk = ((1 - 2 * b[:, 0]) + 1j * (1 - 2 * b[:, 1])) / math.sqrt(2)
        spec[1 : used // 2 + 1] = qpsk[: used // 2]
        spec[-(used // 2) :] = qpsk[used // 2 :]
        td = np.fft.ifft(spec)
        out.append(np.concatenate([td[-cp:], td]))
    return _edges(np.concatenate(out)[:n])


def _css(wid: int, burst_index: int, n_payload: int) -> Complex:
    n = _length(n_payload)
    m, bw = 64, 0.25
    sym = _rng(wid, burst_index).integers(0, m, size=n // m + 1)
    f = np.concatenate([((np.arange(m) + s) % m) / m * bw - bw / 2 for s in sym])[:n]
    return _edges(_phase(f))


def _fmcw(kind: str) -> Gen:
    def gen(wid: int, burst_index: int, n_payload: int) -> Complex:
        n = _length(n_payload)
        u = (np.arange(n) % PRI) / PRI
        if kind == "tri":
            u = 1 - np.abs(2 * u - 1)
        return _edges(_phase(0.15 * (2 * u - 1)))

    return gen


def _pulses(burst: Callable[[], Complex], n: int, soft: int = 4) -> Complex:
    pulse = burst()
    env = np.ones(len(pulse))
    k = 0.5 * (1 - np.cos(np.pi * (np.arange(soft) + 0.5) / soft))
    env[:soft], env[-soft:] = k, k[::-1]
    x = np.zeros(n, dtype=complex)
    for start in range(0, n - len(pulse), PRI):
        x[start : start + len(pulse)] = pulse * env
    return x


def _radar(kind: str) -> Gen:
    def gen(wid: int, burst_index: int, n_payload: int) -> Complex:
        n = _length(n_payload)
        t = np.arange(128) / 128 - 0.5
        if kind == "pulse":
            return _pulses(lambda: np.ones(32, dtype=complex), n)
        if kind == "lfm":
            return _pulses(lambda: _phase(0.2 * t), n)
        if kind == "nlfm":
            return _pulses(lambda: _phase(0.2 * (t + 3.0 * t**3)), n)
        if kind == "barker13":
            code = np.array([1, 1, 1, 1, 1, -1, -1, 1, 1, -1, 1, -1, 1], dtype=complex)
            return _pulses(lambda: np.repeat(code, 8), n)
        if kind == "p4":
            k = np.arange(16)
            code = np.exp(1j * np.pi * k * (k - 16) / 16)
            return _pulses(lambda: np.repeat(code, 8), n)
        hops = np.random.default_rng([SEED_BASE, wid, 0]).permutation(np.linspace(-0.2, 0.2, 8))
        x = np.zeros(n, dtype=complex)
        for i, start in enumerate(range(0, n - 96, 176)):
            x[start : start + 96] = _edges(np.exp(2j * np.pi * hops[i % 8] * np.arange(96)), 8)
        return x

    return gen


def _make(name: str, wid: int, gen: Gen) -> Callable[[float, int, int], Waveform]:
    def generate(amplitude: float, burst_index: int, n_payload: int) -> Waveform:
        if type(amplitude) not in {int, float} or not (
            math.isfinite(amplitude) and 0 < amplitude <= 1
        ):
            raise ValueError("Amplitude must be a finite fraction of full scale, in (0, 1]")
        _require_int("burst_index", burst_index, 0, BURST_INDEX_MAX)
        _require_int("n_payload", n_payload, N_PAYLOAD_MIN, N_PAYLOAD_MAX)
        raw = gen(wid, burst_index, n_payload)
        # A hair under unit peak, so rounding can never carry a sample past full scale.
        unit = raw / (float(np.max(np.abs(raw))) * (1 + 1e-9))
        samples = snap_to_grid(unit * amplitude)
        samples.setflags(write=False)
        sent = samples.astype(np.complex128)
        return Waveform(
            name=name,
            samples=samples,
            samples_per_symbol=SPS,
            details={
                "modulation": name.removeprefix("aura_").removesuffix("_v1"),
                "burst_samples": len(samples),
                "burst_index": burst_index,
                "n_payload": n_payload,
                "peak_magnitude": float(np.max(np.abs(sent))),
                "rms_magnitude": math.sqrt(float(np.mean(sent.real**2 + sent.imag**2))),
                "baseband_sha256": sha256_complex64(samples),
                # Parity with aura_qpsk_v1: the unscaled waveform at peak 1.
                "unscaled_sha256": sha256_complex64(snap_to_grid(unit)),
            },
        )

    return generate


# name: (id, half bandwidth as a share of the sample rate, generator, description)
_ENTRIES: dict[str, tuple[int, float, Gen, str]] = {
    "aura_cw_v1": (1, 0.02, _analog("cw"), "unmodulated carrier with raised-cosine edges"),
    "aura_am_v1": (2, 0.04, _analog("am"), "AM, 70 % depth, two audio tones"),
    "aura_dsbsc_v1": (3, 0.04, _analog("dsbsc"), "double sideband, suppressed carrier, two tones"),
    "aura_ssb_v1": (4, 0.04, _analog("ssb"), "single sideband, two tones"),
    "aura_nbfm_v1": (5, 0.08, _analog("nbfm"), "narrow FM, deviation 0.018 fs, two tones"),
    "aura_wbfm_v1": (6, 0.22, _analog("wbfm"), "wide FM, deviation 0.11 fs, two tones"),
    "aura_pm_v1": (7, 0.08, _analog("pm"), "PM, 1.5 rad, two tones"),
    "aura_ook_v1": (8, 0.12, _linear(_ask((0.0, 1.0))), "on-off keying, RRC, 8 samples per symbol"),
    "aura_ask4_v1": (9, 0.12, _linear(_ask((0.25, 0.5, 0.75, 1.0))), "4-level ASK, RRC"),
    "aura_bpsk_v1": (10, 0.12, _linear(_bpsk), "BPSK, RRC, 8 samples per symbol"),
    "aura_psk8_v1": (11, 0.12, _linear(_psk8), "8PSK, RRC"),
    "aura_pi4qpsk_v1": (12, 0.12, _linear(_pi4qpsk), "pi/4-DQPSK, RRC"),
    "aura_qam16_v1": (13, 0.12, _linear(_qam(4)), "16QAM, RRC"),
    "aura_qam64_v1": (14, 0.12, _linear(_qam(8)), "64QAM, RRC"),
    "aura_fsk2_v1": (15, 0.20, _cpfsk((-0.04, 0.04), 16), "2FSK, continuous phase, 16 sps"),
    "aura_fsk4_v1": (16, 0.24, _cpfsk((-0.06, -0.02, 0.02, 0.06), 16), "4FSK, continuous phase"),
    "aura_gmsk_v1": (17, 0.14, _gmsk, "GMSK, BT 0.5, 8 samples per symbol"),
    "aura_ofdm_v1": (18, 0.28, _ofdm, "OFDM, 64-point, 24 QPSK subcarriers, CP 16"),
    "aura_dsss_v1": (19, 0.12, _dsss, "BPSK spread by an 8-chip code, RRC"),
    "aura_css_v1": (20, 0.20, _css, "chirp spread spectrum, 64 samples per chirp, 0.25 fs wide"),
    "aura_pulse_v1": (21, 0.30, _radar("pulse"), "unmodulated pulses, 32 samples, PRI 352"),
    "aura_lfm_v1": (22, 0.22, _radar("lfm"), "linear FM pulses, 128 samples, PRI 352"),
    "aura_nlfm_v1": (23, 0.30, _radar("nlfm"), "non-linear FM pulses, 128 samples, PRI 352"),
    "aura_barker13_v1": (24, 0.40, _radar("barker13"), "Barker-13 pulses, 8 samples/chip, PRI 352"),
    "aura_p4_v1": (25, 0.40, _radar("p4"), "P4 polyphase pulses, 16 chips, PRI 352"),
    "aura_fmcw_saw_v1": (26, 0.22, _fmcw("saw"), "sawtooth FMCW, sweep 0.3 fs, period 352"),
    "aura_fmcw_tri_v1": (27, 0.22, _fmcw("tri"), "triangular FMCW, sweep 0.3 fs, period 352"),
    "aura_fhop_v1": (28, 0.30, _radar("fhop"), "frequency-hopped pulses, 8 hops"),
}
RADAR = tuple(k for k, v in _ENTRIES.items() if v[0] >= 21)
RADIO = tuple(k for k, v in _ENTRIES.items() if v[0] < 21)


def library_specs() -> dict[str, WaveformSpec]:
    return {
        name: WaveformSpec(
            name=name,
            description=desc,
            samples_per_symbol=SPS,
            half_bandwidth_fraction=half,
            generate=_make(name, wid, gen),
        )
        for name, (wid, half, gen, desc) in _ENTRIES.items()
    }


# Used by tests and docs: the RRC roll-off shared with aura_qpsk_v1.
RRC_BETA = QPSK_RRC_BETA
