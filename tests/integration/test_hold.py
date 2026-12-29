from contextlib import nullcontext

import httpx
import pytest

from iota_macro import Game, InputReleaseError, TransportError


def states(device):
    return [
        row["replace"]
        for path, body in device.calls
        if path == "input/act"
        for row in body["commands"]
    ]


def test_nested(device):
    with Game() as g, g.hold("B"), g.hold("B"):
        g.press("A")
    assert states(device) == [{"buttons": ["B"]}, {"buttons": ["A", "B"]}, {"buttons": ["B"]}, {}]


def test_switch(device):
    with Game() as g:
        with g.hold("RIGHT") as h:
            assert h.set("UP") is not None
            with pytest.raises(ValueError):
                g.press("DOWN")
            assert h.set("UP") is None
            h.set()
        with pytest.raises(RuntimeError):
            h.set("A")
    assert states(device) == [{"dpad": "RIGHT"}, {"dpad": "UP"}, {}]


@pytest.mark.parametrize("restart", [True, False])
def test_invalidated(device, restart):
    with (
        pytest.raises(InputReleaseError) if restart else nullcontext(),
        Game() as g,
        g.hold("A") as h,
    ):
        if restart:
            device.status["instance_id"] = "new"
            g.status()
        else:
            g.stop()
        with pytest.raises(RuntimeError):
            h.set("B")
    assert states(device) == [{"buttons": ["A"]}]


def test_restore(device):
    with pytest.raises(KeyError), Game() as g, g.hold("A"):
        raise KeyError
    assert states(device) == [{"buttons": ["A"]}, {}]
    assert device.calls[-1][0] == "input/act"


def test_conflict_is_atomic(device):
    with Game() as g, g.hold(left_stick=(0, 0)), g.hold("A") as h:
        with pytest.raises(ValueError):
            h.set(left_stick=(100, 0))
        g.press("B")
    assert states(device)[2] == {"buttons": ["A", "B"], "left": [0, 0]}


@pytest.mark.parametrize(
    ("failure", "expected"),
    [(httpx.ReadError("reply lost"), TransportError), (KeyboardInterrupt(), KeyboardInterrupt)],
)
def test_lost_stop_never_restores_outer_hold(device, failure, expected):
    def lost(_):
        raise failure

    device.handlers["input/stop"] = lost
    with pytest.raises(expected) as err, Game() as g, g.hold("B"), g.hold("A"):
        g.stop()
    assert "unconfirmed" in err.value.__notes__[0]
    assert states(device) == [{"buttons": ["B"]}, {"buttons": ["A", "B"]}]
    assert [path for path, _ in device.calls].count("input/stop") == 1


def test_failed_stop_blocks_input_until_explicit_recovery(device):
    def lost(_):
        raise httpx.ReadError("reply lost")

    with Game() as g, g.hold("B") as outer, g.hold("A") as inner:
        device.handlers["input/stop"] = lost
        with pytest.raises(TransportError):
            g.stop()
        for handle in (outer, inner):
            with pytest.raises(RuntimeError):
                handle.set("X")
        with pytest.raises(InputReleaseError):
            g.press("X")
        del device.handlers["input/stop"]
        g.stop()
        g.press("X")
    assert states(device)[2:] == [{"buttons": ["X"]}, {}]


def test_closed_before_scope_entry(device):
    with Game() as game:
        scope = game.hold("A")
    with pytest.raises(RuntimeError), scope:
        pytest.fail("closed scope entered")
    assert not states(device)


@pytest.mark.parametrize("failure", [httpx.ConnectError, KeyboardInterrupt])
def test_restore_and_close_errors_preserve_body_exception(device, monkeypatch, failure):
    def failed_release(_):
        raise failure("restore")

    original = ValueError("body")
    with pytest.raises(ValueError) as caught, Game() as game, game.hold("A"):
        close = device.client.close

        def interrupted_close():
            close()
            raise KeyboardInterrupt("client")

        monkeypatch.setattr(device.client, "close", interrupted_close)
        device.handlers["input/act"] = failed_release
        raise original
    assert caught.value is original
    assert original.__notes__[0] == "Hold release unconfirmed: restore"
    assert original.__notes__[-1] == "HTTP close failed: client"
    assert any("Input release unconfirmed" in n for n in original.__notes__) == (
        failure is KeyboardInterrupt
    )
    assert device.client.is_closed
    game.close()
    assert [p for p, _ in device.calls] == ["status", "input/act", "input/act", "input/stop"]
