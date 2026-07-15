"""Differential-test corpus generator, using the validated Python reference
engine (bots/flipflop/engine.py) as ground truth -- the same idea as the
opponent engine's own differential tests against the canonical server, just
using our own validated engine instead of inaccessible server source.

Plays seeded pseudo-random games and emits one TSV row per position visited.
The Rust `flipflop_rust` differential test (tests/differential.rs) replays
these games from the initial position and asserts agreement at every ply on
the board wire, the legal move set, and the terminal status.

Row fields (tab-separated):
    game  ply  n  wire  turn  status  chosen  legal

  * wire   -- board-only wire string, e.g. "aaaaa/ooooo/ooooo/ooooo/xxxxx"
  * turn   -- white | black (side to move at this position)
  * status -- ongoing | win:white | win:black | draw
  * chosen -- "FROM->TO" (empty at a terminal position)
  * legal  -- space-joined sorted "FROM->TO" keys (empty at a terminal position)

Regenerate with:
    python tools/export_corpus.py > tests/corpus.tsv
"""

import random
import sys
from pathlib import Path

FLIPFLOP_DIR = Path(__file__).resolve().parents[2] / "flipflop"
sys.path.insert(0, str(FLIPFLOP_DIR))

from engine import (  # noqa: E402
    SETUP,
    apply_generated_move,
    board_to_str,
    infer_home_rows,
    legal_moves,
    other,
    parse_board,
    survival_moves,
    survived_goal_winner,
)

GAMES_PER_SIZE = 150
PLY_CAP = 200
SEED = 20260715


def legal_keys(moves):
    return sorted(f"{m.frm}->{m.to}" for m in moves)


def status_str(size, board, turn, home_row, has_moves):
    winner = survived_goal_winner(board, size, turn, home_row)
    if winner is not None:
        return f"win:{winner}"
    if not has_moves:
        return f"win:{other(turn)}"
    return "ongoing"


def play_and_emit(game_id, size, rng, out):
    board, parsed_size = parse_board(SETUP[size])
    assert parsed_size == size
    home_row = infer_home_rows(board, size)
    turn = "white"
    from collections import Counter

    history = Counter()

    for ply in range(PLY_CAP + 1):
        history[board] += 1

        winner = survived_goal_winner(board, size, turn, home_row)
        if winner is not None:
            out.write(f"{game_id}\t{ply}\t{size}\t{board_to_str(board, size)}\t{turn}\twin:{winner}\t\t\n")
            return
        if history[board] >= 3:
            out.write(f"{game_id}\t{ply}\t{size}\t{board_to_str(board, size)}\t{turn}\tdraw\t\t\n")
            return

        rule_moves = legal_moves(board, size, turn, home_row)
        # `candidates` -- not the raw `rule_moves` -- is the ground truth for
        # both "is this terminal" and the "legal" column: the Rust engine
        # bakes the forced-capture restriction directly into its own
        # `legal_moves()` (matching the real server's observed behaviour and
        # the rule text -- "opponent cannot remove it" implies an immediate
        # loss, not one more ply of futile moves), so a threat nobody can
        # reach is terminal here exactly like an empty `rule_moves` is. Note:
        # `bots/flipflop/search.py`'s negamax instead falls back to a losing
        # non-recapture move for this same case (a more cautious, one-ply-
        # later resolution that still reaches the same winner) -- that
        # difference is intentionally not carried into this ground truth.
        candidates = survival_moves(board, size, turn, home_row, moves=rule_moves)
        if not candidates:
            out.write(
                f"{game_id}\t{ply}\t{size}\t{board_to_str(board, size)}\t{turn}\twin:{other(turn)}\t\t\n"
            )
            return
        if ply >= PLY_CAP:
            out.write(f"{game_id}\t{ply}\t{size}\t{board_to_str(board, size)}\t{turn}\tdraw\t\t\n")
            return

        chosen = rng.choice(candidates)

        out.write(
            f"{game_id}\t{ply}\t{size}\t{board_to_str(board, size)}\t{turn}\tongoing\t"
            f"{chosen.frm}->{chosen.to}\t{' '.join(legal_keys(candidates))}\n"
        )

        board = apply_generated_move(board, size, chosen)
        turn = other(turn)


def main():
    rng = random.Random(SEED)
    game_id = 0
    for size in (3, 5):
        for _ in range(GAMES_PER_SIZE):
            play_and_emit(game_id, size, rng, sys.stdout)
            game_id += 1


if __name__ == "__main__":
    main()
