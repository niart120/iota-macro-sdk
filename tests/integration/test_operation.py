import httpx
import pytest

from iota_macro import (
    Game,
    InputBusyError,
    InputExecutionError,
    InputReleaseError,
    IotaError,
    Timeline,
    TransportError,
    ms,
    s,
    us,
)


@pytest.fixture
def queued(device, clock):
    device.times = []

    def submit(body):
        device.cancelled_at = None
        device.start = body.get("start_us", clock.current.us)
        device.times = [device.start + c["offset_us"] for c in body["commands"]]
        return httpx.Response(
            200,
            json={
                "instance_id": device.status["instance_id"],
                "request_id": "id",
                "start_us": device.start,
            },
        )

    def stop(_):
        if device.times and device.cancelled_at is None and clock.current.us < device.times[-1]:
            device.cancelled_at = clock.current.us
            return httpx.Response(
                200, json={"instance_id": device.status["instance_id"], "cancelled": 1}
            )
        return httpx.Response(
            200, json={"instance_id": device.status["instance_id"], "cancelled": 0}
        )

    def poll(body):
        assert body["request_id"] == "id"
        if "wait_us" not in body:
            stop({})
        if device.cancelled_at is None:
            clock.current += us(
                min(body.get("wait_us", 0), max(0, device.times[-1] - clock.current.us))
            )
        cutoff = clock.current.us if device.cancelled_at is None else device.cancelled_at
        sent = [t for t in device.times if t <= cutoff]
        status = "completed" if sent == device.times else "pending" if not sent else "running"
        if device.cancelled_at is not None:
            status = "cancelled"
        return httpx.Response(
            200,
            json={
                "instance_id": device.status["instance_id"],
                "request_id": "id",
                "start_us": device.start,
                "sent_us": sent,
                "total": len(device.times),
                "sent": len(sent),
                "status": status,
                "reason": None,
            },
        )

    device.handlers.update(
        {"input/dispatch": submit, "input/poll": poll, "input/cancel": poll, "input/stop": stop}
    )
    device.seq = Timeline()
    device.seq.press("A")
    device.seq.wait(ms(900))
    return device


def paths(server):
    return [path for path, _ in server.calls]


def test_normal_exit(queued, clock):
    with Game() as g:
        start = clock.current + ms(100)
        op = g.dispatch(queued.seq, at=start)
        queued.seq.press("A")
        assert op.poll().status == "pending"
        assert op.duration == s(1)
        g.observe()
        g.status()
        with pytest.raises(InputBusyError):
            g.press("A")
        with pytest.raises(InputBusyError):
            g.dispatch(queued.seq)
        with pytest.raises(InputBusyError), g.hold():
            pass
    assert op.done() and op.wait().sent == 2
    assert clock.current == start + s(1)
    assert "input/stop" not in paths(queued)


def test_timeout_and_repoll(queued, clock):
    with Game() as g:
        op = g.dispatch(queued.seq)
        with pytest.raises(TimeoutError):
            op.wait(us(0))
        with pytest.raises(TimeoutError):
            op.wait(ms(50))
        assert op.poll().sent == 1
        with pytest.raises(TimeoutError):
            op.wait(ms(100))
        n = len(queued.calls)
        assert not op.done() and op.poll().status == "running"
        assert op.wait().status == "completed"
        assert clock.current == op.ends_at and len(queued.calls) == n


def test_cancel_wait(queued, clock):
    with Game() as g:
        op = g.dispatch(queued.seq)
        clock.advance(0.15)
        assert not op.done()
        assert op.cancel().status == "cancelled"
        assert op.done()
        assert "input/cancel" not in paths(queued)
        g.press("B")


def test_cancel_active(queued):
    with pytest.raises(InputReleaseError), Game() as g:
        op = g.dispatch(queued.seq)
        assert op.cancel().sent == 1
        assert op.wait().status == "cancelled"
    assert "input/stop" not in paths(queued)


def test_explicit_stop(queued):
    with Game() as g:
        op = g.dispatch(queued.seq)
        g.stop()
        assert op.done()
        assert op.wait().status == "cancelled"
        assert op.wait().sent_at == (op.start_at,)
        g.press("A")


def test_cancel_before_start(queued, clock):
    with Game() as g:
        op = g.dispatch(queued.seq, at=clock.current + s(5))
        assert op.cancel().sent == 0
        assert op.done()
        g.press("A")


def test_no_dispatch_in_hold(queued):
    with Game() as g, g.hold(), pytest.raises(InputBusyError):
        g.dispatch(queued.seq)


def test_restart(queued):
    with pytest.raises(InputReleaseError), Game() as g:
        op = g.dispatch(queued.seq)
        queued.status["instance_id"] = "changed"
        g.status()
        with pytest.raises(RuntimeError):
            op.poll()
        assert "input/stop" not in paths(queued)


def test_empty(queued, clock):
    with Game() as g:
        wait = Timeline()
        wait.wait(ms(100))
        op = g.dispatch(wait, at=clock.current + s(1))
        assert op.request_id is None
        assert op.poll().status == "pending"
        assert op.wait().total == 0
        assert clock.current == op.ends_at
        assert paths(queued) == ["status"]


@pytest.mark.parametrize("tail", [False, True])
def test_abort(queued, clock, tail):
    with pytest.raises(KeyboardInterrupt), Game() as g:
        op = g.dispatch(queued.seq)
        if tail:
            clock.advance(0.2)
            op.poll()
        raise KeyboardInterrupt
    assert ("input/stop" in paths(queued)) == (not tail)


def test_interrupt_finish(queued):
    def interrupt(_):
        raise KeyboardInterrupt

    queued.handlers["input/poll"] = interrupt
    with pytest.raises(KeyboardInterrupt), Game() as g:
        g.dispatch(queued.seq)
    assert paths(queued)[-2:] == ["input/stop", "input/poll"]


@pytest.fixture
def failed_request(queued):
    queued.handlers["input/poll"] = lambda _: httpx.Response(
        200,
        json={
            "request_id": "id",
            "instance_id": queued.status["instance_id"],
            "start_us": queued.start,
            "sent_us": [queued.start],
            "total": 2,
            "sent": 1,
            "reason": {"code": "write_failed", "detail": "test"},
            "status": "failed",
        },
    )
    return queued


def test_failure(failed_request):
    with pytest.raises(InputExecutionError), Game() as g:
        op = g.dispatch(failed_request.seq)
        assert op.poll().status == "failed"
        op.wait()
    assert paths(failed_request)[-1] == "input/stop"


def test_lost_dispatch(queued):
    def lost(_):
        raise httpx.ReadError("unknown")

    queued.handlers["input/dispatch"] = lost
    with pytest.raises(TransportError), Game() as g:
        g.dispatch(queued.seq)
    assert paths(queued) == ["status", "input/dispatch", "input/stop"]


def test_lost_poll_on_close(queued):
    def lost(_):
        raise httpx.ReadError("unknown")

    queued.handlers["input/poll"] = lost
    with pytest.raises(TransportError), Game() as game:
        game.dispatch(queued.seq)
    assert paths(queued)[-2:] == ["input/stop", "input/poll"]
    assert queued.client.is_closed


def missing(_):
    return httpx.Response(
        404,
        json={
            "status": 404,
            "code": "request_not_found",
            "type": "urn:iota:request_not_found",
            "title": "Request not found",
            "detail": "Unknown request",
        },
    )


@pytest.mark.parametrize("method", ["poll", "wait", "cancel"])
def test_old_operation_cannot_stop_new_server(queued, method):
    with pytest.raises(IotaError) as err, Game() as g:
        op = g.dispatch(queued.seq)
        queued.status["instance_id"] = "restarted"
        queued.handlers["input/poll"] = queued.handlers["input/cancel"] = missing
        getattr(op, method)()
    assert err.value.code == "instance_mismatch"
    assert "input/stop" not in paths(queued)
    with pytest.raises(RuntimeError):
        op.poll()


def test_restart_during_abort_preserves_original_exception(queued):
    with pytest.raises(KeyError) as err, Game() as g:
        op = g.dispatch(queued.seq)
        queued.status["instance_id"] = "restarted"
        raise KeyError("original")
    assert paths(queued) == ["status", "input/dispatch", "input/poll"]
    assert any("unconfirmed" in note for note in err.value.__notes__)
    with pytest.raises(RuntimeError):
        op.poll()


def test_stop_preserves_completed_result(queued):
    with Game() as g:
        op = g.dispatch(queued.seq)
        g.wait(s(2))
        g.stop()
        assert paths(queued)[-2:] == ["input/stop", "input/poll"]
    result = op.wait()
    assert result.status == "completed" and result.sent == 2
    assert result.sent_at == (op.start_at, op.start_at + ms(100))


def test_stop_during_unpolled_tail(queued):
    with Game() as g:
        op = g.dispatch(queued.seq)
        g.wait(ms(200))
        g.stop()
        result = op.wait()
        assert result.status == "cancelled" and result.sent == 2
        assert result.sent_at[-1] == op.start_at + ms(100)


def test_stop_with_missing_history_does_not_invent_result(queued):
    with Game() as g:
        op = g.dispatch(queued.seq)
        queued.handlers["input/poll"] = missing
        g.stop()
        with pytest.raises(RuntimeError):
            op.wait()
        g.press("B")
    assert paths(queued).count("input/stop") == 1


def test_delayed_completion_times_out_and_is_cached(queued, clock):
    poll = queued.handlers["input/poll"]

    def late(body):
        clock.advance(1.5)
        return poll(body)

    queued.handlers["input/poll"] = late
    with Game() as g:
        op = g.dispatch(queued.seq)
        with pytest.raises(TimeoutError):
            op.wait(timeout=ms(10))
        assert op.wait(timeout=us(0)).sent == 2
    assert paths(queued).count("input/poll") == 1


def test_deadline_limits_http_timeouts(queued, monkeypatch):
    with Game() as g:
        op = g.dispatch(queued.seq)

        def delayed(request, **kw):
            assert all(0 < v <= 0.01 for v in request.extensions["timeout"].values())
            raise httpx.ReadTimeout("no reply")

        with monkeypatch.context() as patch:
            patch.setattr(queued.client, "send", delayed)
            with pytest.raises(TimeoutError):
                op.wait(ms(10))
        assert op.wait().sent == 2


def test_interrupted_stop_invalidates_operation(queued):
    def interrupt(_):
        raise KeyboardInterrupt

    with Game() as g:
        op = g.dispatch(queued.seq)
        stop = queued.handlers["input/stop"]
        queued.handlers["input/stop"] = interrupt
        with pytest.raises(KeyboardInterrupt):
            g.stop()
        with pytest.raises(RuntimeError):
            op.poll()
        with pytest.raises(InputReleaseError):
            g.dispatch(queued.seq)
        queued.handlers["input/stop"] = stop
        g.stop()
        g.press("A")
    assert paths(queued).count("input/dispatch") == 1


def test_stop_local_wait_does_not_poll(queued):
    seq = Timeline()
    seq.wait(s(1))
    with Game() as g:
        op = g.dispatch(seq)
        g.stop()
        assert op.wait().status == "cancelled"
    assert paths(queued) == ["status", "input/stop"]


def test_stop_preserves_failed_request(failed_request):
    with Game() as g:
        op = g.dispatch(failed_request.seq)
        g.stop()
        with pytest.raises(InputExecutionError) as err:
            op.wait()
        assert err.value.result.sent_at == (op.start_at,)
        assert err.value.result.reason == "write_failed"
        g.press("A")


def test_late_wakeup_cannot_turn_timeout_into_success(queued, clock, monkeypatch):
    seq = Timeline()
    seq.wait(ms(20))
    monkeypatch.setattr(clock, "sleep", lambda _: clock.advance(0.025))
    with Game() as g:
        op = g.dispatch(seq)
        with pytest.raises(TimeoutError):
            op.wait(ms(10))
        assert op.wait(us(0)).status == "completed"


def test_timeout_budget_across_multiple_polls(queued):
    queued.status["limits"]["max_wait_us"] = 20_000
    with Game() as g:
        op = g.dispatch(queued.seq)
        with pytest.raises(TimeoutError):
            op.wait(ms(45))
        waits = [body["wait_us"] for path, body in queued.calls if path == "input/poll"]
        assert waits == [20_000, 20_000, 5_000]
        assert op.wait().status == "completed"


@pytest.mark.parametrize("sent", [0, 1])
@pytest.mark.parametrize("next_input", [False, True])
def test_stop_reports_unseen_failure(failed_request, sent, next_input):
    server = failed_request
    poll = server.handlers["input/poll"]

    def failed(body):
        data = poll(body).json()
        data.update(sent=sent, sent_us=data["sent_us"][:sent])
        return httpx.Response(200, json=data)

    server.handlers["input/poll"] = failed
    with pytest.raises(InputExecutionError) as err, Game() as game:
        game.dispatch(server.seq)
        game.stop()
        game.stop()
        if next_input:
            game.press("B")
            pytest.fail("unreported failure must prevent input")
    assert err.value.result.sent == sent
    assert "input/act" not in paths(server)
    assert paths(server).count("input/stop") == 2


@pytest.mark.parametrize("failure", [httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout])
@pytest.mark.parametrize("path", ["act", "dispatch"])
def test_unsent_input_can_be_retried_by_caller(queued, failure, path):
    def unsent(_):
        raise failure("unsent")

    queued.handlers["input/" + path] = unsent
    with Game() as game:
        with pytest.raises(TransportError):
            getattr(game, path)(queued.seq)
        assert paths(queued) == ["status", "input/" + path]
        with pytest.raises(TransportError):
            getattr(game, path)(queued.seq)
    assert paths(queued) == ["status", "input/" + path, "input/" + path]


@pytest.mark.parametrize("failure", [httpx.ReadError, httpx.WriteTimeout, KeyboardInterrupt])
@pytest.mark.parametrize("path", ["act", "dispatch"])
def test_stop_cannot_resolve_unknown_submission(queued, failure, path):
    def lost(_):
        raise failure("no receipt")

    queued.handlers["input/" + path] = lost
    with pytest.raises(InputReleaseError), Game() as game:
        with pytest.raises(KeyboardInterrupt if failure is KeyboardInterrupt else TransportError):
            getattr(game, path)(queued.seq)
        game.stop()
        with pytest.raises(InputReleaseError):
            game.press("B")
    assert paths(queued) == ["status", "input/" + path, "input/stop"]


@pytest.mark.parametrize("path", ["act", "dispatch", "poll", "cancel", "stop"])
@pytest.mark.parametrize("missing_id", [True, False])
def test_untrusted_instance_in_success(queued, path, missing_id):
    original = queued.handlers["input/" + path]

    def corrupt(body):
        data = original(body).json()
        if missing_id:
            del data["instance_id"]
        else:
            data["instance_id"] = "different"
        return httpx.Response(200, json=data)

    queued.handlers["input/" + path] = corrupt
    with pytest.raises(TransportError, match="instance ID"), Game() as game:
        if path in ("poll", "cancel"):
            getattr(game.dispatch(queued.seq), path)()
        elif path == "stop":
            game.stop()
        else:
            getattr(game, path)(queued.seq)
    assert paths(queued)[-1] == "input/" + path
    assert paths(queued).count("input/stop") == int(path == "stop")


def test_abort_cancel_races_press(queued, clock):
    cancel = queued.handlers["input/cancel"]

    def delayed(body):
        clock.advance(0.05)
        return cancel(body)

    queued.handlers["input/cancel"] = delayed
    with pytest.raises(ValueError), Game() as game:
        op = game.dispatch(queued.seq, at=clock.current + ms(50))
        raise ValueError
    assert paths(queued)[2:] == ["input/poll", "input/cancel", "input/stop"]
    assert op.wait().sent == 1


@pytest.mark.parametrize("touch", [False, True])
def test_abort_checks_last_replacement(queued, clock, touch):
    seq = Timeline()
    with seq.hold(touch=(0, 0) if touch else None, left_stick=(0, 0)):
        seq.press("A")
        seq.wait(ms(900))
    with pytest.raises(ValueError), Game() as game:
        game.dispatch(seq)
        clock.advance(0.2)
        raise ValueError
    assert paths(queued)[2:] == (
        ["input/poll", "input/stop", "input/poll"] if touch else ["input/poll", "input/cancel"]
    )


def test_restart_with_only_cached_tail(queued, clock):
    with Game() as game:
        op = game.dispatch(queued.seq)
        clock.advance(0.2)
        assert op.poll().sent == 2
        queued.status["instance_id"] = "new"
        game.status()
        with pytest.raises(InputBusyError):
            game.press("B")
        assert op.wait().status == "completed"
        game.press("B")
    assert paths(queued) == ["status", "input/dispatch", "input/poll", "status", "input/act"]
    assert queued.calls[-1][1]["instance_id"] == "new"


@pytest.mark.parametrize("confirm", ["poll", "cancel"])
def test_read_failed_after_stop_prevents_duplicate(failed_request, confirm):
    with Game() as game:
        op = game.dispatch(failed_request.seq)
        game.stop()
        assert getattr(op, confirm)().status == "failed"
        game.press("B")
    assert paths(failed_request).count("input/poll") == 1


def test_done_alone_does_not_report_failure_on_restart(failed_request):
    with pytest.raises(InputExecutionError) as err, Game() as game:
        op = game.dispatch(failed_request.seq)
        assert op.done()
        failed_request.status["instance_id"] = "new"
        game.status()
    assert any("unconfirmed" in n for n in err.value.__notes__)
    assert "input/stop" not in paths(failed_request)
    assert op.poll().status == "failed"


def test_accepted_progress_cannot_be_rewritten(queued, clock):
    with Game() as game:
        op = game.dispatch(queued.seq)
        assert op.poll().sent == 1
        clock.advance(0.2)
        poll = queued.handlers["input/poll"]

        def changed(body):
            data = poll(body).json()
            data["sent_us"][0] += 1
            return httpx.Response(200, json=data)

        queued.handlers["input/poll"] = changed
        with pytest.raises(TransportError, match="inconsistent input progress"):
            op.poll()
        queued.handlers["input/poll"] = poll
        assert op.wait().sent_at[0] == op.start_at


def test_failed_stop_does_not_revoke_cached_result(queued):
    def lost(_):
        raise httpx.ReadError("lost stop")

    with pytest.raises(TransportError), Game() as game:
        op = game.dispatch(queued.seq)
        result = op.wait()
        queued.handlers["input/stop"] = lost
        game.stop()
    assert op.wait() == result
    assert paths(queued)[-1] == "input/stop"
