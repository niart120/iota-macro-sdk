import pytest

from iota_macro import Game, Timeline, ms, s


def test_act(device, clock):
    seq = Timeline()
    seq.press("A")
    seq.wait(ms(900))
    with Game() as g, g.hold("B"):
        target = clock.current + s(1)
        result = g.act(seq, at=target)
        assert clock.current == result.ends_at == target + s(1)
        assert [row["replace"] for row in device.calls[-1][1]["commands"]] == [
            {"buttons": ["A", "B"]},
            {"buttons": ["B"]},
        ]


def test_no_input(device, clock):
    seq = Timeline()
    with Game() as g:
        start = clock.current
        assert g.act(seq).sent == 0
        seq.wait(ms(500))
        assert g.act(seq, at=start + s(2)).request_id is None
        assert clock.current == start + ms(2500)
        assert len(device.calls) == 1


def test_reject_whole(device):
    seq = Timeline()
    seq.press("A")
    seq.press("UP")
    with Game() as g:
        with g.hold("DOWN"):
            with pytest.raises(ValueError):
                g.act(seq)
            assert len(device.calls) == 2
        device.status["limits"]["max_commands"] = 3
        g.status()
        with pytest.raises(ValueError):
            g.act(seq)
        assert device.calls[-1][0] == "status"


def test_combo(device):
    def combo(pad):
        with pad.hold("R"):
            pad.press("A")
            pad.wait(ms(50))
            pad.press("B")

    seq = Timeline()
    combo(seq)
    with Game() as g:
        combo(g)
        g.act(seq)
    *first, last = [body for path, body in device.calls if path == "input/act"]
    assert [r["replace"] for b in first for r in b["commands"]] == [
        r["replace"] for r in last["commands"]
    ]
