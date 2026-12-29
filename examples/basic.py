from iota_macro import Game, ms, s

with Game() as game:
    result = game.press("A", duration=ms(80))
    frame = game.observe(after=result.released_at, timeout=s(1))
    print(result.elapsed.ms, frame.bgr.shape, frame.captured_at)
