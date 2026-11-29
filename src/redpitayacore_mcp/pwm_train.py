"""Bounded 1 MHz PWM burst train on one fast output (official SCPI service, cable only).

The train is finite in the generator itself: ``burst_cycles`` x ``repetitions`` is programmed
and read back before the output is enabled, so it ends on the board even if the host dies.
Bursts are back to back (the burst period equals the burst length). Both outputs are switched
off and read back as off before configuration and on every exit path.

A square wave has odd harmonics far above the fundamental, so the operator band only covers
the fundamental: use it on a cable, never on an antenna. Gates: live mode, host, RP_ALLOW_TX
and band, RP_ALLOW_SCPI, the voltage ceiling (0.1 V peak at most), RP_TX_MAX_SECONDS, and a
per-call RF acknowledgement.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .config import Settings
from .scpi_instrument import SCPI, _expect, _number

FREQUENCY_HZ = 1_000_000
CYCLES = 50_000
HARD_MAX_VPK = 0.1
MAX_SECONDS = 60.0


@dataclass(frozen=True)
class PwmTrain:
    channel: int
    amplitude_vpk: float
    repetitions: int
    frequency_hz: int = FREQUENCY_HZ
    duty: float = 0.5
    burst_cycles: int = CYCLES
    period_us: int = CYCLES  # 1 us per cycle at 1 MHz: the bursts follow each other without a gap

    @property
    def duration_s(self) -> float:
        return self.repetitions * self.period_us * 1e-6


def plan_pwm(channel: int, amplitude_vpk: float, duration_s: float) -> PwmTrain:
    if channel not in (1, 2):
        raise ValueError("channel must be 1 or 2")
    if not math.isfinite(amplitude_vpk) or not 0 < amplitude_vpk <= HARD_MAX_VPK:
        raise ValueError(f"amplitude must be in (0, {HARD_MAX_VPK}] V peak")
    if not math.isfinite(duration_s) or not 0.05 <= duration_s <= MAX_SECONDS:
        raise ValueError(f"duration must be 0.05 to {MAX_SECONDS:g} s")
    return PwmTrain(channel, amplitude_vpk, max(1, round(duration_s / (CYCLES * 1e-6))))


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

    def _off(self) -> None:
        for n in (1, 2):
            self.scpi.send(f"OUTPUT{n}:STATE OFF")
        for n in (1, 2):
            if self.scpi.query(f"OUTPUT{n}:STATE?").upper() not in {"0", "OFF"}:
                raise RuntimeError(f"OUT{n} off not confirmed; inspect the board")
        self.off_confirmed = True

    def __enter__(self) -> PwmOutput:
        self._check()
        t, n = self.train, self.train.channel
        self.scpi = self.connect(self.config.host, self.port, self.config.timeout)
        try:
            self._off()
            self.scpi.send("GEN:RST")
            self._off()
            for cmd in (
                "FUNC PWM",
                f"FREQ:FIX {t.frequency_hz}",
                f"DCYC {t.duty:g}",
                f"VOLT {t.amplitude_vpk:.9g}",
                "VOLT:OFFS 0",
                "TRig:SOUR INT",
                "BURS:STAT BURST",
                f"BURS:NCYC {t.burst_cycles}",
                f"BURS:NOR {t.repetitions}",
                f"BURS:INT:PER {t.period_us}",
                "BURS:LASTValue 0",
            ):
                self.scpi.send(f"SOUR{n}:{cmd}")
            _expect(self.scpi, f"SOUR{n}:FUNC?", "PWM")
            _expect(self.scpi, f"SOUR{n}:BURS:STAT?", "BURST")
            for q, want in (
                ("FREQ:FIX", t.frequency_hz),
                ("DCYC", t.duty),
                ("VOLT", t.amplitude_vpk),
                ("VOLT:OFFS", 0),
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
            self._off()
        finally:
            self.scpi.close()

    def __exit__(self, *exc: object) -> None:
        self._shutdown()
