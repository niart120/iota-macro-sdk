from iota_macro import Controller, Game, Timeline, ms


def combo(pad: Controller) -> None:
    with pad.hold("R"):
        pad.press("A", duration=ms(80))
        pad.wait(ms(40))
        pad.press("X", duration=ms(80))


if __name__ == "__main__":
    seq = Timeline()
    combo(seq)
    seq.wait(ms(300))
    with Game() as game:
        combo(game)
        with game.hold("B"):
            game.act(seq)
