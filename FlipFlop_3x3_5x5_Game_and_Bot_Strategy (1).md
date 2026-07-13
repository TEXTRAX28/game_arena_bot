# FlipFlop 3×3 and 5×5 — Complete Game Explanation and Strong Bot Strategy

## 1. Scope

This document focuses on **FlipFlop**, designed by **Masahiro Nakajima**, in its **3×3** and **5×5** forms. It does **not** design a bot for FlipFour, although FlipFour is discussed briefly because it uses the same physical pieces and board and helps clarify which rules belong to which game.

The most important correction is this:

> The goal spaces are the middle squares of the two starting rows, and those spaces are already occupied by the middle starting pieces.

So the initial positions are:

### 3×3

```text
White side

W   W(g)   W
.    .     .
B   B(g)   B

Black side
```

### 5×5

```text
White side

W   W   W(g)   W   W
.   .    .     .   .
.   .    .     .   .
.   .    .     .   .
B   B   B(g)   B   B

Black side
```

`(g)` marks a goal space. The piece on it is a normal piece; the square is special.

---

## 2. Official Game Rules

### 2.1 Players and setup

- FlipFlop is a two-player, deterministic, perfect-information abstract strategy game.
- White moves first.
- In **3×3**, each player begins with **3 pieces**.
- In **5×5**, each player begins with **5 pieces**.
- Every piece begins with the **+ side facing up**.
- Each player's pieces occupy the entire baseline nearest that player.
- The middle square of each baseline is a **goal space**, so the middle starting piece begins on a goal.

### 2.2 Piece movement

Each piece has two movement faces:

- `+` moves orthogonally like a rook: horizontally or vertically.
- `×` moves diagonally like a bishop.
- A piece may travel any distance along a legal line through empty squares.
- Pieces may **not jump** over friendly or enemy pieces.
- A non-goal occupied square is therefore a blocker.

### 2.3 Mandatory flipping

After a piece moves, it must be flipped:

```text
+  →  ×
×  →  +
```

This means a piece does not keep the same movement type from one move to the next. A move changes both:

1. the piece's location;
2. the piece's movement mode for its next turn.

This is the central strategic mechanic of FlipFlop.

### 2.4 Captures

Captures are highly restricted:

- A piece may be captured **only while it is standing on either goal space**.
- The capturing piece must legally move onto that occupied goal space.
- The captured piece is removed from the board.
- A piece on any non-goal square cannot be captured.
- Because jumping is forbidden, a piece on a non-goal square blocks the line behind it.

This creates two tactical hotspots: the two goal spaces.

### 2.5 Win conditions

You win in either of these ways:

1. **Goal survival:** one of your pieces is on the opponent-side goal at the end of the opponent's next turn. In practical terms, moving onto the opponent's goal creates an immediate one-turn threat: the opponent must capture that piece on the very next move, otherwise the game ends.
2. **No legal moves:** your opponent has no legal move.

### 2.6 Draw condition

The official rules state that the game is a draw if the same board configuration occurs three times.

For a bot, the repeated-position key should include at least:

- every piece location;
- every piece colour;
- every piece face (`+` or `×`);
- side to move.

The side to move matters because the same arrangement with a different player to move is not strategically identical.

---

## 3. FlipFlop Is Not FlipFour

FlipFour uses the same pieces and 5×5 board, but it is a different game.

In FlipFour:

- the board starts empty;
- each player has four pieces;
- pieces may be placed or moved;
- newly placed pieces may start on either face;
- pieces may jump over other pieces;
- the goal is four pieces in a row.

Those rules must **not** be copied into the FlipFlop engine.

For FlipFlop:

- all pieces begin on the board;
- all begin `+` side up;
- jumping is forbidden;
- captures exist only on the two goal spaces;
- victory is based on surviving on the opponent goal or immobilizing the opponent.

---

## 4. What Makes FlipFlop Strategically Different

FlipFlop should not be evaluated like chess.

In chess, material, king safety, pawn structure, and control of many squares all matter. In FlipFlop, most pieces are completely immune from capture while away from the goals. The game is therefore organized around:

- access to the two goals;
- whether a goal occupant can be captured;
- whether a capture can be answered by a recapture;
- whose move comes first;
- whether a piece will have the correct face at the correct time;
- whether blockers prevent a route;
- whether a player can force the opponent to run out of legal moves.

The correct mental model is not simply "who has more attackers?" It is:

> Who can create, answer, and survive the next goal threat at the correct tempo?

---

## 5. The Existing Attacker-Count Idea

A useful starting heuristic is:

> Count how many pieces can currently reach a goal.

That is valuable because goal access is central to the game. However, raw attacker count is not enough.

Two positions can both have:

```text
My attackers:       2
Opponent attackers: 2
```

but be completely different because:

- one side moves first;
- one attacker is blocked;
- one attacker has the wrong face;
- one side can recapture after a goal capture;
- one side's goal occupant is already under threat;
- one side has a forced sequence two or three plies deeper.

Therefore, attacker count should be a feature inside a search engine, not a hard rule such as:

```text
if my_attackers >= opponent_attackers:
    always attack
```

---

## 6. Best Overall Bot Architecture

For this game, the strongest practical architecture is likely a **Stockfish-inspired classical search engine with a FlipFlop-specific evaluation function**.

```text
Current position
      ↓
Generate legal moves
      ↓
Order promising moves first
      ↓
Iterative-deepening alpha-beta / PVS
      ↓
Transposition table
      ↓
Exact terminal detection
      ↓
FlipFlop-specific evaluation at leaf nodes
      ↓
Return the best move found before the deadline
```

### Why not start with a neural network?

A neural network is not automatically stronger.

FlipFlop has:

- a small board;
- few pieces;
- deterministic rules;
- perfect information;
- no hidden information;
- likely modest branching compared with Go.

Those properties strongly favour exact search. A neural network becomes attractive later as a learned evaluator, especially for 5×5, but it should not replace a solid search foundation.

---

## 7. Search Components

### 7.1 Iterative deepening

Search depth 1, then 2, then 3, and continue until time expires.

```text
Depth 1
Depth 2
Depth 3
...
```

Benefits:

- always has a legal best move available;
- improves move ordering for deeper searches;
- works naturally with a strict turn timer.

### 7.2 Alpha-beta search

Use negamax alpha-beta for a simple implementation.

Alpha-beta eliminates branches that cannot change the final choice. With good move ordering, it can search far deeper than plain minimax.

### 7.3 Principal Variation Search

After the basic alpha-beta engine is correct, upgrade to Principal Variation Search (PVS). The first move is searched with a full window; later moves are tested with narrow windows and re-searched only when necessary.

### 7.4 Transposition table

Many move sequences may reach the same state. Cache previously searched positions.

Each entry should ideally store:

- position hash;
- searched depth;
- score;
- bound type: exact, lower, or upper;
- best move;
- generation/age.

### 7.5 Zobrist hashing

The hash must encode:

- square;
- piece colour;
- face (`+` or `×`);
- side to move.

Because captures remove pieces, an off-board/removed state must also be represented consistently.

### 7.6 Repetition handling

Track the current search path and game history. If the same complete configuration occurs for the third time, score it as a draw.

### 7.7 Time management

The bot should use most, but not all, of the allowed time.

A safe structure:

```text
hard deadline = server deadline - safety margin
soft deadline = earlier point where a completed depth may be accepted
```

Never lose by timeout while calculating a slightly better move.

---

## 8. Move Ordering

Good move ordering is one of the largest sources of alpha-beta speed.

Recommended order:

1. immediate winning moves;
2. forced defensive captures on a goal;
3. moves onto the opponent goal;
4. transposition-table move;
5. moves creating an unavoidable next-turn goal threat;
6. moves that add a legal recapturer/defender;
7. moves that remove an opponent attacker;
8. killer moves;
9. history-heuristic moves;
10. remaining moves.

The exact order should be tested empirically.

---

## 9. Terminal and Tactical Logic

Before calling any heuristic evaluation, detect exact outcomes.

### 9.1 Immediate win

Return a very large positive score if:

- the opponent has no legal moves; or
- a friendly piece has survived on the opponent goal through the opponent's reply turn.

### 9.2 Immediate loss

Return a very large negative score if:

- there is an opponent goal occupant that must be captured now and no legal capture exists; or
- the current player has no legal moves.

### 9.3 Mate-distance preference

Prefer faster wins and slower losses.

For example:

```text
WIN_SCORE - ply
LOSS_SCORE + ply
```

This causes the engine to choose the shortest forced win and postpone unavoidable defeat.

---

## 10. FlipFlop-Specific Evaluation Function

The evaluation should be from the current player's perspective:

```text
score = my_position_value - opponent_position_value
```

Do not begin with dozens of weak features. Start with a small set that is clearly connected to the rules.

### Tier S — Most important

#### 10.1 Goal threat status

Evaluate whether a piece is currently on the opponent goal and whether the opponent can answer.

Examples:

```text
Unanswerable goal occupation     extremely positive
Goal occupation with one reply   positive but tactical
Opponent unanswerable occupation extremely negative
```

Search should usually resolve this exactly rather than heuristically.

#### 10.2 Legal goal attackers

Count pieces that can legally move onto each goal **right now**.

This must account for:

- current face;
- exact line geometry;
- blocking pieces;
- ownership of the goal occupant;
- movement legality.

Use separate counts for:

- attackers on the opponent goal;
- defenders/recapturers on your own goal.

#### 10.3 Recapture balance

A capture sequence matters more than a static count.

Conceptually:

```text
I capture on goal
→ opponent recaptures
→ I recapture
→ opponent replies
```

Search handles the exact sequence. The evaluator can still estimate local recapture depth when the horizon is reached.

#### 10.4 Tempo

A threat that exists one move earlier is often decisive.

Evaluate:

- who moves next;
- whether the next player can create a goal threat;
- whether the defending side has exactly one forced reply;
- whether a move creates a double-purpose threat.

### Tier A — Strong positional features

#### 10.5 Goal-anchor safety

The starting middle piece occupies a goal and acts as an anchor.

Evaluate:

- is the anchor currently attacked?
- how many legal recapturers support it?
- if it moves, is the goal left exposed?
- can another piece replace or cover it?
- does moving the anchor create a stronger forcing threat?

The central starting piece is not inherently more valuable because of identity; it is valuable because of its current strategic role.

#### 10.6 Goal replacement and defensive coverage

Reward positions where a goal remains protected even after its occupant moves.

Possible measures:

- number of pieces that can reach the friendly goal now;
- number that can do so after one preparatory move;
- whether the access lines are blocked;
- whether the defender would arrive on the correct face.

#### 10.7 Face readiness

A piece's current face is part of the position.

A useful evaluator asks:

- can the piece attack a goal on its current face?
- after one move and flip, will it have a useful route?
- is the piece trapped in a face/location combination with few options?

A move may be good mainly because it flips the piece into the correct future mode.

#### 10.8 Mobility

Use:

```text
my_legal_moves - opponent_legal_moves
```

But do not over-weight it. Ten irrelevant moves can be worse than one forced winning move.

Mobility matters especially because no legal moves is a loss condition.

#### 10.9 Blocking and line denial

Since pieces cannot jump, blockers are strategically powerful.

Reward moves that:

- cut off an opponent's only route to a goal;
- restrict a high-value piece;
- reduce opponent mobility without damaging your own;
- create a forced corridor.

Penalize self-blocking when your own pieces obstruct essential routes.

### Tier B — Useful secondary features

#### 10.10 Distance-to-goal with face awareness

Ordinary Manhattan or diagonal distance is not enough because the movement face alternates.

Estimate a **minimum-move distance** to a goal under actual movement rules, including required flips and blockers.

A piece that is geometrically close but on the wrong face may be farther away in move count than a more distant piece.

#### 10.11 Goal influence map

For every piece, estimate:

| Piece | Friendly goal | Opponent goal |
|---|---:|---:|
| A | 1 move | 3 moves |
| B | 2 moves | 1 move |
| C | unreachable now | 2 moves |

Aggregate this into offensive and defensive pressure.

The estimate should not pretend to be exact when other pieces can move and block. It is a heuristic guide for leaf evaluation and move ordering.

#### 10.12 Coordination

Reward useful chains such as:

```text
attacker → recapturer → next attacker
```

A group of pieces that can maintain repeated goal pressure is more valuable than isolated pieces with the same raw mobility.

#### 10.13 Piece count

Material matters because captured pieces permanently disappear, but it is not automatically the top feature.

A side with fewer pieces may still have a forced goal win. Therefore material should be below direct goal tactics in priority.

#### 10.14 Central and lane access

On 5×5, open files, rows, and diagonals influence how quickly pieces can switch between attack and defence.

Reward useful access, but do not use generic "centre control" copied from chess. Only reward centrality when it improves real routes, mobility, goal access, or blocking.

---

## 11. A Sensible Starting Evaluation

Do not treat these numbers as final. They are only initial scales.

```python
score = 0

# Tactical/goal structure
score += 1200 * goal_attack_balance
score += 1100 * recapture_balance
score += 900  * tempo_threat_balance
score += 700  * goal_anchor_safety_balance
score += 550  * goal_replacement_balance

# Positional structure
score += 300  * face_readiness_balance
score += 220  * mobility_balance
score += 220  * blocking_balance
score += 180  * goal_distance_balance
score += 150  * coordination_balance
score += 100  * material_balance
```

Important:

- immediate wins and losses should not be represented by ordinary weights;
- they must be exact terminal scores;
- weights should be tuned from games, not trusted because they look reasonable.

---

## 12. 3×3 Strategy

The 3×3 game is small enough that the main goal should be **solving**, not merely evaluating.

Recommended approach:

1. implement exact legal move generation;
2. implement complete terminal and repetition rules;
3. use full minimax/negamax with alpha-beta;
4. add a transposition table;
5. search to the end whenever possible;
6. optionally precompute an opening book or full tablebase.

A solved 3×3 bot would not need a neural network. If the complete reachable state space fits in memory, the final bot can return mathematically optimal moves.

A tablebase entry could store:

```text
WIN / DRAW / LOSS
and distance to result
```

For 3×3, exactness is more valuable than a sophisticated heuristic.

---

## 13. 5×5 Strategy

The 5×5 game has more pieces, longer movement lines, more blockers, more routes, and a much larger search tree.

Recommended practical engine:

```text
Iterative deepening
+ Alpha-beta / PVS
+ Transposition table
+ Strong move ordering
+ Repetition detection
+ FlipFlop-specific evaluation
+ Time management
```

The 5×5 evaluator should especially emphasize:

1. exact immediate goal threats;
2. forced defensive replies;
3. attacker/defender and recapture balance;
4. face readiness;
5. goal-anchor safety;
6. mobility and immobilization threats;
7. blocking and route control.

The existing attacker-count strategy should become one important input, not the whole policy.

---

## 14. Quiescence Search for FlipFlop

Ordinary chess quiescence searches captures and checks. FlipFlop needs its own definition of a "noisy" position.

Continue searching beyond the nominal depth when there is:

- a move onto the opponent goal;
- a mandatory goal capture;
- an immediate unanswerable threat;
- a capture on either goal;
- a move that leaves the opponent with zero or almost zero legal moves;
- a short forced recapture sequence.

This avoids evaluating a position in the middle of a tactical goal exchange.

Do **not** blindly copy chess quiescence rules.

---

## 15. Pruning: What to Use and What to Be Careful With

### Safe early choices

- alpha-beta pruning;
- transposition-table cutoffs;
- PVS;
- aspiration windows after the base engine is stable;
- history heuristic;
- killer moves;
- conservative late-move reductions.

### Use caution

#### Null-move pruning

Passing is illegal, and FlipFlop may contain zugzwang-like positions where being forced to move is bad. Null-move assumptions can therefore be unsafe. Avoid it initially.

#### Aggressive futility pruning

A quiet-looking move may flip a piece into the only useful future movement mode. Over-aggressive pruning can miss this. Add only after extensive testing.

#### Chess-style capture ordering

Captures happen only on goals, so chess capture heuristics such as MVV-LVA or ordinary SEE do not transfer directly.

---

## 16. Neural Networks and Self-Play

### 16.1 Neural network only

Not recommended as the first or final architecture.

A direct policy network can miss forced tactical sequences because it does not explicitly search enough replies.

### 16.2 NNUE-style evaluator

A later upgrade for 5×5 could replace the handcrafted leaf evaluator with a small neural network while keeping alpha-beta search.

Inputs could encode:

- one-hot piece colour per square;
- one-hot face per square;
- side to move;
- goal locations;
- current goal-threat state;
- repetition count/history features if needed.

Outputs:

- scalar position value;
- optionally a policy score for move ordering.

### 16.3 Self-play

Use the strong search bot to generate games and positions. Store:

- position;
- legal moves;
- search score;
- selected move;
- final result;
- search depth;
- principal variation.

Self-play can be used for:

- tuning handcrafted weights;
- training a learned evaluator;
- discovering opening patterns;
- detecting weak heuristics.

### 16.4 Avoiding overfitting

Search itself does not overfit. A learned evaluator can.

Use:

- separate training and validation games;
- diverse openings;
- both colours;
- different search strengths;
- symmetry augmentation only when the transformation preserves goals, colour orientation, and side-to-move semantics;
- evaluation against older engine versions and deliberately different opponents.

---

## 17. Testing Plan

### Stage 1 — Rules correctness

For thousands of generated positions:

- compare local legal moves with server `legal_moves`;
- verify every submitted move is accepted;
- verify the moved piece flips exactly once;
- verify no jumping;
- verify non-goal occupied squares cannot be captured;
- verify captures work on both goals;
- verify goal survival timing;
- verify no-legal-move wins;
- verify threefold repetition.

A strong search over incorrect rules is still a bad bot.

### Stage 2 — Tactical unit tests

Create small positions for:

- immediate goal win;
- mandatory goal capture;
- recapture chain;
- poisoned goal entry;
- unanswerable goal occupation;
- self-blocking;
- forced immobilization;
- face-preparation move;
- repetition draw.

### Stage 3 — Baselines

Compare against:

1. random legal bot;
2. greedy goal-move bot;
3. attacker-count bot;
4. one-ply evaluation bot;
5. fixed-depth alpha-beta;
6. iterative-deepening full engine.

### Stage 4 — Ablation tests

Remove one feature at a time:

- no anchor safety;
- no face readiness;
- no mobility;
- no blocking;
- no recapture feature.

If removing a feature does not reduce performance across many games, it may be useless or badly weighted.

### Stage 5 — Version league

Keep previous engine versions and run a round-robin league. Do not test only the newest bot against itself.

Track:

- win rate by colour;
- draw rate;
- average search depth;
- nodes per second;
- timeout rate;
- transposition-table hit rate;
- average branching factor;
- evaluation error versus deeper search.

---

## 18. Recommended Development Roadmap

### Version 1 — Correct bot

- parse board;
- generate legal moves;
- make/unmake moves;
- flip pieces;
- goal capture rules;
- terminal detection;
- repetition detection;
- safe SDK integration.

### Version 2 — Strong classical search

- iterative deepening;
- negamax alpha-beta;
- transposition table;
- Zobrist hashing;
- move ordering;
- time control.

### Version 3 — FlipFlop evaluator

- goal attacker/defender balance;
- recapture balance;
- tempo;
- anchor safety;
- face readiness;
- mobility;
- blocking;
- material.

### Version 4 — Tactical stability

- FlipFlop quiescence search;
- PVS;
- aspiration windows;
- history and killer heuristics;
- conservative late-move reductions.

### Version 5 — Automatic tuning

- large self-play dataset;
- tune handcrafted weights;
- opening analysis;
- regression tests;
- version league.

### Version 6 — Learned evaluation

- compact NNUE-like value network;
- optional policy head for move ordering;
- search remains the decision-maker.

---

## 19. Final Recommendation

### Best strategy for 3×3

Build an **exact solver**:

```text
Full search
+ Alpha-beta
+ Transposition table
+ Repetition handling
+ Tablebase/opening book if practical
```

Do not use a neural network unless it is purely experimental.

### Best strategy for 5×5

Build a **Stockfish-inspired search engine**, but with a FlipFlop-specific evaluator:

```text
Iterative deepening
+ Alpha-beta / PVS
+ Transposition table
+ Zobrist hashing
+ Strong move ordering
+ FlipFlop quiescence
+ Goal-threat evaluation
+ Recapture and tempo evaluation
+ Face-readiness evaluation
+ Mobility and blocking
+ Self-play tuning
```

Later, replace or augment the handcrafted evaluator with a compact neural evaluator if experiments prove it stronger.

The most important strategic principle is:

> Do not evaluate only how many pieces point at a goal. Evaluate whether a goal threat can be created, answered, recaptured, and survived at the correct tempo, with the correct piece face and unobstructed route.

That is the core of a strong FlipFlop bot.

---

## Sources

- Nestor Games, **FlipFlop + FlipFour English rulebook**: https://nestorgames.com/rulebooks/FLIPFLOP_EN.pdf
- Masahiro Nakajima, **FlipFlop Japanese rulebook**: https://www.nakajim.net/pdfs/FLIPFLOP_JP.pdf
- Masahiro Nakajima, **FlipFour English page**: https://www.nakajim.net/masg/FlipFour%20%28English%29.html
- GameArena developer documentation supplied for the bot SDK and board encoding.
