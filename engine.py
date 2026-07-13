# FlipFlop rules engine, rebuilt against the corrected rulebook understanding
# (nestorgames.com/rulebooks/FLIPFLOP_EN.pdf via Nakajima's original), not the
# earlier single-shared-"center" model. Key points:
#   - plus-face piece slides straight (rook), cross-face slides diagonal
#     (bishop), any distance through EMPTY squares only -- no jumping.
#   - A piece's face flips plus<->cross every time IT moves.
#   - Each player has ONE goal square: the middle square of THEIR OWN home
#     row. Two distinct goals exist (not one shared center square).
#   - Captures only happen by landing on a goal square that holds an enemy
#     piece. Landing on any other occupied square is illegal (blocked).
#   - Landing on the OPPONENT's goal (empty or capturing) creates a pending
#     threat: if the opponent doesn't recapture (land back on that same
#     goal) on their very next turn, the attacker wins.
#   - A side with zero legal moves on its turn loses immediately.
#   - Draw if the exact same (board, turn, pending) occurs 3 times.
#   - White moves first.
#
# Which physical row belongs to which color is NOT hardcoded: it's read off
# the actual board the server sends at the start of each game (see
# infer_home_rows). That sidesteps a real ambiguity -- the live practice
# room credentials in .env had gone stale, so this couldn't be confirmed
# against the server directly, and the docs' one "raw board" example string
# turned out to be piece-count-asymmetric (2 black vs 3 white on 3x3),
# proof it's just a format illustration, not a real starting position.
import random
from dataclasses import dataclass

COLOR = {'a': 'black', 'b': 'black', 'x': 'white', 'y': 'white'}
MODE = {'a': 'plus', 'x': 'plus', 'b': 'cross', 'y': 'cross'}
CHAR = {('black', 'plus'): 'a', ('black', 'cross'): 'b',
        ('white', 'plus'): 'x', ('white', 'cross'): 'y'}
EMPTY = 'o'

PLUS_DIRS = [(1, 0), (-1, 0), (0, 1), (0, -1)]
CROSS_DIRS = [(1, 1), (1, -1), (-1, 1), (-1, -1)]

# Offline testing default only -- live play always uses the server's real
# state.board, never this constant. Per the corrected rulebook: entire home
# row filled, every piece starts on its + face, middle square is the goal.
SETUP = {
    3: "aaa/ooo/xxx",
    5: "aaaaa/ooooo/ooooo/ooooo/xxxxx",
}

# Default assumption (black's goal at row 0/top, white's at row n-1/bottom),
# used unless infer_home_rows() derives something different from a live board.
DEFAULT_HOME_ROW = {'black': 0, 'white': -1}


def parse_board(s: str):
    rows = s.split('/')
    n = len(rows)
    return tuple(ch for row in rows for ch in row), n


def board_to_str(board, n: int) -> str:
    return '/'.join(''.join(board[r * n:(r + 1) * n]) for r in range(n))


def label(col: int, row: int) -> str:
    return chr(ord('A') + col) + str(row + 1)


def parse_label(s: str):
    return ord(s[0]) - ord('A'), int(s[1:]) - 1


def idx(col: int, row: int, n: int) -> int:
    return row * n + col


def other(color: str) -> str:
    return 'black' if color == 'white' else 'white'


def goal_square(n: int, color: str, home_row=DEFAULT_HOME_ROW) -> str:
    mid = (n - 1) // 2
    row = home_row[color]
    row = row if row >= 0 else n - 1
    return label(mid, row)


def infer_home_rows(board, n: int):
    """Read which row is whose home row directly off a live starting board,
    instead of trusting a hardcoded guess. Falls back to the default if the
    board doesn't clearly show one color per extreme row (e.g. mid-game)."""
    def row_colors(r):
        return {COLOR[board[idx(c, r, n)]] for c in range(n) if board[idx(c, r, n)] != EMPTY}

    top, bottom = row_colors(0), row_colors(n - 1)
    if top == {'black'} and bottom == {'white'}:
        return {'black': 0, 'white': n - 1}
    if top == {'white'} and bottom == {'black'}:
        return {'black': n - 1, 'white': 0}
    return dict(DEFAULT_HOME_ROW)


def is_any_goal(n: int, pos: str, home_row=DEFAULT_HOME_ROW) -> bool:
    return pos in (goal_square(n, 'black', home_row), goal_square(n, 'white', home_row))


def creates_threat(n: int, mover_color: str, to: str, home_row=DEFAULT_HOME_ROW) -> bool:
    """True if landing on `to` plants an unanswered piece on the opponent's goal."""
    return to == goal_square(n, other(mover_color), home_row)


def infer_pending(board, n: int, home_row=DEFAULT_HOME_ROW):
    """Derive the pending-threat attacker color purely from board contents --
    the wire protocol never sends a pending flag, but by the rules a threat
    always resolves within one ply, so whoever's piece currently sits on the
    OTHER color's goal (if anyone) is exactly the unanswered attacker."""
    for c in ('black', 'white'):
        sq = goal_square(n, c, home_row)
        ch = board[idx(*parse_label(sq), n)]
        if ch != EMPTY and COLOR[ch] != c:
            return other(c)
    return None


@dataclass(frozen=True)
class Move:
    frm: str
    to: str


def legal_moves(board, n: int, color: str, home_row=DEFAULT_HOME_ROW):
    goal_i = {idx(*parse_label(goal_square(n, c, home_row)), n): c for c in ('black', 'white')}
    moves = []
    for r in range(n):
        for c in range(n):
            ch = board[idx(c, r, n)]
            if ch == EMPTY or COLOR[ch] != color:
                continue
            dirs = PLUS_DIRS if MODE[ch] == 'plus' else CROSS_DIRS
            for dc, dr in dirs:
                cx, cy = c, r
                while True:
                    cx, cy = cx + dc, cy + dr
                    if not (0 <= cx < n and 0 <= cy < n):
                        break
                    ti = idx(cx, cy, n)
                    target = board[ti]
                    if target == EMPTY:
                        moves.append(Move(label(c, r), label(cx, cy)))
                        continue
                    if ti in goal_i and COLOR[target] != color:
                        moves.append(Move(label(c, r), label(cx, cy)))
                    break
    return moves


def apply_move(board, n: int, move: Move):
    fc, fr = parse_label(move.frm)
    tc, tr = parse_label(move.to)
    fi, ti = idx(fc, fr, n), idx(tc, tr, n)
    ch = board[fi]
    new_mode = 'cross' if MODE[ch] == 'plus' else 'plus'
    new_ch = CHAR[(COLOR[ch], new_mode)]
    b = list(board)
    b[fi] = EMPTY
    b[ti] = new_ch
    return tuple(b)


if __name__ == "__main__":
    # ponytail: smallest self-check that fails if move/capture/flip/goal/threat logic breaks
    board, n = parse_board(SETUP[3])
    assert goal_square(3, 'black') == 'B1' and goal_square(3, 'white') == 'B3'
    assert goal_square(5, 'black') == 'C1' and goal_square(5, 'white') == 'C5'
    assert infer_home_rows(board, n) == {'black': 0, 'white': 2}

    # Full baseline at setup: corner pieces (A1/C1) can only step into the
    # empty middle row; the goal-square piece (B1) can also step forward and,
    # since it's still empty behind white's mirrored setup, immediately reach
    # and capture on white's goal (B3) in one move -- a real opening tactic,
    # not a hypothetical.
    black_moves = {(m.frm, m.to) for m in legal_moves(board, n, 'black')}
    assert black_moves == {('A1', 'A2'), ('C1', 'C2'),
                            ('B1', 'B2'), ('B1', 'B3')}, black_moves

    moved = apply_move(board, n, Move('A1', 'A2'))
    assert moved[idx(*parse_label('A2'), n)] == 'b', "plus should flip to cross"
    assert moved[idx(*parse_label('A1'), n)] == 'o'
    assert not creates_threat(3, 'black', 'B1'), "own goal is not a threat"
    assert creates_threat(3, 'black', 'B3'), "landing on white's goal is a threat"

    after = apply_move(board, n, Move('B1', 'B3'))
    assert after[idx(*parse_label('B3'), n)] == 'b', "captured square should hold black, flipped to cross"
    assert infer_pending(after, n) == 'black', "black now sits unanswered on white's goal"

    # white must recapture by landing back on its own goal
    recap = [m for m in legal_moves(after, n, 'white') if m.to == 'B3']
    assert recap, "white must have a way to recapture in this test position"
    resolved = apply_move(after, n, recap[0])
    assert infer_pending(resolved, n) is None, "recapture clears the threat"

    # Isolate a piece with zero legal moves -> confirms "no legal moves" detection
    # works. Use A2 (edge-middle, plus face): its 3 on-board exits (B2, A3, A1)
    # are all non-goal squares (goals are B1/B3), so any occupant simply blocks
    # with no capture possible -- no need to worry about friendly-vs-enemy here.
    stuck = [EMPTY] * (n * n)
    stuck[idx(0, 1, n)] = 'a'  # A2: the only black piece
    stuck[idx(1, 1, n)] = 'x'  # B2: blocks rightward
    stuck[idx(0, 2, n)] = 'x'  # A3: blocks downward
    stuck[idx(0, 0, n)] = 'x'  # A1: blocks upward
    assert legal_moves(tuple(stuck), n, 'black') == []

    print("engine.py self-check: all assertions passed")
