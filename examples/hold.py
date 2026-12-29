from iota_macro import Game, ms

with Game() as game, game.hold("B"), game.hold("RIGHT") as direction:
    game.press("A")
    direction.set("UP")
    game.wait(ms(200))
