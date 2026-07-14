# How the FlipFour bot works

`engine.py` is the rule authority. A frozen state stores white occupancy, black
occupancy, plus faces, and the turn in 25-bit integers. Hand counts are derived.
It generates both `HAND` faces and all jumping board moves, flips only moved
pieces, detects the 28 consecutive four-cell lines, and precomputes all eight
board symmetries.

`search.py` uses iterative-deepening negamax with alpha-beta pruning and a
symmetry-canonical transposition table. It publishes a legal fallback before
timed work, checks exact wins and forced blocks, extends tactical leaves, and
prefers faster wins. Evaluation uses immediate threats, open lines,
intersections, hand flexibility, face reachability, and low-weight mobility. It
has no FlipFlop goal, material, capture, history, or repetition scoring.

`bot.py` parses the server board and intersects locally generated actions with
the full SDK legal list. Placement identity includes its face. `HAND` moves copy
`PieceMovesInfo.name` into `Move.side`; board moves omit `side`. Parse, search,
and validation failures return an exact server-listed fallback and never log
credentials.

`selfplay.py` pits the full search against seeded random, one-ply line/threat
greedy, and depth-capped shallow alpha-beta as both White and Black. Every policy
result is checked against the engine legal list. Reports include results, plies,
depth, nodes, transposition hits, cutoffs, extensions, and elapsed time. The
optional maximum ply count bounds offline experiments only; it is not an
official draw declaration. `run_random_fuzz()` provides simple seeded random
transition fuzzing, not MCTS.
