# FlipFour engine and bot strategy

Status: Phases 1-3 and the SDK adapter are implemented locally. The engine,
time-bounded alpha-beta search, evaluation, and bot adapter have offline smoke
coverage, but no live practice or competitive validation has been performed.

This document defines the recommended architecture, search strategy, evaluation,
SDK boundary, validation plan, and known uncertainties for a future GameArena
FlipFour bot.

## 1. Sources

The design is based on:

- The official `FLIPFLOP_EN.pdf` rulebook in `C:\Users\natan\Downloads`.
- The FlipFour wire-format notes in [`../../docs.md`](../../docs.md).
- Lessons from the implemented FlipFlop engine under `../flipflop/`.

The FlipFour rules must remain separate from FlipFlop. The games use the same
physical pieces, but their setup, movement, capture, win, and draw rules are
different.

## 2. Authoritative rules model

### Setup

- The game uses a 5x5 board.
- The board starts empty.
- White moves first.
- Each player owns four double-sided pieces.
- A piece may show either a plus face or a cross face.

### Turn actions

On a turn, a player chooses exactly one of these actions:

1. Place a piece from hand onto an empty square, choosing whether it enters
   plus-side-up or cross-side-up.
2. Move one of their existing board pieces to an empty square.

Players may move deployed pieces before all four pieces have been placed.
Passing is not allowed.

### Movement

- A plus-face piece moves orthogonally.
- A cross-face piece moves diagonally.
- A piece may move any distance along its permitted line.
- Pieces may jump over occupied squares.
- The destination must be empty.
- A moved piece flips exactly once after moving.
- A placed piece does not flip; the player chooses its initial face.

### Captures and material

FlipFour has no captures. Both players always retain four pieces split between
the board and hand. Material therefore has no strategic evaluation value.

### Win condition

The first player to place all four of their pieces in one orthogonal or diagonal
four-in-a-row wins. Piece faces do not matter for the winning line.

The current engine interpretation should use four consecutive cells. A 5x5
board has 28 such winning segments:

- 10 horizontal segments;
- 10 vertical segments;
- 8 diagonal segments.

This interpretation matches the official description and example, but it must
still be confirmed against a live GameArena terminal replay before competitive
use.

### Draws and cycles

The official FlipFour rules do not specify a threefold-repetition draw. The
FlipFlop repetition rule must not be copied into FlipFour.

Time-bounded search is naturally finite. It may detect repeated states on its
current search path to avoid wasting time, but that internal convention must
not be reported as an official draw unless GameArena confirms a draw rule.

## 3. Why FlipFour needs a separate engine

Reusing the current FlipFlop engine would create rule contamination:

| Concern | FlipFlop | FlipFour |
| --- | --- | --- |
| Initial board | Full baseline | Empty |
| Turn type | Move only | Place or move |
| Jumping | Forbidden | Allowed |
| Captures | Goal-only | None |
| Objective | Goal survival | Four-piece line |
| Repetition | Threefold draw | Not specified |
| Coordinates | Existing FlipFlop mapping | SDK notes specify top-left `A1` |

Generic ideas such as immutable state, deadlines, telemetry, and alpha-beta can
be reused conceptually. Rule generation, state encoding, terminal detection,
evaluation, and SDK move conversion should be implemented separately.

## 4. Efficient state representation

Use 25-bit integers rather than a tuple of 25 characters:

```text
white_occupied
black_occupied
plus_faces
side_to_move
```

For any occupied square:

- its colour comes from `white_occupied` or `black_occupied`;
- it is plus when its bit is set in `plus_faces`;
- otherwise it is cross.

Because there are no captures, hand counts are derived rather than stored:

```text
white_in_hand = 4 - popcount(white_occupied)
black_in_hand = 4 - popcount(black_occupied)
```

This prevents the board and hand counts from disagreeing.

### Precomputed data

Precompute once:

- 28 winning-segment bitmasks;
- orthogonal destination masks for every square;
- diagonal destination masks for every square;
- winning segments containing each square;
- all eight rotations and reflections of the 5x5 board.

Jumping makes movement generation simpler: intermediate occupancy is irrelevant.
The destination mask is only filtered by the current empty-square mask.

## 5. Actions

Use an immutable action type that distinguishes placement and movement:

```text
Action(from_pos, to_pos, side)
```

- Placement: `from_pos = "HAND"`, `side = "+"` or `"x"`.
- Movement: `from_pos` is a board coordinate and `side` is absent.

For a placement, generate two actions for every empty square: one for each face.
For a movement, generate destinations using the source piece's current face,
move it to an empty aligned square, and flip its face on the resulting board.

The initial board therefore has 50 server-legal actions:

```text
25 empty squares x 2 possible faces
```

## 6. Search architecture

The recommended first engine is:

- iterative-deepening negamax;
- alpha-beta pruning;
- a transposition table;
- symmetry canonicalization;
- exact immediate-win and forced-block detection;
- threat extensions;
- a monotonic deadline and legal fallback;
- search telemetry.

### Why alpha-beta before MCTS

FlipFour is deterministic, has complete information, and contains exact tactical
wins, blocks, and forks. Alpha-beta can prove those sequences directly. MCTS
would need enough rollouts and a strong rollout policy to avoid missing a forced
reply.

MCTS remains a useful later experiment if alpha-beta cannot search deeply enough
through the placement phase, but it should be compared against a correct
alpha-beta baseline rather than used first.

### Transposition key

Use:

```text
(canonical_white, canonical_black, canonical_plus_faces, side_to_move)
```

The hand counts are already implied by the occupancy masks. No FlipFlop-style
goal or repetition context belongs in this key.

### Symmetry reduction

Rotations and reflections preserve orthogonal lines, diagonal lines, faces, and
the win condition. Canonicalize each position across all eight board symmetries.

At the empty root, 50 legal placements collapse to roughly 12 distinct
position-and-face classes. Search may still retain the original server action
needed to submit the move, but symmetric child states should not be searched
repeatedly.

### Deadline behavior

Before timed search:

1. Generate the server/local legal intersection.
2. Select a deterministic legal fallback.
3. Check whether any action wins immediately.
4. Begin iterative deepening.

Only a fully completed depth may replace the published move. A timeout must
never return a partial, invalid, or non-server-listed action.

## 7. Tactical search logic

At every node:

1. Detect whether the previous action completed the mover's four-piece line.
2. Generate all placements and movements for the side to move.
3. Search immediate wins first.
4. Calculate the opponent's legal one-turn wins.
5. Prioritize actions that remove all immediate opponent wins.
6. Extend search through forced wins, forced blocks, and double-threat sequences.

A double threat is a position where the player will have at least two distinct
winning actions next turn and the opponent cannot stop both with one action.
This should be treated as a central tactical concept, not merely a small static
bonus.

## 8. Move ordering

Recommended order:

1. Immediate winning action.
2. Action that prevents every opponent immediate win.
3. Action that creates a double threat.
4. Transposition-table action.
5. Action creating an unblocked three-piece line.
6. Action occupying an intersection of several winning segments.
7. Action improving useful post-flip reachability.
8. History or killer heuristic.
9. Stable coordinate and face ordering.

Good move ordering is especially important during the initial 50-action
placement position.

## 9. Evaluation strategy

Evaluation should be computed from the side-to-move's perspective and remain
strictly below the exact terminal score band.

Recommended feature priority:

1. Number of legal winning actions available next turn.
2. Number of opponent winning actions available next turn.
3. Double threats and forced forks.
4. Unblocked winning segments containing three friendly pieces.
5. Unblocked winning segments containing two friendly pieces.
6. Pieces participating in multiple viable segments.
7. Flexibility retained in hand.
8. Face-dependent access to important empty line cells.
9. Meaningful mobility with a low weight.

### Open-line scoring

For each winning mask:

- a segment containing both colours is currently blocked;
- a segment containing only friendly pieces and empty cells is viable;
- higher friendly occupancy should grow non-linearly;
- an exact legal winning action is search logic, not just a heuristic score.

### Hand flexibility

An undeployed piece can be placed on any empty square with either face. This is
valuable tactical flexibility. However, all four pieces must be deployed to win,
so keeping pieces in hand indefinitely must not receive an unconditional bonus.

### Face reachability

Faces do not affect the line win directly, but they determine where a deployed
piece can move. Evaluation should measure whether a piece can reach a missing
square of a viable segment and remember that the piece flips after moving.

### Features not to copy from FlipFlop

- Material: always constant, so score it as zero.
- Goal attack and defence: FlipFour has no goal spaces.
- Goal-recapture extensions: irrelevant.
- Threefold-repetition score: not an official FlipFour result.

## 10. GameArena adapter

Use `GameType.FLIPFOUR`.

The adapter must distinguish two SDK legal-entry types:

```python
# Placement
Move(from_pos="HAND", to_pos=destination, side=piece.name)

# Board movement
Move(from_pos=piece.pos, to_pos=destination)
```

Rules for the adapter:

- Parse the actual server board at game start.
- Infer hand counts from board occupancy and cross-check them against available
  `HAND` entries.
- Preserve the legal entry's `name` exactly when sending a placement face.
- Compare local actions with server actions, including placement face.
- Search only the server/local intersection.
- Revalidate the final action before submission.
- Log discrepancies without exposing credentials.
- Add game-start, move, game-end, result, and timing telemetry.

The repository wire-format notes say FlipFour coordinates use top-left `A1`.
This must be tested through server replay rather than assumed from FlipFlop.

## 11. Recommended folder

```text
bots/flipfour/
|-- engine.py
|-- search.py
|-- bot.py
|-- selfplay.py
|-- README.md
|-- HOW_THE_BOT_WORKS.md
|-- FLIPFOUR_ENGINE_AND_BOT_STRATEGY.md
`-- tests/
```

Keep shared code minimal until a second implemented bot proves that an
abstraction is genuinely shared. Prematurely extracting a generic board-game
framework would increase risk without helping FlipFour correctness.

## 12. Implementation phases

### Phase 1: Rule engine

- Bitboard state and validation.
- Coordinate conversion.
- Placement generation for both faces.
- Jumping movement generation.
- Mandatory move flip.
- No-capture enforcement.
- Four-in-a-row terminal detection.
- Symmetry transforms.

### Phase 2: Correct search

- Unpruned reference negamax for small-depth comparison.
- Iterative-deepening alpha-beta.
- Exact terminal-distance scoring.
- Transposition table.
- Symmetry-canonical keys.
- Deadline and fallback behavior.
- Immediate-win and forced-block ordering.

### Phase 3: Evaluation

- Winning-action counts.
- Open-line features.
- Double-threat detection.
- Line-intersection value.
- Hand flexibility.
- Face reachability.
- Feature ablations and colour/symmetry tests.

### Phase 4: Adapter and self-play

- Verified SDK placement and movement constructors.
- Server/local action intersection.
- Random, line-greedy, shallow-search, and full-search policies.
- Both-colour leagues with multiple seeds.
- Persistent replay and result logging.

### Phase 5: Live validation

- Practice as White and Black.
- Verify top-left coordinate orientation.
- Verify placement face serialization.
- Verify the exact four-in-a-row terminal interpretation.
- Measure the real ranked deadline.
- Enter competitive matchmaking only after these pass.

## 13. Required tests

At minimum:

- Empty board has 50 placement actions.
- Every placement square supports both faces.
- Placed pieces retain the selected face.
- Plus pieces move only orthogonally.
- Cross pieces move only diagonally.
- Pieces can jump over occupied cells.
- Every movement destination is empty.
- A moved piece flips exactly once.
- A placement does not trigger a flip.
- Moving before all pieces are deployed is legal.
- All horizontal, vertical, and diagonal win masks are detected.
- Mixed faces still win when colours align.
- Three aligned pieces do not win.
- Symmetric positions have identical values.
- Alpha-beta matches an unpruned oracle at small depths.
- Zero-time search returns a server-listed legal action.
- Placement submission includes `side`; movement submission does not.

## 14. Open questions and risks

- Confirm through a live terminal replay that GameArena requires four consecutive
  cells rather than any four collinear cells with gaps.
- Confirm whether GameArena imposes a move-count draw or another cycle policy not
  stated in the official rules.
- Confirm every server board symbol, especially both Black and White faces.
- Confirm ranked timing before selecting the competitive search budget.
- Measure whether symmetry canonicalization costs less than the search it saves.
- Determine whether Black's second-player disadvantage is significant through
  both-colour self-play.

## 15. Acceptance criteria

The FlipFour bot is ready for competitive consideration only when:

- all engine rules agree with the official rulebook;
- local actions agree with captured server legal actions;
- alpha-beta agrees with an independent small-depth oracle;
- symmetry transformations preserve legal actions and scores;
- immediate wins and mandatory blocks are never missed;
- timeout paths always return a server-listed action;
- practice games pass as both colours;
- game-end results and timing are logged;
- the ranked search budget has a measured safety margin.
