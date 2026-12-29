from iota_macro import Game, Timeline, ms, now, s

seq = Timeline()
seq.press("A", duration=ms(80))
seq.wait(ms(300))
with Game() as game:
    op = game.dispatch(seq, at=now() + ms(100))
    frame = game.observe(after=op.start_at, timeout=s(1))
    print(frame.captured_at, op.wait().status)
