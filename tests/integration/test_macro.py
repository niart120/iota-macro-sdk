import httpx
import pytest

from iota_macro import (
    Game,
    InputExecutionError,
    InputReleaseError,
    IotaError,
    ObservationError,
    TransportError,
    ms,
    s,
    us,
)


def test_press_then_observe(device, clock):
    with Game() as game:
        target = clock.current + s(1)
        result = game.press("A", "RIGHT", "UP", duration=ms(80), at=target)
        assert result.pressed_at == target and result.elapsed == ms(80)
        assert device.calls[-1] == (
            "input/act",
            {
                "instance_id": device.status["instance_id"],
                "commands": [
                    {"offset_us": 0, "replace": {"buttons": ["A"], "dpad": "UP_RIGHT"}},
                    {"offset_us": 80000, "replace": {}},
                ],
                "start_us": target.us,
            },
        )
        frame = game.observe(after=result.released_at, timeout=s(1), max_width=10)
        assert device.calls[-1] == (
            "video/observe",
            {
                "format": "raw",
                "wait_us": 1000000,
                "after_us": result.released_at.us,
                "max_width": 10,
            },
        )
        assert frame.captured_at > result.released_at
        assert frame.bgr.shape == (1, 2, 3) and not frame.bgr.flags.writeable
        game.wait(ms(90))
        game.observe()
        assert device.calls[-1][1] == {"format": "raw"}
        assert frame.bgr[0, 1].tolist() == [3, 4, 5]
        assert clock.current == result.released_at + ms(90)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"duration": us(0)},
        {"touch": (320, 0)},
        {"duration": 1},
        {"at": 1},
        {"right_stick": (0, 101)},
        {"left_stick": (True, 3)},
    ],
)
def test_reject(device, kwargs):
    with Game() as game, pytest.raises((ValueError, TypeError)):
        game.press("A", **kwargs)
    assert len(device.calls) == 1


def test_coords(device):
    with Game() as game:
        game.press(touch=(319, 239), left_stick=(-100, 50))
        assert device.calls[-1][1]["commands"][0]["replace"] == {
            "touch": [319, 239],
            "left": [-100, 50],
        }


def test_partial(device):
    device.handlers["input/act"] = lambda _: httpx.Response(
        200,
        json={
            "instance_id": device.status["instance_id"],
            "status": "completed",
            "sent": 1,
            "total": 2,
            "sent_us": [0],
            "request_id": "x",
            "reason": None,
            "start_us": 0,
        },
    )
    with pytest.raises(InputExecutionError) as exc, Game() as game:
        game.press("A")
    assert exc.value.result.sent == 1
    assert device.calls[-1] == ("input/stop", {"instance_id": device.status["instance_id"]})


def test_transport(device):
    def fail(_):
        raise httpx.ReadError("lost response")

    device.handlers.update({"input/act": fail, "input/stop": fail})
    with pytest.raises(TransportError) as exc, Game() as game:
        game.press("A")
    assert [path for path, _ in device.calls] == ["status", "input/act", "input/stop"]
    assert "unconfirmed" in exc.value.__notes__[0]


def test_invalid_image(device):
    device.handlers["video/observe"] = lambda _: httpx.Response(200, content=b"x")
    with pytest.raises(ObservationError), Game() as game:
        game.observe()
    assert len(device.calls) == 2


def test_frame_timeout(device):
    device.handlers["video/observe"] = lambda _: httpx.Response(
        409,
        json={
            "status": 409,
            "code": "frame_not_ready",
            "detail": "timeout",
            "type": "about:blank",
            "title": "timeout",
        },
    )
    with pytest.raises(TimeoutError), Game() as game:
        game.observe(timeout=ms(30))
    assert len(device.calls) == 2


@pytest.mark.parametrize("code", ["queue_full", "unknown_code"])
def test_only_known_rejection_is_safe_to_retry(device, code):
    act = device.handlers["input/act"]
    device.handlers["input/act"] = lambda _: httpx.Response(
        409,
        json={"status": 409, "code": code, "type": "about:blank", "title": code, "detail": code},
    )
    game = Game()
    with pytest.raises(IotaError) as exc:
        game.press("A")
    assert exc.value.code == code
    device.handlers["input/act"] = act
    if code == "queue_full":
        game.press("B")
        game.close()
    else:
        with pytest.raises(InputReleaseError):
            game.press("B")
        with pytest.raises(InputReleaseError):
            game.close()
    assert "input/stop" not in [p for p, _ in device.calls]


def test_first_submission_rejected_on_restart(device):
    with Game() as game:
        device.status["instance_id"] = "new"
        with pytest.raises(IotaError) as err:
            game.press("A")
        assert err.value.code == "instance_mismatch"
        assert game.status().instance_id == "new"
        game.press("B")
    assert [p for p, _ in device.calls] == ["status", "input/act", "status", "input/act"]
    assert device.calls[1][1]["instance_id"] != "new"
    assert device.calls[-1][1]["instance_id"] == "new"


def test_reversed_send_times_are_not_a_success(device):
    act = device.handlers["input/act"]

    def reversed_times(body):
        data = act(body).json()
        data["sent_us"].reverse()
        return httpx.Response(200, json=data)

    device.handlers["input/act"] = reversed_times
    with pytest.raises(TransportError, match="out-of-order"), Game() as game:
        game.press("A")
    assert device.calls[-1][0] == "input/stop"
