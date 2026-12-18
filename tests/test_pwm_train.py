"""Offline tests for the bounded PWM burst train (no hardware)."""

import dataclasses

import pytest

from redpitayacore_mcp.config import Settings
from redpitayacore_mcp.pwm_train import PwmOutput, PwmTrain, plan_pwm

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
    "train",
    [
        plan_pwm(1, 0.1, 8.0),
        plan_pwm(1, 0.08, 8.0, offset_v=-0.01, waveform="SINE"),
    ],
    ids=["pwm", "sine_with_offset"],
)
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
def test_every_gate_refuses_before_connecting(kw, train):
    def boom(*a):
        raise AssertionError("connected")

    kw = dict(kw)
    args = {k: kw.pop(k) for k in ("ack", "allow_scpi", "max_vpk") if k in kw}
    with pytest.raises(PermissionError):
        PwmOutput(
            Settings(**{**LIVE, **kw}),
            train,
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


# --- DC offset and sine -------------------------------------------------------------------

# The exact log of the default train before offset_v and waveform existed (commit 27adf59).
DEFAULT_LOG = [
    *["OUTPUT1:STATE OFF", "OUTPUT2:STATE OFF", "OUTPUT1:STATE?", "OUTPUT2:STATE?"],
    "GEN:RST",
    *["OUTPUT1:STATE OFF", "OUTPUT2:STATE OFF", "OUTPUT1:STATE?", "OUTPUT2:STATE?"],
    "SOUR1:FUNC PWM",
    "SOUR1:FREQ:FIX 1000000",
    "SOUR1:DCYC 0.5",
    "SOUR1:VOLT 0.1",
    "SOUR1:VOLT:OFFS 0",
    "SOUR1:TRig:SOUR INT",
    "SOUR1:BURS:STAT BURST",
    "SOUR1:BURS:NCYC 50000",
    "SOUR1:BURS:NOR 160",
    "SOUR1:BURS:INT:PER 50000",
    "SOUR1:BURS:LASTValue 0",
    "SOUR1:FUNC?",
    "SOUR1:BURS:STAT?",
    "SOUR1:FREQ:FIX?",
    "SOUR1:DCYC?",
    "SOUR1:VOLT?",
    "SOUR1:VOLT:OFFS?",
    "SOUR1:BURS:NCYC?",
    "SOUR1:BURS:NOR?",
    "SOUR1:BURS:INT:PER?",
    "OUTPUT1:STATE ON",
    "SOUR1:TRig:INT",
    *["OUTPUT1:STATE OFF", "OUTPUT2:STATE OFF", "OUTPUT1:STATE?", "OUTPUT2:STATE?"],
]


def run(train, fake=None, **kw):
    f = fake or FakeSCPI()
    with make(f, train, **kw) as out:
        out.start()
    return f


@pytest.mark.parametrize(
    "train",
    [
        plan_pwm(1, 0.1, 8.0),
        plan_pwm(1, 0.1, 8.0, offset_v=0.0, waveform="PWM"),
        plan_pwm(1, 0.1, 8.0, offset_v=0),
        plan_pwm(1, 0.1, 8.0, offset_v=-0.0),
        PwmTrain(1, 0.1, 160, offset_v=-0.0),
    ],
)
def test_default_offset_leaves_the_pwm_sequence_unchanged(train):
    assert (train.offset_v, train.waveform) == (0.0, "PWM")
    assert run(train).log == DEFAULT_LOG


def test_offset_is_sent_read_back_and_restored_after_off():
    f = run(plan_pwm(2, 0.02, 8.0, offset_v=-0.007))
    i = f.log.index
    assert i("SOUR2:VOLT:OFFS -0.007") < i("SOUR2:VOLT:OFFS?") < i("OUTPUT2:STATE ON")
    # Exit: both outputs off and read back first, then the offset back to 0 and read back.
    tail = f.log[i("SOUR2:TRig:INT") + 1 :]
    assert tail == [
        *["OUTPUT1:STATE OFF", "OUTPUT2:STATE OFF", "OUTPUT1:STATE?", "OUTPUT2:STATE?"],
        "SOUR2:VOLT:OFFS 0",
        "SOUR2:VOLT:OFFS?",
    ]
    assert f.v["SOUR2:VOLT:OFFS"] == "0" and f.v["OUTPUT2:STATE"] == "OFF" and f.closed
    assert not any(c.startswith("SOUR1:") for c in f.log)


def test_positive_offset_is_formatted_plainly():
    f = run(plan_pwm(1, 0.05, 1.0, offset_v=0.0125))
    assert "SOUR1:VOLT:OFFS 0.0125" in f.log and f.v["SOUR1:VOLT:OFFS"] == "0"


@pytest.mark.parametrize(
    "kw",
    [
        dict(offset_v=0.051),
        dict(offset_v=-0.051),
        dict(offset_v=0.05, amplitude_vpk=0.06),
        dict(offset_v=-0.001, amplitude_vpk=0.1),
        dict(offset_v=float("nan")),
        dict(offset_v=float("inf")),
        dict(offset_v=float("-inf")),
        dict(offset_v="0.01"),
        dict(offset_v=None),
        dict(offset_v=True),
        dict(offset_v=False),
        dict(offset_v=5e-5),
        dict(waveform="SQUARE"),
        dict(waveform="sine"),
        dict(waveform=None),
    ],
)
def test_plan_rejects_bad_offset_and_waveform(kw):
    with pytest.raises(ValueError):
        plan_pwm(**{"channel": 1, "amplitude_vpk": 0.02, "duration_s": 5.0, **kw})


@pytest.mark.parametrize(
    "offset_v, amplitude_vpk",
    [(0.05, 0.05), (-0.05, 0.05), (1e-4, 0.0999), (-0.007, 0.02), (-0.005, 0.005)],
)
def test_plan_accepts_offsets_within_bounds(offset_v, amplitude_vpk):
    t = plan_pwm(1, amplitude_vpk, 5.0, offset_v=offset_v, waveform="SINE")
    assert (t.offset_v, t.amplitude_vpk, t.waveform) == (offset_v, amplitude_vpk, "SINE")


def test_offset_plus_amplitude_above_operator_ceiling_refuses_before_connecting():
    def boom(*a):
        raise AssertionError("connected")

    # 0.04 + 0.02 = 0.06 V is inside the 0.1 V hard limit but above a 0.05 V operator ceiling.
    out = PwmOutput(
        Settings(**LIVE),
        plan_pwm(1, 0.04, 8.0, offset_v=-0.02),
        acknowledge_rf_output=True,
        allow_scpi=True,
        max_vpk=0.05,
        connect=boom,
    )
    with pytest.raises(PermissionError, match="offset"):
        out.__enter__()


@pytest.mark.parametrize(
    "kw",
    [
        dict(offset_v=0.08, amplitude_vpk=0.01),
        dict(offset_v=0.05, amplitude_vpk=0.1),
        dict(offset_v=float("nan")),
        dict(offset_v=float("inf")),
        dict(offset_v="0.01"),
        dict(waveform="ARB"),
    ],
)
def test_hand_built_train_is_checked_again_before_connecting(kw):
    def boom(*a):
        raise AssertionError("connected")

    train = PwmTrain(**{"channel": 1, "amplitude_vpk": 0.02, "repetitions": 160, **kw})
    with pytest.raises(PermissionError):
        PwmOutput(
            Settings(**LIVE),
            train,
            acknowledge_rf_output=True,
            allow_scpi=True,
            max_vpk=0.1,
            connect=boom,
        ).__enter__()


def test_offset_readback_mismatch_aborts_with_outputs_off():
    f = FakeSCPI(clamp={"SOUR1:VOLT:OFFS": "0"})
    with pytest.raises(RuntimeError, match="VOLT:OFFS"):
        run(plan_pwm(1, 0.02, 8.0, offset_v=-0.007), f)
    assert not any("STATE ON" in c for c in f.log)
    assert f.v["OUTPUT1:STATE"] == f.v["OUTPUT2:STATE"] == "OFF" and f.closed
    assert f.log[-2:] == ["SOUR1:VOLT:OFFS 0", "SOUR1:VOLT:OFFS?"]


def test_connection_error_mid_train_leaves_outputs_off_and_offset_zero():
    f = FakeSCPI(fail_on="SOUR1:TRig:INT")
    with pytest.raises(ConnectionError):
        run(plan_pwm(1, 0.02, 8.0, offset_v=-0.007, waveform="SINE"), f)
    assert f.log[-8:] == [
        "OUTPUT1:STATE ON",
        "SOUR1:TRig:INT",
        *["OUTPUT1:STATE OFF", "OUTPUT2:STATE OFF", "OUTPUT1:STATE?", "OUTPUT2:STATE?"],
        "SOUR1:VOLT:OFFS 0",
        "SOUR1:VOLT:OFFS?",
    ]
    assert f.v["OUTPUT1:STATE"] == f.v["OUTPUT2:STATE"] == "OFF"
    assert f.v["SOUR1:VOLT:OFFS"] == "0" and f.closed


def test_body_exception_with_offset_leaves_outputs_off_and_offset_zero():
    f = FakeSCPI()
    with pytest.raises(KeyError):
        with make(f, plan_pwm(2, 0.02, 8.0, offset_v=0.005)) as out:
            out.start()
            raise KeyError("x")
    assert f.v["OUTPUT1:STATE"] == f.v["OUTPUT2:STATE"] == "OFF"
    assert f.v["SOUR2:VOLT:OFFS"] == "0" and f.closed and out.off_confirmed


def test_failed_offset_restore_is_an_error_after_outputs_are_off():
    f = FakeSCPI(clamp={"SOUR1:VOLT:OFFS": "-0.007"})
    with pytest.raises(RuntimeError, match="VOLT:OFFS"):
        run(plan_pwm(1, 0.02, 8.0, offset_v=-0.007), f)
    assert f.v["OUTPUT1:STATE"] == f.v["OUTPUT2:STATE"] == "OFF" and f.closed


def test_offset_restore_is_still_tried_when_off_is_unconfirmed():
    f = FakeSCPI(stuck_on=True)
    with pytest.raises(RuntimeError, match="OUT1 off not confirmed"):
        make(f, plan_pwm(1, 0.02, 8.0, offset_v=-0.007)).__enter__()
    assert f.log[-2:] == ["SOUR1:VOLT:OFFS 0", "SOUR1:VOLT:OFFS?"] and f.closed
    assert "GEN:RST" not in f.log


def test_sine_selects_sine_and_sends_no_duty_cycle():
    f = run(plan_pwm(1, 0.01, 1.0, offset_v=-0.005, waveform="SINE"))
    sour = [c for c in f.log if c.startswith("SOUR1:") and c != "SOUR1:TRig:INT"]
    assert sour[:10] == [
        "SOUR1:FUNC SINE",
        "SOUR1:FREQ:FIX 1000000",
        "SOUR1:VOLT 0.01",
        "SOUR1:VOLT:OFFS -0.005",
        "SOUR1:TRig:SOUR INT",
        "SOUR1:BURS:STAT BURST",
        "SOUR1:BURS:NCYC 50000",
        "SOUR1:BURS:NOR 20",
        "SOUR1:BURS:INT:PER 50000",
        "SOUR1:BURS:LASTValue 0",
    ]
    assert "SOUR1:FUNC?" in f.log and f.v["SOUR1:FUNC"] == "SINE"
    assert not any("DCYC" in c for c in f.log)
    assert f.v["OUTPUT1:STATE"] == "OFF" and f.v["SOUR1:VOLT:OFFS"] == "0" and f.closed


def test_sine_function_readback_mismatch_transmits_nothing():
    f = FakeSCPI(clamp={"SOUR1:FUNC": "SQUARE"})
    with pytest.raises(RuntimeError, match="FUNC"):
        run(plan_pwm(1, 0.01, 1.0, waveform="SINE"), f)
    assert not any("STATE ON" in c for c in f.log) and f.closed


def test_sine_has_the_same_duration_bounds():
    assert plan_pwm(1, 0.01, 8.0, waveform="SINE").repetitions == 160
    for d in (0.01, 61.0):
        with pytest.raises(ValueError):
            plan_pwm(1, 0.01, d, waveform="SINE")
