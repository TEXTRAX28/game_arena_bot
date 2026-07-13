# FlipFlop Bot — Handoff

Rebuild of the GameArena FlipFlop bot (3×3 and 5×5), done 2026-07-13.

## What happened before this session

The bot's source files (`engine.py`, `search.py`, `greedy.py`, `bot.py`,
`selfplay.py`) had been deleted from disk. The folder had no git repo, so
there was no way to recover them through version control. They were
recovered from the Windows Recycle Bin (`$R*` files under
`C:\$Recycle.Bin\...`), which is how this session was able to read them at
all before rebuilding.

Reading the recovered files together turned up the real reason a rebuild
was needed, not just a restore: `engine.py` had been corrected to use two
separate per-color goal squares (each side's goal is the middle of *its
own* home row), but `search.py`, `greedy.py`, `bot.py`, and `selfplay.py`
still imported `is_center` / `center` — leftovers from an earlier, wrong
assumption that both players shared one goal square at the board's
geometric center. That mismatch means every prior test result (the bot
losing while its own eval said it was winning, greedy beating search at
longer time budgets, the "20-game" selfplay batch) was measuring a bot
built against a fictitious version of the game. None of it carries over.

## What I did this session

1. Recovered and read the deleted files, diagnosed the `is_center` vs
   `goal_square(n, color)` version mismatch above.
2. Rebuilt `engine.py`, `search.py`, `greedy.py`, `bot.py`, `selfplay.py`
   from scratch against the corrected two-goal-square rules (see
   `FlipFlop_3x3_5x5_Game_and_Bot_Strategy (1).md` for the rules writeup).
3. Made two changes beyond a straight port of the old design:
   - Home row (which physical row belongs to which color) is inferred at
     runtime from the actual board (`infer_home_rows`), not hardcoded —
     the practice room credentials in `.env` were stale
     (`ROOM_NOT_FOUND` when tested), so there was no way to confirm board
     orientation against the live server directly.
   - `best_move()` and `greedy_move()` tie-break randomly among
     equal-value moves. The old `selfplay.py` had a real bug: both
     policies were fully deterministic, so a "20-game" batch was actually
     2 distinct games replayed 10 times each. Random tie-breaking fixes
     that for good, not just for this test run.
4. Ran self-checks on `engine.py` and `search.py` (both pass; 3×3 solves
   exactly — forced win for White, depth 15, well under 5s).
5. Ran two smoke-test batches via `selfplay.py`: 4 games at 1.5s/move and
   4 games at 8.0s/move (the configured `SEARCH_TIME_BUDGET`). Search beat
   greedy 3/4 at both budgets, winning as both colors, with real
   variation in game length (12–24 plies) — no repeat of the old
   "more time makes search worse" pathology.
6. `git init` in the folder and committed everything except `.env`
   (contains live bot credentials). This folder had never been under
   version control before, which is exactly how the source files were
   able to disappear with no recovery path other than the Recycle Bin.

## What I think is good

- **The forced-reply rule gives exact tactics for free.** Once a piece
  lands on a goal, the defender's only legal moves next turn are ones
  that recapture there (`engine.py`'s `pending` filtering) — that's a
  hard legal-move constraint, not a heuristic. It means any forced
  goal-exchange sequence within the search horizon gets resolved by
  exact terminal detection, which is the single biggest thing the old
  bot got structurally wrong (it scored these positions with a linear
  formula instead of searching them out).
- **3×3 is provably solved**, not approximated. Depth 15 in under 5s,
  `value == WIN`. There's no guessing left on this board size.
- **5×5 search reliably beats the greedy baseline** at a realistic time
  budget, in both colors, without the old pathology where a longer time
  budget made play worse. That was the strongest signal that the earlier
  bug was in the rules model, not the search algorithm.
- **The self-checks caught real mistakes during this rebuild.** When I
  first wrote `engine.py`'s self-check, I hand-derived the wrong set of
  legal moves for the opening position and the assertion failed
  immediately — exactly the point of having one. The engine is only as
  trustworthy as its self-check, and it's earned some trust already.
- **The folder is now under git**, so "the source files vanished with no
  copy anywhere" can't happen again the way it just did.

## What I think is bad / unresolved

- **Nothing has been verified against the live server, at all, this
  session.** `ROOM_ID_3X3` in `.env` is stale (`ROOM_NOT_FOUND`),
  `ROOM_ID_5X5` / `GAME_SERVER_WS_5X5` are blank. Every claim about board
  orientation, the starting position, and the wire format is inference
  from documentation and the rulebook, not observation. `infer_home_rows`
  and `infer_pending` were specifically written to reduce the damage a
  wrong inference would cause, but they haven't been exercised against a
  real board even once.
- **The offline-testing `SETUP` starting position is itself inferred, not
  confirmed.** I overrode the old `SETUP` (which came from docs.md's "raw
  board" example strings) because those strings have an impossible
  asymmetric piece count (2 black pieces vs. 3 white on 3×3) — clear
  evidence they're a format illustration, not a real starting position —
  and used the rulebook-described full-baseline setup instead. That's a
  reasonable inference, not a verified fact. It only matters for offline
  testing though: live play always reads `state.board` from the server
  directly and never touches `SETUP`.
- **`SEARCH_TIME_BUDGET=8.0` is a guess.** The SDK strips
  `turn_timeout_seconds` from what a Python bot sees; only the raw
  WebSocket protocol exposes it. Nobody has confirmed what the real
  per-turn deadline is. If it's shorter than 8s, the bot will be cutting
  it close or timing out; if it's much longer, the bot is leaving search
  depth on the table for free.
- **Evaluation weights (1200 / 400 / 150 / 100) are unvalidated.** They're
  "reasonable starting scales," explicitly not tuned — no ablation
  testing, no self-play tournament, nothing. They only matter when 5×5
  search hits its depth/time cutoff and has to fall back to a static
  score, which happens on most 5×5 moves given the branching factor, so
  this is not a minor detail.
- **Sample sizes so far are smoke-test scale (4 games), not evidence.**
  Enough to confirm nothing crashes and the old pathology is gone, not
  enough to claim a real win rate against greedy.
- **No disconnect/reconnect handling in `bot.py`.** Docs say there's no
  state-resume protocol — a dropped connection mid-game is a forfeit.
  There's no retry logic at all right now.
- **No game logging.** Nothing persists board/move/eval history per game,
  which will make debugging a live loss (or building a self-play dataset
  later) harder than it needs to be.
- **3×3 re-solves from scratch every game** despite being fully solved —
  no cached tablebase, so every game pays the ~5s solve cost again
  instead of an instant lookup. Minor, not urgent.

## What to work on next, in order

1. **Get a fresh practice room** (Practice page in the GameArena UI, both
   3×3 and 5×5) and run `python bot.py 3x3 practice` /
   `python bot.py 5x5 practice`. Confirm `infer_home_rows` and
   `infer_pending` match what the server actually sends, and that the
   bot never falls back to the "local move disagreed with server" safety
   net. This is the one thing that blocks trusting anything else here.
2. **Pin down the real turn timeout.** Either capture it from a raw
   WebSocket `game_start` message during the practice run above, or watch
   for how close to the edge `SEARCH_TIME_BUDGET=8.0` actually is, and
   adjust.
3. **Run Human vs Bot in practice** before queuing competitively, per the
   normal GameArena flow.
4. **Run a real selfplay batch (50–100+ games)** now that the determinism
   bug is fixed, to get an actual win-rate number instead of a 4-game
   smoke test, and to shake out edge cases across more lines.
5. **Only after 1–4 are done**, consider tuning the evaluation weights
   via ablation testing (drop one term at a time, see if win rate drops)
   — tuning a heuristic before confirming the plumbing around it works
   would be solving the wrong problem first.
6. Optional, low priority: cache a 3×3 tablebase instead of re-solving
   each game; add basic game logging.
