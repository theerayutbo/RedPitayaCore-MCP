"""The built-in waveform library: bounded, deterministic, and inside the declared bandwidth."""

from __future__ import annotations

import numpy as np
import pytest

from redpitayacore_mcp.waveform_library import RADAR, RADIO
from redpitayacore_mcp.waveforms import WAVEFORMS, waveform_spec

LIBRARY = sorted(set(WAVEFORMS) - {"aura_qpsk_v1"})
N = (8 + 64 + 96) * 8 + 64


def gen(name, amplitude=0.02, burst_index=0, n_payload=96):
    return waveform_spec(name).generate(amplitude, burst_index, n_payload)


def test_library_holds_the_requested_families():
    assert len(RADIO) >= 20 and len(RADAR) >= 8
    assert set(LIBRARY) == set(RADIO) | set(RADAR)
    for name in (
        "aura_bpsk_v1",
        "aura_qam16_v1",
        "aura_qam64_v1",
        "aura_am_v1",
        "aura_nbfm_v1",
        "aura_pm_v1",
        "aura_ook_v1",
        "aura_fsk2_v1",
        "aura_cw_v1",
        "aura_fmcw_saw_v1",
        "aura_barker13_v1",
    ):
        assert name in LIBRARY


@pytest.mark.parametrize("name", LIBRARY)
def test_every_waveform_is_bounded_deterministic_and_the_same_length(name):
    w = gen(name)
    assert w.samples.dtype == np.complex64 and w.samples.size == N
    assert np.all(np.isfinite(w.samples.view(np.float32)))
    assert np.max(np.abs(w.samples)) == pytest.approx(0.02, abs=2e-6)  # peak is the amplitude
    assert np.array_equal(w.samples, gen(name).samples)
    assert len(w.details["baseband_sha256"]) == 64


@pytest.mark.parametrize("name", LIBRARY)
def test_every_waveform_stays_inside_its_declared_bandwidth(name):
    spec = waveform_spec(name)
    x = gen(name, 1.0, 1).samples.astype(np.complex128)
    p = np.abs(np.fft.fft(x, 65536)) ** 2
    f = np.fft.fftfreq(65536)
    inside = p[np.abs(f) <= spec.half_bandwidth_fraction].sum() / p.sum()
    assert inside > 0.98, f"{name}: {inside:.4f}"
    assert 0 < spec.half_bandwidth_fraction <= 0.45


@pytest.mark.parametrize("name", LIBRARY)
def test_generator_rejects_bad_input(name):
    spec = waveform_spec(name)
    for bad in (0.0, -0.1, 1.5, float("nan"), True):
        with pytest.raises(ValueError):
            spec.generate(bad, 0, 96)
    for bad_index in (-1, 10_001, 1.0, True):
        with pytest.raises(ValueError):
            spec.generate(0.02, bad_index, 96)
    for bad_n in (0, 10_000, 96.0):
        with pytest.raises(ValueError):
            spec.generate(0.02, 0, bad_n)


DATA_MODES = [
    "aura_bpsk_v1",
    "aura_psk8_v1",
    "aura_pi4qpsk_v1",
    "aura_qam16_v1",
    "aura_qam64_v1",
    "aura_ask4_v1",
    "aura_ook_v1",
    "aura_fsk2_v1",
    "aura_fsk4_v1",
    "aura_gmsk_v1",
    "aura_ofdm_v1",
    "aura_dsss_v1",
    "aura_css_v1",
]


@pytest.mark.parametrize("name", DATA_MODES)
def test_data_modes_follow_the_burst_index(name):
    assert not np.array_equal(gen(name, burst_index=0).samples, gen(name, burst_index=1).samples)


def test_bpsk_is_one_dimensional_and_qam_is_not():
    b = gen("aura_bpsk_v1", 1.0).samples
    assert np.max(np.abs(b.imag)) < 1e-6
    q = gen("aura_qam16_v1", 1.0).samples
    assert np.std(q.imag) > 0.05


def test_constant_envelope_modes_have_flat_magnitude():
    for name in (
        "aura_cw_v1",
        "aura_nbfm_v1",
        "aura_wbfm_v1",
        "aura_fsk2_v1",
        "aura_gmsk_v1",
        "aura_fmcw_saw_v1",
        "aura_css_v1",
    ):
        mid = np.abs(gen(name, 1.0).samples[64:-64])
        assert mid.max() - mid.min() < 0.02, name


def test_amplitude_modes_vary_the_envelope():
    for name in ("aura_am_v1", "aura_qam64_v1", "aura_ook_v1"):
        mid = np.abs(gen(name, 1.0).samples[64:-64])
        assert mid.max() - mid.min() > 0.2, name


def test_fm_deviation_orders_and_fmcw_sweeps():
    def inst(name):
        x = gen(name, 1.0).samples.astype(np.complex128)[64:-64]
        return np.angle(x[1:] * np.conj(x[:-1])) / (2 * np.pi)

    assert np.ptp(inst("aura_wbfm_v1")) > 4 * np.ptp(inst("aura_nbfm_v1")) > 0
    f = inst("aura_fmcw_saw_v1")
    assert np.ptp(f) > 0.2  # a wide sweep, as a share of the sample rate


def test_pulse_radar_is_mostly_silent_and_compressed_pulses_correlate_sharply():
    x = np.abs(gen("aura_pulse_v1", 1.0).samples)
    assert np.mean(x > 0.5) < 0.25
    full = gen("aura_barker13_v1", 1.0).samples.astype(np.complex128)
    n = full.size
    b = full[:352]  # one pulse: the train itself correlates again at the pulse interval
    c = np.abs(np.correlate(b, b, mode="full"))
    peak = c.max()
    i = int(np.argmax(c))
    assert peak > 4 * np.delete(c, range(i - 60, i + 61)).max()
    assert n == N


def test_every_waveform_is_bounded_by_tx_gates_through_the_service():
    from redpitayacore_mcp.config import Settings
    from redpitayacore_mcp.service import Service

    svc = Service(
        Settings.from_env(
            {
                "RP_MODE": "mock",
                "RP_TX_MIN_HZ": "28900000",
                "RP_TX_MAX_HZ": "29100000",
                "RP_TX_MAX_AMPLITUDE": "0.02",
                "RP_TX_MAX_SECONDS": "10",
            }
        )
    )
    for name in LIBRARY:
        stream, details = svc._tx_waveform_plan(name, 29_000_000, 250_000, 0.01, 0, 96, 3, 0.05)
        assert details["name"] == name
        lo, hi = details["occupied_band_hz"]
        assert 28_900_000 <= lo < hi <= 29_100_000
