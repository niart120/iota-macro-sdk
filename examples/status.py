from iota_macro import Game

with Game() as game:
    status = game.status()
    print(status.version, status.input.status, status.video.status)
