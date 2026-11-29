"""Offline tests for the bounded PWM burst train (no hardware)."""

import dataclasses

import pytest

from redpitayacore_mcp.config import Settings
from redpitayacore_mcp.pwm_train import PwmOutput, plan_pwm

LIVE = dict(
    mode="live",
    host="192.0.2.1",
    allow_rx=True,
    allow_tx=True,
    tx_min_hz=900_000,
    tx_max_hz=1_100_000,
    tx_max_seconds=15.0,
)


class FakeSCPI:
    """Echoes configured values on query; records every command."""

    def __init__(self, clamp=None, stuck_on=False, fail_on=None):
        self.log, self.v, self.closed = [], {}, False
        self.clamp, self.stuck_on, self.fail_on = clamp or {}, stuck_on, fail_on

    def send(self, cmd):
        self.log.append(cmd)
        if self.fail_on and cmd.startswith(self.fail_on):
            raise ConnectionError("lost")
        head, _, val = cmd.partition(" ")
        self.v[head] = self.clamp.get(head, val)

    def query(self, cmd):
        self.log.append(cmd)
        head = cmd.rstrip("?")
        if head.startswith("OUTPUT"):
            return "1" if self.stuck_on else ("1" if self.v.get(head) == "ON" else "0")
        return self.v.get(head, "")

    def close(self):
        self.closed = True


def make(fake, train=None, ack=True, allow_scpi=True, max_vpk=0.1, **over):
    return PwmOutput(
        Settings(**{**LIVE, **over}),
        train or plan_pwm(1, 0.1, 8.0),
        acknowledge_rf_output=ack,
        allow_scpi=allow_scpi,
        max_vpk=max_vpk,
        connect=lambda *a: fake,
    )


def test_plan_is_finite_and_continuous_at_1_mhz():
    t = plan_pwm(1, 0.1, 8.0)
    assert (t.frequency_hz, t.duty, t.burst_cycles, t.period_us) == (1_000_000, 0.5, 50_000, 50_000)
    assert t.repetitions == 160 and t.duration_s == pytest.approx(8.0)


@pytest.mark.parametrize(
    "kw",
    [
        dict(channel=3),
        dict(amplitude_vpk=0.0),
        dict(amplitude_vpk=0.11),
        dict(amplitude_vpk=float("nan")),
        dict(duration_s=0.01),
        dict(duration_s=61.0),
    ],
)
def test_plan_rejects_bad_values(kw):
    with pytest.raises(ValueError):
        plan_pwm(**{"channel": 1, "amplitude_vpk": 0.05, "duration_s": 5.0, **kw})


@pytest.mark.parametrize(
    "kw",
    [
        dict(ack=False),
        dict(ack=1),
        dict(allow_scpi=False),
        dict(allow_tx=False),
        dict(tx_min_hz=2_000_000, tx_max_hz=3_000_000),
        dict(tx_max_seconds=5.0),
        dict(max_vpk=0.05),
        dict(mode="mock"),
    ],
)
def test_every_gate_refuses_before_connecting(kw):
    def boom(*a):
        raise AssertionError("connected")

    kw = dict(kw)
    args = {k: kw.pop(k) for k in ("ack", "allow_scpi", "max_vpk") if k in kw}
    with pytest.raises(PermissionError):
        PwmOutput(
            Settings(**{**LIVE, **kw}),
            plan_pwm(1, 0.1, 8.0),
            acknowledge_rf_output=args.get("ack", True),
            allow_scpi=args.get("allow_scpi", True),
            max_vpk=args.get("max_vpk", 0.1),
            connect=boom,
        ).__enter__()


def test_output_is_off_before_configuration_and_after_exit():
    f = FakeSCPI()
    with make(f, plan_pwm(2, 0.1, 8.0)) as out:
        out.start()
    i = f.log.index
    assert (
        i("OUTPUT1:STATE OFF")
        < i("GEN:RST")
        < i("SOUR2:FUNC PWM")
        < i("OUTPUT2:STATE ON")
        < i("SOUR2:TRig:INT")
    )
    assert (
        f.log.count("OUTPUT2:STATE OFF") >= 2
        and f.v["OUTPUT1:STATE"] == f.v["OUTPUT2:STATE"] == "OFF"
    )
    assert f.v["SOUR2:BURS:STAT"] == "BURST" and f.v["SOUR2:BURS:NOR"] == "160" and f.closed
    assert not any(c.startswith("OUTPUT1:STATE ON") for c in f.log)
    assert out.off_confirmed


def test_clamped_setting_means_nothing_is_transmitted():
    f = FakeSCPI(clamp={"SOUR1:BURS:NCYC": "1000"})
    with pytest.raises(RuntimeError, match="NCYC"):
        with make(f) as out:
            out.start()
    assert not any("STATE ON" in c for c in f.log) and f.closed


def test_off_is_sent_when_the_body_raises():
    f = FakeSCPI()
    with pytest.raises(KeyError):
        with make(f) as out:
            out.start()
            raise KeyError("x")
    assert f.v["OUTPUT1:STATE"] == "OFF" and f.closed


def test_unconfirmed_off_is_an_error():
    f = FakeSCPI(stuck_on=True)
    with pytest.raises(RuntimeError, match="OUT"):
        make(f).__enter__()


def test_train_is_immutable():
    with pytest.raises(dataclasses.FrozenInstanceError):
        plan_pwm(1, 0.1, 8.0).amplitude_vpk = 1.0
