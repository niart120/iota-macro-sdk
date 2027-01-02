"""Launch a dedicated Windows IOTA process. Never use the default live port."""

import os
import platform
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from iota_macro import Game, Timeline, ms, now, s

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="requires Windows QPC and iota.exe")


def _resolve_iota_exe() -> Path:
    configured = os.environ.get("IOTA_EXE", "").strip()
    if configured:
        return Path(configured).resolve(strict=True)
    discovered = shutil.which("iota")
    if discovered:
        return Path(discovered).resolve(strict=True)
    pytest.fail("Set IOTA_EXE or add iota to PATH to run Windows E2E tests.")


@pytest.fixture(scope="module")
def iota_port(tmp_path_factory):
    if sys.platform != "win32":
        pytest.skip("Windows only")
    exe = _resolve_iota_exe()
    root = tmp_path_factory.mktemp("iota")
    config = root / "mock.toml"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    config.write_text(
        f'port = {port}\ninput = "mock"\nvideo = "mock"\nmock_width = 320\nmock_height = 240\n',
        encoding="utf-8",
    )
    process = subprocess.Popen(
        [str(exe), "--config", str(config)],
        cwd=root,
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
    )
    try:
        deadline = time.monotonic() + 20
        with httpx.Client(trust_env=False, timeout=1) as client:
            while time.monotonic() < deadline:
                assert process.poll() is None, "IOTA exited during startup"
                try:
                    info = (
                        client.post(f"http://127.0.0.1:{port}/api/v1/status", json={})
                        .raise_for_status()
                        .json()
                    )
                except httpx.TransportError:
                    time.sleep(0.1)
                    continue
                if (
                    info["video"]["status"] == "connected"
                    and info["input"]["status"] == "connected"
                ):
                    assert info["input"]["target"] == {"device": "mock"}
                    assert info["video"]["device"] == "mock"
                    print(platform.platform(), sys.version, "IOTA", info["version"])
                    if expected := os.environ.get("IOTA_EXPECTED_VERSION"):
                        assert info["version"] == expected
                    assert info["os"] == "windows" and info["arch"] == "x86_64"
                    fmt = info["video"]["format"]
                    assert fmt["codec"] == "h264" and fmt["bitrate_bps"] == 16_000_000
                    yield port
                    return
                time.sleep(0.1)
        pytest.fail("IOTA mock startup timed out")
    finally:
        if process.poll() is None:
            try:
                process.send_signal(signal.CTRL_BREAK_EVENT)
                process.wait(timeout=15)
            except (OSError, subprocess.TimeoutExpired):
                process.terminate()
                process.wait(timeout=5)


def test_clock(iota_port):
    print("Clock implementation:", time.get_clock_info("perf_counter"))
    samples = []
    with httpx.Client(trust_env=False) as client:
        for _ in range(20):
            begin = now().us
            response = client.post(f"http://127.0.0.1:{iota_port}/api/v1/clock", json={})
            end = now().us
            clock = response.raise_for_status().json()
            assert clock["clock"] == "QPC"
            tick = clock["now_us"]
            samples.append((begin, tick, end))
            assert begin - 1 <= tick <= end + 1
    print("QPC samples (local before, IOTA, local after), us", samples)


def test_press_and_observe(iota_port):
    with Game(port=iota_port) as game:
        fmt = game.status().video.format
        assert fmt is not None and fmt.pixel_format == "bgr24"
        assert (fmt.width, fmt.height) == (320, 240)
        result = game.press("A", duration=ms(80))
        frame = game.observe(after=result.released_at, timeout=s(1))
        assert frame.generation == fmt.generation
        assert frame.captured_at > result.released_at
        assert frame.bgr.shape == (240, 320, 3)
        assert not frame.bgr.flags.writeable
        state = game.status().input.state
        assert state is not None and not state.buttons


def test_reservations(iota_port):
    seq = Timeline()
    seq.press("A")
    seq.wait(ms(50))
    with Game(port=iota_port) as game:
        target = now() + ms(200)
        result = game.dispatch(seq, at=target).wait(timeout=s(3))
        assert result.status == "completed" and result.start_at == target
        assert result.sent == 2 and now() >= target + seq.duration
        assert result.sent_at[0] >= target
        op = game.dispatch(seq, at=now() + s(5))
        assert op.cancel().status == "cancelled"
        assert game.status().input.pending_commands == 0
        with game.hold("B"):
            held = game.status().input.state
            assert held is not None and "B" in held.buttons
            game.stop()
        state = game.status().input
        assert state.pending_commands == 0 and state.state is not None and not state.state.buttons


def test_stop_reconciles_unpolled_requests(iota_port):
    seq = Timeline()
    seq.press("A")
    with Game(port=iota_port) as game:
        finished = game.dispatch(seq)
        game.wait_until(finished.ends_at)
        deadline = now() + s(2)
        while game.status().input.pending_commands:
            assert now() < deadline, "mock input did not drain"
            game.wait(ms(10))
        game.stop()
        result = finished.wait()
        assert result.status == "completed" and len(result.sent_at) == 2

        pending = game.dispatch(seq, at=now() + s(5))
        game.stop()
        result = pending.wait()
        assert result.status == "cancelled" and result.sent == 0


def test_stale_stop_does_not_release_current_hold(iota_port):
    with Game(port=iota_port) as game, game.hold("A"), httpx.Client(trust_env=False) as client:
        current = game.status().instance_id
        response = client.post(
            f"http://127.0.0.1:{iota_port}/api/v1/input/stop",
            json={"instance_id": current + "-old"},
        )
        assert response.status_code == 409
        assert response.json()["code"] == "instance_mismatch"
        state = game.status().input.state
        assert state is not None and "A" in state.buttons
        game.stop()
        state = game.status().input.state
        assert state is not None and not state.buttons
