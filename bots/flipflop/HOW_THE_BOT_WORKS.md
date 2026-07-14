# How the FlipFlop bot works

This document explains the bot implemented in this directory for both FlipFlop
3x3 and 5x5. It describes the rules model, state, search, evaluation, safety
checks, live adapter, and testing strategy.

The bot is a deterministic, time-bounded game-tree searcher. It uses iterative
deepening negamax with alpha-beta pruning and a history-safe transposition table.
It does **not** use Monte Carlo Tree Search, machine learning, or a neural
network.

## 1. High-level move pipeline

Every time GameArena asks the bot for a move, the following happens:

1. Parse and validate the board sent by the server.
2. Determine which colour is moving and infer the physical home rows.
3. Record the observed board for threefold-repetition tracking.
4. Generate every move allowed by the local rules engine.
5. Compare those moves with the legal moves supplied by GameArena.
6. Search only the intersection of the local and server move sets.
7. Use iterative deepening until the configured time budget expires or an exact
   forced result is found.
8. Validate the selected move against the intersection again.
9. If search fails, prefer a goal-saving recapture; otherwise use a stable legal
   fallback.
10. Record the predicted resulting board and submit the move through the SDK.

This separation is deliberate: the search decides which move is strong, while
the adapter ensures that the submitted move is safe and server-listed.

## 2. Board representation

The engine converts the server board into an immutable flat Python tuple. Each
cell includes both the piece colour and its current face:

| Symbol | Colour | Face |
| --- | --- | --- |
| `a` | Black | plus |
| `b` | Black | cross |
| `x` | White | plus |
| `y` | White | cross |
| `o` | Empty | — |

For example, the offline 5x5 starting position is:

```text
aaaaa/ooooo/ooooo/ooooo/xxxxx
```

The immutable tuple is important because it can safely be used in repetition
counters and transposition-table keys. The face is part of the position: a plus
piece and a cross piece on the same square are different states.

Server coordinates use columns `A` through `E` and ranks counted from the
bottom. Internally, rows are stored from top to bottom, so `label()` and
`parse_label()` perform the conversion at the engine boundary.

## 3. Rules implemented by the engine

### Movement and flipping

- A plus-face piece slides horizontally or vertically.
- A cross-face piece slides diagonally.
- Pieces cannot jump over occupied squares.
- The first occupied square stops a movement ray.
- After a legal move, the surviving piece flips exactly once.
- A plus becomes a cross, and a cross becomes a plus.

### Captures

A piece may capture an enemy only when the enemy occupies either goal square.
An occupied non-goal square is only a blocker. Capturing overwrites the enemy on
the goal, which removes it, and the moving piece then flips normally.

### Goals and survival timing

Each colour owns the middle square of its home row. Entering the opponent's goal
creates a goal threat.

The important distinction is:

- Other moves remain **rule-legal** during a goal threat.
- Only a move that captures the attacker on the defender's goal allows the
  defender to survive.

If the defender makes another legal move, the goal attacker remains. When the
attacker receives its next turn, the goal piece has survived the complete
defensive turn and the attacker has already won.

For this reason, the engine provides two different concepts:

- `legal_moves()` returns every move permitted by the rules, including losing
  non-recaptures.
- `legal_recaptures()` and `survival_moves()` select the replies that prevent an
  immediate survived-goal loss.

Search may prune losing non-recaptures, but the legal-move generator must never
pretend they are illegal. This keeps the local model consistent with GameArena.

### Immobilization and repetition

- A player with no rule-legal move loses.
- The third occurrence of the same face-aware board is a draw.

At the beginning of a search node, exact results are checked in this order:

1. A goal piece survived the opponent's turn.
2. The board occurred for the third time.
3. The side to move has no legal moves.
4. If none of those apply, continue searching or evaluate at the depth limit.

Goal survival comes first because a player that has already completed the goal
condition has won even if the resulting position would also be immobile.

## 4. State used by search

A search position is determined by:

- the immutable face-aware board;
- the side to move;
- the inferred mapping of colours to home rows;
- the exact board-occurrence history relevant to threefold repetition.

Goal threats are derived from the board and side to move. They are not stored as
a separate mutable `pending` flag. Some function signatures still accept
`pending` for compatibility, but the current engine intentionally ignores it.

## 5. Why the bot uses alpha-beta search

FlipFlop is deterministic, has complete information, and contains sharp forced
goal sequences. That makes alpha-beta search a better first engine than Monte
Carlo simulation:

- There is no randomness that needs sampling.
- A goal entry can force an exact recapture sequence.
- Terminal wins and losses can be calculated precisely.
- Alpha-beta can discard branches proven worse than an already found choice.
- Iterative deepening always retains the best move from the last completed
  depth.

MCTS could still be explored experimentally, but it would need many rollouts
and a strong rollout policy to recognize these short forced tactics reliably.
The current alpha-beta engine makes direct use of them.

## 6. Negamax and alpha-beta pruning

`negamax()` uses the fact that a position good for the current player is equally
bad for the opponent. Instead of maintaining separate maximizing and minimizing
functions, the engine searches the child from the opponent's perspective and
negates its value.

Alpha and beta describe the score window that can still affect the decision.
When a branch is already no better than a previously examined alternative, the
remaining moves in that branch are skipped. These are reported as beta cutoffs.

The public `best_move()` function searches depth 1, then 2, then 3, and so on.
Only a fully completed depth replaces the published result. If time expires in
the middle of a deeper iteration, the bot keeps the result from the last
completed iteration.

A legal fallback is chosen before the timed search begins. Therefore even a
zero or extremely small budget still returns a legal move.

## 7. Exact terminal and mate-distance scores

The exact win value is:

```text
WIN = 100000
```

The main meanings are:

| Value | Meaning |
| ---: | --- |
| `100000` | Exact win at the current node |
| `0` | Exact repetition draw, or a neutral heuristic |
| `-100000` | Exact loss at the current node |
| Near `100000` | Forced win, with distance encoded |
| Near `-100000` | Forced loss, with distance encoded |

One point is removed from a winning terminal score for every ply between the
current position and the win. This makes the bot prefer a faster win. For
losses, the adjustment makes it prefer the line that delays defeat.

Examples:

- `99998` means a forced win in approximately 2 plies.
- `99992` means a forced win in approximately 8 plies.
- `-99997` means a forced loss in approximately 3 plies.

All heuristic values are kept below the mate-score band, so a positional
advantage can never outweigh a proven win or loss.

## 8. Transposition table and repetition safety

Different move orders can reach the same position. The transposition table
stores previously searched results so those positions do not always need to be
searched again.

Each entry stores:

- searched depth;
- value;
- whether the value is exact, a lower bound, or an upper bound;
- best move found for move ordering.

A normal board-game transposition key often contains only the board and side to
move. That is unsafe here because the same board can be a first occurrence in
one line and a third-occurrence draw in another.

The key therefore contains:

```text
(board, side_to_move, exact_repetition_context)
```

The board already contains each piece's face. Including the exact repetition
context costs some speed, but prevents the table from incorrectly reusing a
non-draw result in a draw position, or the reverse.

## 9. Goal-threat search logic

When no goal threat exists, search considers the full rule-legal move list.

When an enemy occupies the current player's goal:

1. Search calculates the legal recaptures from the full rule-legal list.
2. If at least one recapture exists, only those survival moves are searched.
3. If none exists, the position is an unavoidable loss after one legal move.
4. The engine still returns a rule-legal fallback because the server still
   expects a move.

Forced goal replies are searched even when the nominal depth limit has been
reached. This small extension prevents the evaluator from stopping halfway
through an immediately forced goal exchange.

## 10. Positional evaluation for 5x5

When search cannot reach an exact terminal result before the depth or time
limit, it evaluates the position using the following feature difference:

```text
score = my_features - opponent_features
```

The current starting weights are:

| Feature | Weight | Purpose |
| --- | ---: | --- |
| Goal attacks | 1200 | Reward legal access to the opponent's goal |
| Goal defences | 400 | Reward legal access to the bot's own goal |
| Movable pieces | 140 | Avoid positions where only one piece can act |
| Capped destinations | 35 | Reward useful movement without overvaluing long rays |
| Post-flip-ready pieces | 220 | Reward a move whose new face has a clear future goal ray |
| Material | 50 | Slightly prefer keeping more pieces |

The evaluation is always calculated from the current side's perspective.

### The mobility paradox

Raw move count can be misleading in FlipFlop. One piece with a long empty ray
may have many destinations, but those destinations can lead to nearly the same
strategic result. Meanwhile, several independently movable pieces provide more
real choices and make immobilization less likely.

The evaluator handles this by:

- counting independently movable pieces;
- counting at most three destinations per piece;
- separately rewarding direct goal access;
- separately rewarding useful movement after the mandatory flip.

This prevents a single long-range piece from appearing overwhelmingly strong
just because it can stop on many equivalent empty squares.

### Post-flip readiness

Every move changes the piece's movement type. The evaluator therefore inspects
the piece **after** the proposed flip.

A move receives readiness credit when the new face would have a clear rook-like
or bishop-like ray toward the opponent's goal on a future turn. Immediate goal
entries are already counted as goal attacks and are not counted twice.

### Why material has a low weight

Captures happen only on goals, and the game is won through goal survival or
immobilization rather than by removing every enemy piece. Material matters, but
goal access, defence, face alignment, and meaningful mobility are usually more
important.

These weights are tested hypotheses, not proof that the bot is optimally tuned.
They should be changed only after larger controlled self-play experiments.

## 11. Move ordering

Move ordering does not change the mathematically correct result at a completed
depth. It changes how quickly alpha-beta discovers strong lines and therefore
how much can be searched before the deadline.

Moves are ordered approximately as follows:

1. Required survival recapture during a goal threat.
2. Best move stored in the transposition table.
3. Move to the opponent's goal.
4. Capture on a goal.
5. Move that creates useful post-flip readiness.
6. Stable coordinate order as a deterministic tie-break.

## 12. Live GameArena adapter safety

The adapter receives the actual board and server-supplied legal moves through
GameArena SDK 0.5.3.

### Orientation

The bot infers home rows from the first board when the two extreme rows identify
the two colours unambiguously. It never blindly hardcodes live orientation. If
orientation cannot be determined safely, local search is skipped and a
server-supplied legal fallback is used.

### Server/local move intersection

The adapter compares:

- the full legal list from the local rules engine; and
- the legal list supplied by GameArena.

Normal search receives only moves present in both lists. A disagreement prints:

```text
[FlipFlopBot] rules mismatch ...
```

The searched move is validated against the intersection a second time before
submission. If the search raises an exception or returns an invalid result, the
fallback first looks for a survival recapture among the valid candidates.

### Repetition history

The SDK does not provide a complete authoritative game history. The adapter
reconstructs the history by recording:

- the initial board from `on_game_start()`;
- each distinct board observed in `on_move()`;
- the board predicted after the bot's submitted move.

It also avoids double-counting an immediate callback retry. This is the best
available history model with the verified SDK, but a future SDK that exposes the
complete server history should replace it.

## 13. Understanding the live log

A typical line is:

```text
[FlipFlopBot] black: Move(frm='E3', to='D4') value=99992 depth=7 nodes=8420 tt_hits=1319
```

| Field | Meaning |
| --- | --- |
| `black` | Side for which the search was performed |
| `E3` to `D4` | Submitted server-coordinate move |
| `value=99992` | Forced win in about eight plies from that position |
| `depth=7` | Last fully completed nominal search depth |
| `nodes=8420` | Nodes examined during that call |
| `tt_hits=1319` | Useful positions found in the transposition table |

The completed depth is not always the full tactical distance because goal
reply extensions can search forced sequences beyond the nominal depth.

In the first observed live 5x5 Black practice game on 2026-07-14, the server
accepted every submitted move and printed no rules-mismatch warning. The score
progressed from `99992` to `99994`, `99996`, and `99998`, which is internally
consistent with a forced win becoming two plies closer after each complete turn
pair. This is encouraging live evidence, but one game is not enough to measure
playing strength.

## 14. Self-play and baselines

`selfplay.py` can run the full search bot against:

- random legal play;
- a one-ply greedy goal-access policy;
- shallow depth-2 search.

The full bot plays as both White and Black. The report includes wins, draws,
losses, average game length, completed depth, nodes, transposition hits,
cutoffs, and elapsed time.

The random seed fixes random and greedy tie-breaking. A positive wall-clock
search budget can still produce slightly different completed depths and
telemetry depending on machine timing.

Example:

```powershell
python selfplay.py 5 1 0.01 17
```

The arguments are board size, games per baseline per colour, seconds per move,
and random seed.

## 15. Correctness protection

The automated suite covers:

- board and coordinate validation;
- plus/cross movement and mandatory flipping;
- goal-only captures and blockers;
- exact goal-survival timing;
- legal non-recaptures versus survival recaptures;
- immobilization and threefold repetition;
- face-aware, history-safe transposition keys;
- alpha-beta results against an unpruned reference search;
- mate-distance scoring;
- deadline fallback and incomplete-iteration handling;
- evaluation symmetry and feature ablations;
- server/local move intersection and adapter fallbacks;
- offline replay and self-play adjudication.

Run the complete suite from the repository root with:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s bots\flipflop\tests -v
```

At the time this document was written, all 67 tests passed.

## 16. File responsibilities

| File | Responsibility |
| --- | --- |
| `engine.py` | Board representation, coordinates, rules, flips, captures, goals, and terminal helpers |
| `search.py` | Negamax, alpha-beta, iterative deepening, TT, repetition, evaluation, ordering, and telemetry |
| `bot.py` | GameArena configuration, callbacks, history reconstruction, move intersection, fallback, and submission |
| `greedy.py` | Simple one-ply comparison opponent |
| `selfplay.py` | Offline games, policies, league results, and telemetry aggregation |
| `tests/` | Rule, search, evaluation, adapter, replay, and self-play regression tests |
| `FIVE_BY_FIVE_ENGINE_PLAN.md` | Original correctness contract and phased implementation plan |

## 17. Current limitations

- The evaluation weights have not been tuned using a statistically meaningful
  tournament.
- The SDK does not expose the official ranked turn deadline.
- Repetition history is reconstructed because the SDK does not expose the full
  authoritative move history.
- One successful live Black practice game validates important plumbing, but it
  does not establish win rate or ranked strength.
- Live play as White and more varied opponent strategies still need testing.
- There is no neural evaluation, opening book, endgame tablebase, or persistent
  transposition table between games.

The next useful evidence is a set of live games as both colours, followed by
larger fixed-condition self-play experiments. Evaluation changes should be
measured through ablation—changing one feature at a time—rather than based only
on intuition.
