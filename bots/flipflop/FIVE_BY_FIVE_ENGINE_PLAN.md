# FlipFlop 5x5 engine specification

Status: implementation plan and correctness contract

This document defines what the 5x5 bot must do, what must be measured, and how
each change will be verified. Correctness and measured improvements come before
advanced chess-engine techniques.

## Objective

Build a reliable, time-bounded 5x5 FlipFlop bot around the existing Python
rules engine and iterative-deepening negamax search. It must preserve working
3x3 behavior, follow the official rules, model face and repetition state
correctly, avoid the raw-mobility trap, and always retain a legal move before
the deadline.

## Sources and allowed APIs

### Rules and strategy

- `C:\Users\natan\Downloads\FLIPFLOP_EN.pdf`
  - Page 1: materials and setup.
  - Page 2, left column: FlipFlop goal and play rules.
  - Page 2, right column is FlipFour and must not enter this engine.
- `FlipFlop_3x3_5x5_Game_and_Bot_Strategy (1).md`
  - Rules: section 2, "Official Game Rules".
  - Search and terminal design: sections 6-9.
  - Evaluation: sections 10-11.
  - 5x5 strategy: section 13.
  - Tests and roadmap: sections 17-18.

### Existing patterns to preserve

- Face-aware board symbols: `bots/flipflop/engine.py` constants `COLOR` and `MODE`.
- Size-aware coordinates: `engine.py` symbols `parse_label()` and `label()`.
- Home-row inference: `engine.py` symbol `infer_home_rows()`.
- Sliding and goal captures: `engine.py` symbol `legal_moves()`.
- Immutable apply-and-flip: `engine.py` symbols `apply_move()` and
  `apply_generated_move()`.
- Alpha-beta TT bounds: `search.py` symbols `TTEntry`, `negamax()`, and
  `best_move()`.
- Timeout-safe iterative deepening: `search.py` symbol `best_move()`.
- SDK/local move intersection: `bot.py` symbol `FlipFlopBot.on_move()`.
- Repetition history: `selfplay.py` symbol `play_game()` and `bot.py` symbols
  `_record_observed_board()` and `_record_sequence_board()`.

### Installed GameArena SDK 0.5.3

Only these verified interfaces will be used:

```python
Bot(bot_id: str, api_key: str)
Move(*, from_pos: str, to_pos: str, side: str | None = None,
     splitting: bool | None = None)
GameStateLoop(*, board: str, current_turn: PlayerSide,
              my_side: PlayerSide, legal_moves: list[PieceMovesInfo])
PieceMovesInfo(*, name: str, pos: str, valid_moves: list[str],
               splitting: bool | None = None)
start(bot: Bot, game_type: GameType, matchmaker_url: str = ...) -> None
start_practice(bot: Bot, room_id: str = "", game_server_ws: str = "") -> None
```

The SDK state does not expose the ranked timeout or full history. Search must
use a configured safety margin, and the adapter must maintain the history it
can reconstruct without inventing unavailable server fields.

## Authoritative 5x5 invariants

### Setup

- Five pieces per side fill their nearest baseline.
- Every piece starts plus-side up.
- Each baseline center is a goal occupied by its owner.
- White moves first.
- The standard initial White position has exactly 16 legal moves: three empty
  forward destinations for each piece, plus the center piece's long capture on
  the opponent goal.

### Movement, flip, and capture

- Plus slides orthogonally; cross slides diagonally.
- Moves travel at least one square through empty intermediate squares.
- Jumping and passing are illegal.
- The moved surviving piece flips exactly once after every move, including a
  capture. No other piece changes face.
- Only an enemy piece occupying either goal may be captured.
- The capturer lands on the occupied goal and the victim disappears.
- Occupied non-goal squares are uncapturable blockers.

### Goal timing

- Entering the opponent goal creates a threat, not an immediate win.
- On the defender's turn, every otherwise legal move remains rule-legal.
- Capturing the goal occupant prevents the win.
- A non-recapture is legal but loses when the defender's turn finishes.
- At the next node, if the side to move has its own piece on the opponent goal,
  that piece survived the opponent's turn and the side to move already won.
- Goal survival is checked before the surviving player's mobility.

Therefore the engine needs two concepts:

1. **Rule-legal moves**: every move the server may accept.
2. **Survival/search moves**: recaptures only when a goal threat exists, because
   every other legal move loses immediately.

The adapter compares server moves with rule-legal moves, never the pruned set.

### Immobilization and repetition

- Zero rule-legal moves is an exact loss, never a draw or heuristic penalty.
- Use `immobilization`, not chess `stalemate`.
- The third occurrence of the same board configuration is a draw.
- Colour and face are part of the board configuration; occurrences need not be
  consecutive.
- Repetition adjudication initially uses the immutable board tuple, following
  the PDF wording. Search and TT identity also include side to move.
- Search accepts known game history instead of resetting internally. Wiring the
  SDK adapter's reconstructed live history into that API is Phase 4 work.
- Repetition-dependent TT values cannot cross incompatible histories.

## Position and transposition design

The immutable board tuple remains canonical:

```text
a = black plus    b = black cross
x = white plus    y = white cross    o = empty
```

The face is already inside the board, so do not add a redundant flip field.
Goal status is derived from board, side to move, board size, and fixed home-row
mapping rather than duplicated as independent mutable state.

Search identity:

```text
(board, side_to_move)
```

Safe initial TT identity:

```text
(board, side_to_move, exact_repetition_context)
```

The first implementation uses an exact immutable history signature. It may
reduce TT hits, but it prevents cached draw/non-draw results from leaking across
different paths. Telemetry will determine whether a later incremental history
hash is justified. A persistent or cross-size TT would additionally need board
size, goal orientation, ageing, and memory limits.

## Search strategy

Keep the existing classical core:

```text
iterative deepening
  + negamax
  + alpha-beta pruning
  + transposition table
  + deadline checks
  + depth-zero legal fallback
```

### Terminal order

At every node:

1. Detect a survived-goal win for the side to move.
2. Detect a third repetition using game/path history.
3. Generate every rule-legal move.
4. If none exist, return an exact immobilization loss.
5. If the opponent occupies the friendly goal, find legal recaptures. Search
   only them when one exists because every alternative loses immediately.
6. If no recapture exists, retain a legal root fallback but score the position
   as a forced loss at the correct distance.
7. Only then apply the leaf evaluation.

### Distance-aware scores

Avoid root-ply-dependent TT values. Terminal nodes return fixed `+WIN` or
`-WIN`; after negating a child, move mate-like values one point toward zero:

```text
WIN -> WIN-1 -> WIN-2       faster win is larger
-WIN -> -WIN+1 -> -WIN+2    slower loss is larger
```

### Move ordering

Initial measured order:

1. survival recapture;
2. cached TT move;
3. move onto the opponent goal;
4. capture on either goal;
5. move whose flipped piece becomes goal-ready;
6. stable deterministic remainder.

Do not add PVS, aspiration windows, killer/history ordering, null-move pruning,
late-move reductions, or aggressive futility pruning until measurements justify
them.

## Evaluation and the mobility paradox

Exact goal outcomes, forced replies, repetition, and immobilization remain in
search. They are never approximated by heuristic weights.

Initial leaf features:

- current legal attacks on the opponent goal;
- current legal recaptures/defence of the friendly goal;
- current-face and useful post-move-flip readiness;
- independently movable pieces;
- capped destinations per movable piece;
- blocking/line access represented by actual reachable moves;
- material at a lower weight than goal access.

Raw move count is not monotonic value: ten redundant slider destinations can be
worse than one forcing move, passing is illegal, and moving flips a piece. The
current linear mobility difference will be replaced with meaningful mobility:

```text
movable-piece diversity
+ capped destinations per piece
+ goal-relevant moves
+ useful post-flip readiness
```

Weights are testable starting hypotheses, not proven facts. Each feature needs
an ablation or fixed-position test.

Phase 3 starts with these deliberately inspectable hypotheses:

```text
goal attack                 1200
goal defence                 400
independently movable piece  140
capped destination            35  (maximum 3 per piece)
useful post-flip-ready piece  220
material piece                50
```

Post-flip readiness means the piece's new face has the correct geometry and a
clear ray to an empty or legally capturable enemy-occupied opponent goal after
its source is vacated. A friendly goal occupant blocks readiness. It is a
structural ordering/evaluation signal, not an exact tactical result.

Every `EvalWeights` feature requires an automated exact score-level ablation.
Any feature claimed to affect a decision additionally requires same-root
choice or ranking evidence. A null decision effect must be reported honestly
and is not a failure. No isolated material decision effect is currently
claimed; material remains a low-weight score feature pending such evidence.

## Search telemetry

Add optional standard-library counters without printing per node:

```python
@dataclass(slots=True)
class SearchStats:
    nodes: int = 0
    leaves: int = 0
    beta_cutoffs: int = 0
    tt_probes: int = 0
    tt_hits: int = 0
    tt_cutoffs: int = 0
    tt_stores: int = 0
    repetition_draws: int = 0
    goal_extensions: int = 0
    max_ply: int = 0
```

Use `time.monotonic_ns()` for deadlines and `time.perf_counter_ns()` only at
the root for elapsed time. Use `cProfile` and `tracemalloc` offline only.

## Implementation phases

### Phase 1: Rule-state foundation

Implement:

- Board validation for square dimensions and known symbols.
- Helpers for goal occupant, survived-goal winner, current threat, and legal
  recaptures.
- Fully rule-legal `legal_moves()` plus clearly named survival selection.
- Goal status derived from board plus side to move.

Verify:

- 16-move 5x5 opening and A1-E5 coordinate round trips.
- Both faces, blockers, no jumping, both goal captures, one flip, victim removal.
- Threatened positions retain recaptures and unrelated moves in `legal_moves()`.
- Recapture survives; non-recapture wins only after the defender's turn.
- Goal survival is detected before mobility.

Guards:

- No FlipFour rules.
- No illegalization of losing non-recaptures.
- No redundant mutable face flag.
- No coordinate change without a 5x5 server replay.

### Phase 2: Search correctness and TT safety

Implement:

- A known-history input and root-history contract in search; live adapter
  reconstruction and wiring remain Phase 4.
- Exact repetition-context TT identity.
- Node-relative distance-aware win/loss scores.
- Tactical goal-reply selection, deterministic ordering, and `SearchStats`.
- Existing timeout fallback and completed-depth publication preserved.

Verify:

- Third historical occurrence draws.
- Same board/turn with different history cannot reuse an unsafe exact value.
- Different faces produce different keys.
- Short wins and long losses are preferred.
- Zero/tiny budgets return legal fallbacks.
- Alpha-beta equals reference unpruned negamax at small depths.

Guards:

- No root-ply-dependent cached scores.
- Search must accept and preserve caller-supplied history. Wiring reconstructed
  live history into the adapter remains a Phase 4 acceptance requirement; the
  complete bot must not rely on the compatibility default.
- No undocumented SDK fields or timeout parameters.

### Phase 3: 5x5 evaluation and ordering

Implement exposed evaluation features, face readiness, meaningful mobility,
capped redundant destinations, and measured goal/TT/face-ready ordering.

Verify:

- Useful face readiness beats a matched wrong-face position.
- More redundant raw moves do not automatically beat fewer forcing moves.
- Terminal outcomes dominate every heuristic score.
- Colour-swapped positions evaluate antisymmetrically where applicable.
- Every `EvalWeights` feature has an exact score-level ablation; decision claims
  have same-root choice/ranking evidence, while null decision effects are
  reported honestly and are not failures.

Guards:

- No hand-written weight presented as proven.
- No exact goal result double-counted in evaluation.
- No neural or Monte Carlo evaluator.

### Phase 4: Adapter and self-play

Implement:

- Exact `3x3`/`5x5` CLI validation and safe missing-key messages.
- Environment loading that does not unexpectedly overwrite runtime values.
- Observed and locally predicted position history, documenting SDK limits.
- Server comparison against all rule-legal moves and final intersection guard.
- Size-aware seeded self-play with random, greedy, shallow-search, and
  full-search baselines, alternating colours. The seed fixes RNG choices;
  positive wall-clock budgets may vary completed depth and telemetry.
- Policy-result legality checks and summary statistics.

Verify:

- Async SDK adapter tests open no sockets.
- Invalid mode/missing 5x5 config fails clearly without exposing secrets.
- 5x5 self-play uses the right setup and records repetition.
- Both colours play every baseline.
- Reports include results, plies, depth, nodes, TT hits, cutoffs, and time.

Guards:

- No live server in automated tests.
- No ranked-safety claim before its timeout is known.
- No fabricated 5x5 server replay.

### Phase 5: Final verification

- Run all tests with `.venv\Scripts\python.exe`.
- Run engine/search self-checks and compile all Python files.
- Run bounded 5x5 searches at 0, 10, 100, and 500 ms.
- Run a small seeded offline league as smoke evidence, not strength proof.
- Grep for stale 3x3-only assumptions, raw-mobility-only scoring, empty history
  resets, exposed secrets, obsolete paths, and invented SDK APIs.
- Review the final diff for accidental changes outside the declared scope.

## Explicit non-goals

- No MCTS, random rollout engine, neural evaluator, or 5x5 tablebase.
- No advanced chess pruning until metrics justify it.
- No persistent cross-game TT in this iteration.
- No claim that 5x5 is solved.
- No live credential changes, ranked deployment, or Graphify refresh.

## Acceptance criteria

The bot is ready for a human-vs-bot 5x5 practice test only when every rule
invariant has an automated test, all 3x3 regressions pass, bounded search always
returns a legal server-intersected move, repetition-sensitive TT and terminal
distance tests pass, mobility/face tests pass, secrets remain private, both
colours finish seeded offline smoke games, and unresolved server-only
ambiguities are documented instead of guessed.
