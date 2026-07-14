# FlipFour bot

Implemented locally: immutable 5x5 rules engine, threat-aware iterative-deepening
alpha-beta search, GameArena SDK 0.5.3 adapter, tests, and seeded offline
self-play. Live practice and competitive play are not yet validated.

The engine follows the official rules: placement or movement, plus moves
orthogonally, cross moves diagonally, jumping is allowed, moved pieces flip,
there are no captures, and four consecutive pieces win. It does not invent a
repetition draw. Self-play's `offline_ply_limit` is only a bounded-run outcome.

From the repository root:

```powershell
# Tests
.\.venv\Scripts\python.exe -m unittest discover -s bots/flipfour/tests -v

# Small offline league: games-per-baseline-per-color seconds seed [max-plies]
.\.venv\Scripts\python.exe bots/flipfour/selfplay.py 1 0.01 17 60

# Practice and ranked entry points (make live calls; configure .env first)
.\.venv\Scripts\python.exe bots/flipfour/bot.py practice
.\.venv\Scripts\python.exe bots/flipfour/bot.py
```

Required environment names are `GAME_ARENA_BOT_ID_FLIPFOUR` and
`GAME_ARENA_API_KEY_FLIPFOUR`; practice also needs `ROOM_ID_FLIPFOUR` and
`GAME_SERVER_WS_FLIPFOUR`. Optional keys are
`SEARCH_TIME_BUDGET_FLIPFOUR` and `MATCHMAKER_URL_FLIPFOUR`.

Known live-validation risk: public examples omit the black-cross board symbol.
The parser provisionally uses `C` and safely falls back to a server-listed action
if it encounters an unknown symbol.
