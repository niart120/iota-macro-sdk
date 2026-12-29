import httpx
import pytest

from iota_macro import Game, IotaError, TransportError


def test_status(server):
    with Game(port=12000) as game:
        assert server.calls == [("status", {})]
        assert server.client.base_url.port == 12000
        target = game.status().input.target
        assert target is not None and target.device == "mock"
        server.status["instance_id"] = "next"
        server.status["future"] = 1
        server.status["input"].update(
            state=None, capabilities=None, target=None, status="disconnected"
        )
        st = game.status()
        assert st.instance_id == "next" and not st.input.connected and not st.video.connected
    game.close()
    assert game.closed and server.client.is_closed
    with pytest.raises(RuntimeError):
        game.status()


def test_no_devices(server):
    server.status["input"].update(state=None, capabilities=None, target=None, status="disconnected")
    with Game() as g:
        assert not g.status().input.connected


def test_init_failure(server):
    server.handlers["status"] = lambda _: httpx.Response(200, json={})
    with pytest.raises(TransportError):
        Game()
    assert server.client.is_closed


def test_problem(server):
    server.handlers["status"] = lambda _: httpx.Response(
        500,
        json={
            "code": "new",
            "title": "error",
            "type": "about:blank",
            "detail": "oops",
            "status": 500,
        },
    )
    with pytest.raises(IotaError) as e:
        Game()
    assert e.value.code == "new" and e.value.status == 500
