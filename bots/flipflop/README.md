# Run 
For practice mode 3x3 or 5x5 (just change from 3x3 to 5x5) and change the ROOM_ID_3X3 or ROOM_ID_5X5 to play
```
python bot.py 3x3 practice
```

For ranked mode
```
python bot.py 5x5
```
For selfplay you can choose for example 
```
python selfplay.py 3 10 0.8 55
```
3 = 3x3 board  
10 = 10 games per session so 10x5 = 50 games  
0.8 = thinking time  
55 = RNG 

There are three simple bots that you can use for selfplay
- random bot 
- greedy bot 
- shallow-depth bot

# FlipFlop bot

This directory contains one shared Python engine and search bot for GameArena
FlipFlop 3x3 and 5x5. It uses deterministic iterative-deepening negamax,
alpha-beta pruning, an exact-history transposition table, and a hand-written
FlipFlop evaluator. It does not use MCTS, machine learning, or a neural model.

## Files

| File | Purpose |
| --- | --- |
| `engine.py` | Validated boards, coordinates, legal moves, captures, flips, goals, and exact rule-state helpers. |
| `search.py` | Terminal logic, repetition-safe TT, iterative deepening, evaluation, ordering, deadlines, and telemetry. |
| `bot.py` | SDK 0.5.3 adapter, configuration, legal-move intersection, observed/predicted history, and safe fallback. |
| `greedy.py` | Deterministic-with-seed one-ply baseline. |
| `selfplay.py` | Size-aware seeded offline league. |
| `HOW_THE_BOT_WORKS.md` | Detailed explanation of rules, search, evaluation, adapter safety, and logs. |
| `FIVE_BY_FIVE_ENGINE_PLAN.md` | Correctness contract, phased design, hypotheses, and acceptance criteria. |
| `tests/` | Rule, search, evaluation, adapter, configuration, replay, and self-play tests. |

## Core rules and state

The immutable board uses `a/b` for Black plus/cross, `x/y` for White
plus/cross, and `o` for empty. Plus slides orthogonally, cross diagonally, and
the moved piece flips once. Occupied ordinary squares block; an enemy can be
captured only on either goal.

Entering the opponent goal creates a threat. Every server-legal defensive move
remains legal, but only a goal recapture survives. If the piece remains through
the defender's turn, the attacker wins. Goal survival is checked before
immobilization. A player with no legal move loses. The third occurrence of the
same face-aware board is a draw.

Search keeps rule-legal moves separate from survival pruning. Its known-history
contract is root-inclusive: a supplied `Counter` includes the current board.
TT keys contain board, side to move, and the exact repetition context.

## Evaluation hypotheses

These are tested starting hypotheses, not strength claims:

| Feature | Weight |
| --- | ---: |
| Goal attack | 1200 |
| Goal defence | 400 |
| Independently movable piece | 140 |
| Destination, capped at three per piece | 35 |
| Useful post-flip-ready piece | 220 |
| Material piece | 50 |

Exact goal, repetition, and immobilization outcomes remain outside the
heuristic. See the plan and Phase 3 tests for score ablations and same-root
decision evidence.

## Configuration

The root `.env` is loaded with `override=False`; an existing runtime variable
always wins. Required keys are validated by name, and error messages never
include their values.

Competitive play requires the matching bot ID and API key. Practice also
requires the room ID and game-server WebSocket key:

```text
GAME_ARENA_BOT_ID_3X3       GAME_ARENA_BOT_ID_5X5
GAME_ARENA_API_KEY_3X3      GAME_ARENA_API_KEY_5X5
ROOM_ID_3X3                 ROOM_ID_5X5
GAME_SERVER_WS_3X3          GAME_SERVER_WS_5X5
```

`SEARCH_TIME_BUDGET` and `MATCHMAKER_URL` are optional. As of 2026-07-14, all
four required 5x5 keys above are missing or blank. No credential file was
changed.

## Commands

From the repository root:

```powershell
# Practice
.\.venv\Scripts\python.exe bots/flipflop/bot.py 3x3 practice
.\.venv\Scripts\python.exe bots/flipflop/bot.py 5x5 practice

# Competitive
.\.venv\Scripts\python.exe bots/flipflop/bot.py 3x3
.\.venv\Scripts\python.exe bots/flipflop/bot.py 5x5

# Tests and checks
.\.venv\Scripts\python.exe -m unittest discover -s bots/flipflop/tests -v
.\.venv\Scripts\python.exe bots/flipflop/engine.py
.\.venv\Scripts\python.exe bots/flipflop/search.py

# Offline league: size, games per baseline per colour, seconds/move, seed
.\.venv\Scripts\python.exe bots/flipflop/selfplay.py 5 1 0.01 17
```

The league runs full search against random, greedy, and depth-2 search as both
White and Black. It reports W/D/L by colour, average plies, completed depth,
nodes, TT hits, cutoffs, and elapsed time. The seed fixes random/greedy
tie-breaking. With a positive wall-clock search budget, machine timing can
change completed depth and telemetry between runs. Offline smoke results
establish legality and stability, not bot strength.

## SDK and live-history limitations

The adapter uses only verified SDK 0.5.3 fields: `board`, `current_turn`,
`my_side`, and `legal_moves`. The SDK exposes neither full history nor the
ranked turn timeout.

The verified async `on_game_start(state: GameStateLoop)` callback supplies the
actual initial board before `on_move`; the adapter resets per-game state,
records that board, and safely infers home rows there. It then counts observed
server boards and locally predicted boards after its own moves.

History dedup follows event semantics. Observed A, predicted B, then immediately
observed A is treated as a callback retry because one opponent move cannot undo
the bot's moved piece. A later A is counted again only after an intervening
distinct observed board. `on_game_start` resets history, so the same setup in a
new game is a fresh occurrence. This reconstructed sequence is still not a
complete authoritative server log. If orientation is ever ambiguous, the
adapter does not guess and uses the SDK's legal fallback without local search.

Server moves are compared against the engine's full rule-legal list. Search
alone applies survival pruning. The final submitted move must remain in the
server/local intersection, with an SDK-only fallback if no intersection exists.
No ranked-safety claim is possible until the actual server timeout is known.
