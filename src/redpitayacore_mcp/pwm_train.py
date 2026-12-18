"""Bounded 1 MHz burst train (PWM or sine) on one fast output (official SCPI service, cable only).

The train is finite in the generator itself: ``burst_cycles`` x ``repetitions`` is programmed
and read back before the output is enabled, so it ends on the board even if the host dies.
Bursts are back to back (the burst period equals the burst length). Both outputs are switched
off and read back as off before configuration and on every exit path.

An optional DC offset (``offset_v``) is programmed with ``VOLT:OFFS`` and read back like the
other settings; when it is not zero it is set back to 0 and read back on every exit path,
after both outputs are confirmed off. ``|offset| + amplitude`` must stay within the voltage
ceiling. The offset is meant for small lab tests of the DAC near code zero.

A square wave has odd harmonics far above the fundamental, so the operator band only covers
the fundamental: use it on a cable, never on an antenna. Gates: live mode, host, RP_ALLOW_TX
and band, RP_ALLOW_SCPI, the voltage ceiling (0.1 V peak at most, offset included),
RP_TX_MAX_SECONDS, and a per-call RF acknowledgement.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from .config import Settings
from .scpi_instrument import SCPI, _expect, _number

FREQUENCY_HZ = 1_000_000
CYCLES = 50_000
HARD_MAX_VPK = 0.1
MAX_SECONDS = 60.0
# The DAC step under test sits a few mV from code zero (board A: about -7 mV on OUT1 and
# -5 mV on OUT2), so +/-50 mV is ample to put a 5-20 mV sine across the step or well clear of
# it. Unlike the bursts, the offset is a level the connected input sees for the whole train;
# capping it at half the 0.1 V hard ceiling keeps that level small and leaves the rest of the
# peak budget (|offset| + amplitude <= ceiling) to the signal.
OFFSET_MAX_V = 0.05
# Smallest non-zero |offset|. ".9g" writes values below 1e-4 in exponent form ("5e-05"), and
# nothing in this repo shows the board's SCPI parser accepts that; 0.1 mV is also well below
# the 0.7-1.0 mV step the offset is meant to resolve.
OFFSET_MIN_V = 1e-4
Waveform = Literal["PWM", "SINE"]
# Function names as read back by SOUR<n>:FUNC?. "SINE" is the name scpi_instrument.capture
# already sends and reads back for its stepped-sine bursts; "PWM" is this module's original.
WAVEFORMS: tuple[str, ...] = ("PWM", "SINE")


def _offset_ok(offset_v: object) -> bool:
    """A finite real number: 0, or OFFSET_MIN_V to OFFSET_MAX_V in magnitude."""
    if isinstance(offset_v, bool) or not isinstance(offset_v, int | float):
        return False
    return math.isfinite(offset_v) and (
        offset_v == 0 or OFFSET_MIN_V <= abs(offset_v) <= OFFSET_MAX_V
    )


def _volts(value: float) -> str:
    return f"{value + 0.0:.9g}"  # + 0.0 turns -0.0 into 0.0, so no "-0" is ever sent


@dataclass(frozen=True)
class PwmTrain:
    channel: int
    amplitude_vpk: float
    repetitions: int
    frequency_hz: int = FREQUENCY_HZ
    duty: float = 0.5  # PWM only; not sent for SINE
    burst_cycles: int = CYCLES
    period_us: int = CYCLES  # 1 us per cycle at 1 MHz: the bursts follow each other without a gap
    offset_v: float = 0.0
    waveform: Waveform = "PWM"

    @property
    def duration_s(self) -> float:
        return self.repetitions * self.period_us * 1e-6


def plan_pwm(
    channel: int,
    amplitude_vpk: float,
    duration_s: float,
    *,
    offset_v: float = 0.0,
    waveform: Waveform = "PWM",
) -> PwmTrain:
    if channel not in (1, 2):
        raise ValueError("channel must be 1 or 2")
    if not math.isfinite(amplitude_vpk) or not 0 < amplitude_vpk <= HARD_MAX_VPK:
        raise ValueError(f"amplitude must be in (0, {HARD_MAX_VPK}] V peak")
    if not math.isfinite(duration_s) or not 0.05 <= duration_s <= MAX_SECONDS:
        raise ValueError(f"duration must be 0.05 to {MAX_SECONDS:g} s")
    if waveform not in WAVEFORMS:
        raise ValueError("waveform must be PWM or SINE")
    if not _offset_ok(offset_v):
        raise ValueError(
            f"offset must be a finite number, 0 or {OFFSET_MIN_V:g} to {OFFSET_MAX_V:g} V"
            " in magnitude"
        )
    if abs(offset_v) + amplitude_vpk > HARD_MAX_VPK:
        raise ValueError(f"|offset| + amplitude must be at most {HARD_MAX_VPK} V peak")
    return PwmTrain(
        channel,
        amplitude_vpk,
        max(1, round(duration_s / (CYCLES * 1e-6))),
        offset_v=float(offset_v) + 0.0,
        waveform=waveform,
    )


class PwmOutput:
    """Configured and armed on entry, sounding after :meth:`start`, confirmed off on exit."""

    def __init__(
        self,
        config: Settings,
        train: PwmTrain,
        *,
        acknowledge_rf_output: bool,
        allow_scpi: bool,
        max_vpk: float,
        port: int = 5000,
        connect: Callable[..., Any] = SCPI,
    ) -> None:
        self.config, self.train, self.port, self.connect = config, train, port, connect
        self.ack, self.allow_scpi, self.max_vpk = acknowledge_rf_output, allow_scpi, max_vpk
        self.off_confirmed = False
        self.scpi: Any = None

    def _check(self) -> None:
        c, t = self.config, self.train
        if (
            c.mode != "live"
            or not c.host
            or self.allow_scpi is not True
            or not c.allow_tx
            or self.ack is not True
        ):
            raise PermissionError(
                "PWM needs live mode, a host, RP_ALLOW_SCPI, RP_ALLOW_TX and an RF acknowledgement"
            )
        if (
            c.tx_min_hz is None
            or c.tx_max_hz is None
            or not c.tx_min_hz <= t.frequency_hz <= c.tx_max_hz
        ):
            raise PermissionError("PWM frequency outside the operator TX band")
        if t.duration_s > c.tx_max_seconds:
            raise PermissionError("PWM train is longer than RP_TX_MAX_SECONDS")
        if not 0 < t.amplitude_vpk <= min(self.max_vpk, HARD_MAX_VPK):
            raise PermissionError("PWM amplitude above the operator voltage ceiling")
        # Repeated here because a PwmTrain can be built without plan_pwm.
        if t.waveform not in WAVEFORMS:
            raise PermissionError("Waveform must be PWM or SINE")
        if not _offset_ok(t.offset_v):
            raise PermissionError(
                f"DC offset must be a finite number, 0 or {OFFSET_MIN_V:g} to {OFFSET_MAX_V:g} V"
                " in magnitude"
            )
        if abs(t.offset_v) + t.amplitude_vpk > min(self.max_vpk, HARD_MAX_VPK):
            raise PermissionError("DC offset plus amplitude above the operator voltage ceiling")

    def _off(self) -> None:
        for n in (1, 2):
            self.scpi.send(f"OUTPUT{n}:STATE OFF")
        for n in (1, 2):
            if self.scpi.query(f"OUTPUT{n}:STATE?").upper() not in {"0", "OFF"}:
                raise RuntimeError(f"OUT{n} off not confirmed; inspect the board")
        self.off_confirmed = True

    def _zero_offset(self) -> None:
        n = self.train.channel
        self.scpi.send(f"SOUR{n}:VOLT:OFFS 0")
        _number(self.scpi, f"SOUR{n}:VOLT:OFFS?", 0)

    def __enter__(self) -> PwmOutput:
        self._check()
        t, n = self.train, self.train.channel
        self.scpi = self.connect(self.config.host, self.port, self.config.timeout)
        try:
            self._off()
            self.scpi.send("GEN:RST")
            self._off()
            duty = [f"DCYC {t.duty:g}"] if t.waveform == "PWM" else []
            for cmd in (
                f"FUNC {t.waveform}",
                f"FREQ:FIX {t.frequency_hz}",
                *duty,
                f"VOLT {_volts(t.amplitude_vpk)}",
                f"VOLT:OFFS {_volts(t.offset_v)}",
                "TRig:SOUR INT",
                "BURS:STAT BURST",
                f"BURS:NCYC {t.burst_cycles}",
                f"BURS:NOR {t.repetitions}",
                f"BURS:INT:PER {t.period_us}",
                "BURS:LASTValue 0",
            ):
                self.scpi.send(f"SOUR{n}:{cmd}")
            _expect(self.scpi, f"SOUR{n}:FUNC?", t.waveform)
            _expect(self.scpi, f"SOUR{n}:BURS:STAT?", "BURST")
            duty_rb = [("DCYC", t.duty)] if t.waveform == "PWM" else []
            for q, want in (
                ("FREQ:FIX", t.frequency_hz),
                *duty_rb,
                ("VOLT", t.amplitude_vpk),
                ("VOLT:OFFS", t.offset_v),
                ("BURS:NCYC", t.burst_cycles),
                ("BURS:NOR", t.repetitions),
                ("BURS:INT:PER", t.period_us),
            ):
                _number(self.scpi, f"SOUR{n}:{q}?", want)
        except BaseException:
            self._shutdown()
            raise
        return self

    def start(self) -> None:
        n = self.train.channel
        self.off_confirmed = False
        self.scpi.send(f"OUTPUT{n}:STATE ON")
        self.scpi.send(f"SOUR{n}:TRig:INT")

    def _shutdown(self) -> None:
        try:
            try:
                self._off()
            finally:
                # Attempted even when the off readback failed: 0 V DC is the safer state either
                # way. With the default offset of 0 nothing extra is sent, as before.
                if self.train.offset_v != 0:
                    self._zero_offset()
        finally:
            self.scpi.close()

    def __exit__(self, *exc: object) -> None:
        self._shutdown()
