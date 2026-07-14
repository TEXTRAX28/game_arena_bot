# GameArena project handoff

Updated: 2026-07-14

This is the current handoff for the whole `game_arena` repository. It replaces
the older FlipFlop-only handoff and separates verified results from assumptions
and future plans.

## 1. Executive summary

The active competition implementation is the **full FlipFlop bot** under
`bots/flipflop/`. It supports both 3x3 and 5x5 with one rules engine and one
search core.

The full bot is implemented and passes its offline correctness gates. A live
5x5 practice session as Black successfully submitted a complete sequence of
moves without a local/server rules-mismatch warning. Competitive matchmaking
has not been validated, and live play as White still needs explicit testing.

FlipFour is now implemented locally through offline self-play: rules engine,
alpha-beta search, SDK adapter, tests, and both-color baseline leagues. It has
not made a live practice or competitive connection, so wire symbols, terminal
agreement, and real timing remain unvalidated.

## 2. Work completed today

### FlipFlop implementation

- Organized the bot under `bots/flipflop/` so future GameArena bots can live in
  separate sibling folders.
- Implemented and hardened the shared 3x3/5x5 rule engine.
- Corrected goal timing: non-recaptures remain rule-legal, but only a goal
  recapture survives an active threat.
- Implemented iterative-deepening negamax with alpha-beta pruning.
- Added an exact-history transposition key so threefold repetition cannot reuse
  an unsafe cached result.
- Added distance-aware terminal values so the bot prefers faster wins and delays
  unavoidable losses.
- Added deadline-safe fallbacks and search telemetry.
- Added 5x5 evaluation for goal attacks, defence, meaningful mobility,
  post-flip readiness, and low-weight material.
- Added a GameArena SDK 0.5.3 adapter with home-row inference, server/local move
  intersection, history reconstruction, and defensive fallbacks.
- Added size-aware offline self-play against random, greedy, and shallow-search
  baselines as both colours.

### Correctness hardening

- Found a failure path where a search exception could choose the first legal
  move even when a goal-saving recapture existed.
- Fixed exception and invalid-result fallback to prefer a survival recapture.
- Strengthened final validation so a searched move must belong to the
  server/local intersection, not only the server list.
- Added regression tests for both failures.
- Rechecked rules, search, evaluation, adapter, replay, and self-play behavior.

### Documentation

- Added `bots/flipflop/FIVE_BY_FIVE_ENGINE_PLAN.md`.
- Added `bots/flipflop/HOW_THE_BOT_WORKS.md`.
- Updated `bots/flipflop/README.md`.
- Added `bots/flipfour/FLIPFOUR_ENGINE_AND_BOT_STRATEGY.md`.
- Replaced this project handoff with the current project-level version.

### Knowledge graph and Obsidian

- Graphified the GameArena repository.
- Generated 264 nodes, 498 relationships, and 11 communities.
- Exported 275 notes and a structured canvas into the existing Obsidian vault at
  `C:\Users\natan\VSC Code\graphify-out\Projects\GameArena\Generated Graphify`.
- Added project-local Graphify instructions in `AGENTS.md`.
- Updated `.gitignore` for Graphify intermediates and generated output.

## 3. Bot inventory

| Name in output | Purpose | Competition implementation? | Location |
| --- | --- | --- | --- |
| `full` | Actual time-bounded alpha-beta bot | Yes | `bot.py` + `search.py` + `engine.py` |
| `random` | Random legal baseline | No | `selfplay.py` |
| `greedy` | One-ply goal-access baseline | No | `greedy.py` |
| `shallow` | Depth-2 search baseline | No | `selfplay.py` |

When `selfplay.py` reports `full=white` or `full=black`, `full` is the real bot.
The named row opponent is only an offline baseline.

Running this command uses the full live bot:

```powershell
python bot.py 5x5
```

It does not randomly select between the baseline policies.

## 4. FlipFlop architecture

### Rules engine

`bots/flipflop/engine.py` owns:

- board validation and coordinate conversion;
- plus and cross movement;
- blockers and goal-only captures;
- mandatory flipping;
- separate rule-legal and survival-recapture APIs;
- goal-survival timing;
- immobilization helpers.

### Search engine

`bots/flipflop/search.py` owns:

- iterative deepening;
- negamax and alpha-beta pruning;
- exact terminal ordering;
- distance-aware win/loss values;
- repetition-safe transposition entries;
- forced goal-reply extensions;
- evaluation and move ordering;
- deadline handling and telemetry.

The exact score is `100000`. Values close to it encode distance:

```text
99998 = forced win in about 2 plies
99992 = forced win in about 8 plies
```

### Live adapter

`bots/flipflop/bot.py` owns:

- configuration validation;
- practice and competitive entry points;
- SDK callbacks;
- actual-board parsing;
- safe orientation inference;
- observed and predicted repetition history;
- server/local move comparison;
- legal move submission and fallback.

### Offline league

`bots/flipflop/selfplay.py` runs the full bot against three baselines as White
and Black. Its arguments are:

```text
board_size games_per_baseline_per_colour seconds_per_full_move rng_seed
```

The RNG seed reproduces random and tie-breaking choices. Positive wall-clock
search budgets can still vary completed depth slightly with machine load.

## 5. What is verified and working

### Automated verification

- Full offline suite: **67/67 tests passed**.
- Engine self-check: passed.
- Search self-check: passed.
- 3x3 start search reached depth 15 with a forced-win value in the verification
  environment.
- Python compilation: passed.
- Zero and tiny time budgets return legal fallbacks.
- Alpha-beta matches an unpruned reference search at tested small depths.
- Adapter tests open no live socket.

### Live 5x5 practice evidence

A live practice game ran as Black and submitted 11 moves. During the supplied
log:

- every shown move was accepted;
- no `rules mismatch` warning appeared;
- ordinary searches reached depth 7-8 at roughly 37,000-41,000 nodes;
- the search found a forced line whose values progressed from `99992` to
  `99994`, `99996`, and `99998`.

That sequence is internally consistent with a forced win becoming two plies
closer after each complete turn pair. The actual `game_end` result was not
captured in the bot log, so the handoff does not claim the server-confirmed
result.

### Offline 5x5 league evidence

Command:

```powershell
python selfplay.py 5 5 0.25 17
```

Results across 30 games:

| Opponent | Full as White | Full as Black | Combined |
| --- | --- | --- | --- |
| Random | 5-0 | 5-0 | 10-0 |
| Greedy | 5-0 | 5-0 | 10-0 |
| Shallow depth-2 | 5-0 | 2-3 | 7-3 |
| Total | 15-0 | 12-3 | **27-3** |

This is a strong smoke result, not a statistically meaningful strength claim.
The 2-3 result as Black against shallow White is the main result that deserves
more investigation.

## 6. What failed or required correction

### Correctness issues found and fixed

- Search failure fallback originally selected `candidates[0]`, which could be an
  avoidable losing move during a goal threat. It now prefers a valid recapture.
- Final adapter validation originally checked the server list but not the full
  server/local intersection. It now checks the intersection.
- Documentation originally used plain system `python` even though the SDK was
  installed in `.venv`. Repository-root commands now use the virtual-environment
  executable where appropriate.
- Seeded self-play was initially described too strongly. The seed fixes RNG
  choices, but positive wall-clock search can still vary depth and telemetry.

### Tooling failures and recovery

- The first Graphify semantic extraction worker stalled. A bounded replacement
  extraction completed the documentation graph.
- Graphify report and benchmark output initially failed under Windows CP1252
  when printing Unicode characters. Both succeeded when rerun as UTF-8.
- The documented `graphify Codex install` capitalization did not match the
  installed CLI. The actual `graphify codex install` command worked.
- The generated Codex instruction used `python3`, but Graphify was installed for
  `python`. `AGENTS.md` was corrected to use the working interpreter.
- Poppler and `pdfplumber` were unavailable for the official rulebook. The
  installed `pypdf` parser and the supplied page images were used instead.

### Graph quality limitation

The generated graph is useful for navigation, but some inferred edges are noisy.
For example, configuration validation was inferred to use `Move` more directly
than the code supports. Graph edges marked `INFERRED` must be treated as leads,
not facts.

## 7. Current risks and unverified assumptions

- No ranked FlipFlop match has been run.
- The actual ranked turn timeout is still unknown.
- Live play has been exercised as Black, but not explicitly validated as White.
- The SDK does not expose a complete authoritative board history. Repetition
  history is reconstructed from observed and predicted boards.
- The live `game_end` result is not currently printed or persisted by the bot.
- FlipFlop evaluation weights are tested hypotheses, not tuned evidence.
- Thirty offline games against weak baselines do not establish competitive
  strength.
- Positive time budgets introduce small machine-timing variability.
- The Graphify output must be refreshed after documentation changes if those
  changes should appear in semantic graph nodes.

## 8. Git and delivery status

The working tree is intentionally not staged or committed. Current Git reports:

- the old root `bot.py`, `engine.py`, `greedy.py`, `search.py`, and `selfplay.py`
  as deleted;
- the replacement `bots/` tree as untracked;
- documentation and configuration changes as modified or untracked.

This is a delivery risk: a tracked-only commit could delete the old bot without
including the replacement. Before committing, run:

```powershell
git add -A
git diff --cached --stat
git diff --cached
```

Inspect the complete staged diff before creating a commit. Do not commit `.env`.

## 9. FlipFour implementation status

FlipFour now has an immutable bitboard engine, time-bounded threat-aware search,
SDK adapter, and offline self-play under:

```text
bots/flipfour/
```

Implemented approach:

- separate FlipFour engine;
- 25-bit board masks;
- placement and movement actions;
- jumping movement and no captures;
- iterative-deepening alpha-beta;
- symmetry-canonical transposition keys;
- immediate-win, forced-block, and double-threat search;
- open-line, hand-flexibility, and face-reachability evaluation.
- seeded random, line/threat greedy, shallow alpha-beta, and full alpha-beta
  policies tested as both colours.

Do not reuse FlipFlop goal, capture, blocker, or repetition rules.

Before competitive use, live validation must confirm:

- top-left `A1` coordinate orientation;
- `HAND` placement serialization and face names;
- exact four-consecutive terminal behavior;
- any server draw or turn-cap policy.

## 10. Commands

From `C:\Users\natan\game_arena`:

```powershell
# Complete FlipFlop tests
.\.venv\Scripts\python.exe -m unittest discover -s bots/flipflop/tests -v

# Engine and search self-checks
.\.venv\Scripts\python.exe bots/flipflop/engine.py
.\.venv\Scripts\python.exe bots/flipflop/search.py

# Quick 5x5 offline smoke league
.\.venv\Scripts\python.exe bots/flipflop/selfplay.py 5 1 0.01 17

# Larger 5x5 league
.\.venv\Scripts\python.exe bots/flipflop/selfplay.py 5 20 0.25 42

# 3x3 league
.\.venv\Scripts\python.exe bots/flipflop/selfplay.py 3 5 0.25 17

# Live practice
.\.venv\Scripts\python.exe bots/flipflop/bot.py 3x3 practice
.\.venv\Scripts\python.exe bots/flipflop/bot.py 5x5 practice

# Competitive matchmaking
.\.venv\Scripts\python.exe bots/flipflop/bot.py 3x3
.\.venv\Scripts\python.exe bots/flipflop/bot.py 5x5

# Complete FlipFour tests
.\.venv\Scripts\python.exe -m unittest discover -s bots/flipfour/tests -v

# Bounded FlipFour league: games-per-baseline-per-color seconds seed max-plies
.\.venv\Scripts\python.exe bots/flipfour/selfplay.py 1 0.01 17 60

# FlipFour live entry points (not yet live-validated)
.\.venv\Scripts\python.exe bots/flipfour/bot.py practice
.\.venv\Scripts\python.exe bots/flipfour/bot.py
```

When already inside `bots/flipflop/` with `(.venv)` active, shorter commands such
as `python bot.py 5x5 practice` and `python selfplay.py 5 5 0.25 17` are valid.

## 11. Recommended next work, in order

1. **Protect the implementation in Git.** Stage everything, inspect the staged
   move, and commit only after confirming the replacement `bots/` tree is
   included and `.env` is excluded.
2. **Add persistent game-result logging.** Record colour, moves, final board,
   winner, reason, search telemetry, and elapsed time without credentials.
3. **Run live 5x5 practice as White.** Confirm legal-move agreement, orientation,
   result logging, and time margin.
4. **Measure the ranked deadline safely.** Do not assume the current five-second
   budget is safe.
5. **Run larger multi-seed self-play.** Investigate the full bot's Black results
   against shallow White before changing evaluation weights.
6. **Validate FlipFour in live practice as both colours.** Confirm the provisional
   black-cross symbol, top-left coordinates, placement faces, terminal result,
   server/local action agreement, and deadline margin.
7. **Update Graphify after meaningful documentation or code changes.** Keep the
   project graph aligned with the repository.

## 12. Definition of a useful handoff

This handoff intentionally records:

- what was changed;
- which bot is the real bot;
- how each bot works;
- objective verification evidence;
- failures and their fixes;
- unresolved risks and assumptions;
- exact commands;
- Git delivery state;
- the next prioritized actions.

Those sections are sufficient for another developer or future session to resume
without reconstructing today's decisions from chat history.
