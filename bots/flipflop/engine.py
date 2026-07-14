"""Rule-state foundation for FlipFlop 3x3 and 5x5.

The immutable flat board tuple is the canonical state.  Piece colour and face
are encoded in each cell; goal threats are derived from the board and the side
to move rather than stored as independent mutable state.
"""

from dataclasses import dataclass
from math import isqrt


COLOR = {"a": "black", "b": "black", "x": "white", "y": "white"}
MODE = {"a": "plus", "x": "plus", "b": "cross", "y": "cross"}
CHAR = {
    ("black", "plus"): "a",
    ("black", "cross"): "b",
    ("white", "plus"): "x",
    ("white", "cross"): "y",
}
EMPTY = "o"
VALID_SYMBOLS = frozenset((*COLOR, EMPTY))
COLORS = frozenset(("black", "white"))

PLUS_DIRS = ((1, 0), (-1, 0), (0, 1), (0, -1))
CROSS_DIRS = ((1, 1), (1, -1), (-1, 1), (-1, -1))

# Offline defaults only. Live play always parses the board supplied by the
# server and infers home-row orientation from the first position it receives.
SETUP = {
    3: "aaa/ooo/xxx",
    5: "aaaaa/ooooo/ooooo/ooooo/xxxxx",
}

DEFAULT_HOME_ROW = {"black": 0, "white": -1}


def _validate_size(n: int) -> None:
    if isinstance(n, bool) or not isinstance(n, int) or n <= 0:
        raise ValueError(f"board size must be a positive integer, got {n!r}")


def _validate_color(color: str) -> None:
    if color not in COLORS:
        raise ValueError(f"unknown colour: {color!r}")


def validate_board(board, n: int | None = None) -> int:
    """Validate a flat square board and return its dimension.

    Hot search paths operate on boards produced by :func:`parse_board` and
    :func:`apply_move`, so validation is deliberately exposed at the boundary
    instead of rescanning all 25 cells during every generated search node.
    """
    try:
        length = len(board)
    except TypeError as exc:
        raise ValueError("board must be a finite sequence of cell symbols") from exc

    if n is None:
        n = isqrt(length)
    _validate_size(n)
    if length != n * n:
        raise ValueError(
            f"board has {length} cells; expected exactly {n * n} for {n}x{n}"
        )

    unknown = set(board) - VALID_SYMBOLS
    if unknown:
        raise ValueError(f"board contains unknown symbols: {sorted(unknown)!r}")
    return n


def parse_board(s: str):
    """Parse and validate the server's slash-separated square board string."""
    if not isinstance(s, str) or not s:
        raise ValueError("board must be a non-empty slash-separated string")
    rows = s.split("/")
    n = len(rows)
    _validate_size(n)
    if any(len(row) != n for row in rows):
        raise ValueError(
            f"board must be square: received {n} rows with widths "
            f"{[len(row) for row in rows]!r}"
        )
    board = tuple(ch for row in rows for ch in row)
    validate_board(board, n)
    return board, n


def board_to_str(board, n: int) -> str:
    validate_board(board, n)
    return "/".join("".join(board[r * n : (r + 1) * n]) for r in range(n))


def label(col: int, board_row: int, n: int) -> str:
    """Convert a top-to-bottom board row into the server's bottom-up rank."""
    _validate_size(n)
    if not (0 <= col < n and 0 <= board_row < n):
        raise ValueError(f"cell ({col}, {board_row}) lies outside a {n}x{n} board")
    return chr(ord("A") + col) + str(n - board_row)


def parse_label(s: str, n: int):
    """Convert a server coordinate into ``(column, top-down board row)``."""
    _validate_size(n)
    if not isinstance(s, str) or len(s) < 2 or not s[1:].isdigit():
        raise ValueError(f"invalid {n}x{n} coordinate: {s!r}")
    col = ord(s[0].upper()) - ord("A")
    rank = int(s[1:])
    if not (0 <= col < n and 1 <= rank <= n):
        raise ValueError(f"invalid {n}x{n} coordinate: {s!r}")
    return col, n - rank


def idx(col: int, row: int, n: int) -> int:
    return row * n + col


def other(color: str) -> str:
    _validate_color(color)
    return "black" if color == "white" else "white"


def _home_board_row(n: int, color: str, home_row) -> int:
    _validate_color(color)
    try:
        row = home_row[color]
    except (KeyError, TypeError) as exc:
        raise ValueError(f"missing home row for {color!r}") from exc
    row = row if row >= 0 else n + row
    if not 0 <= row < n:
        raise ValueError(f"invalid home row {home_row[color]!r} for {color} on {n}x{n}")
    return row


def goal_square(n: int, color: str, home_row=DEFAULT_HOME_ROW) -> str:
    _validate_size(n)
    return label((n - 1) // 2, _home_board_row(n, color, home_row), n)


def infer_home_rows(board, n: int):
    """Infer colour orientation when both extreme rows are unambiguous."""
    validate_board(board, n)

    def row_colors(r):
        return {
            COLOR[board[idx(c, r, n)]]
            for c in range(n)
            if board[idx(c, r, n)] != EMPTY
        }

    top, bottom = row_colors(0), row_colors(n - 1)
    if top == {"black"} and bottom == {"white"}:
        return {"black": 0, "white": n - 1}
    if top == {"white"} and bottom == {"black"}:
        return {"black": n - 1, "white": 0}
    return dict(DEFAULT_HOME_ROW)


def is_any_goal(n: int, pos: str, home_row=DEFAULT_HOME_ROW) -> bool:
    return pos in (
        goal_square(n, "black", home_row),
        goal_square(n, "white", home_row),
    )


def creates_threat(n: int, mover_color: str, to: str, home_row=DEFAULT_HOME_ROW) -> bool:
    """Return whether ``mover_color`` has entered the opponent's goal."""
    return to == goal_square(n, other(mover_color), home_row)


def goal_occupant(board, n: int, goal_owner: str, home_row=DEFAULT_HOME_ROW):
    """Return the face-aware piece symbol on ``goal_owner``'s goal, or ``None``."""
    square = goal_square(n, goal_owner, home_row)
    piece = board[idx(*parse_label(square, n), n)]
    return None if piece == EMPTY else piece


def current_threat(board, n: int, side_to_move: str, home_row=DEFAULT_HOME_ROW):
    """Return the enemy colour occupying the side-to-move's goal, if any."""
    piece = goal_occupant(board, n, side_to_move, home_row)
    if piece is not None and COLOR[piece] != side_to_move:
        return COLOR[piece]
    return None


def survived_goal_winner(board, n: int, side_to_move: str, home_row=DEFAULT_HOME_ROW):
    """Return ``side_to_move`` if its goal piece survived the opponent's turn.

    This timing is intentional: an enemy occupying the friendly goal is only a
    current threat.  A player's own piece on the opponent goal when that same
    player gets the turn again has survived the complete defensive turn and is
    therefore already the winner.
    """
    opponent_goal_piece = goal_occupant(board, n, other(side_to_move), home_row)
    if opponent_goal_piece is not None and COLOR[opponent_goal_piece] == side_to_move:
        return side_to_move
    return None


def infer_pending(board, n: int, home_row=DEFAULT_HOME_ROW):
    """Compatibility helper: infer any unanswered goal attacker from the board."""
    for defender in ("black", "white"):
        attacker = current_threat(board, n, defender, home_row)
        if attacker is not None:
            return attacker
    return None


@dataclass(frozen=True, slots=True)
class Move:
    frm: str
    to: str


def legal_moves(board, n: int, color: str, home_row=DEFAULT_HOME_ROW):
    """Generate every rule-legal move, including losing non-recaptures.

    A slider may pass only through empty cells.  The first occupied cell stops
    the ray and is capturable only when it is an enemy on either goal.
    """
    _validate_color(color)
    goal_indices = {
        idx(*parse_label(goal_square(n, owner, home_row), n), n)
        for owner in ("black", "white")
    }
    moves = []
    for row in range(n):
        for col in range(n):
            piece = board[idx(col, row, n)]
            if piece == EMPTY or COLOR[piece] != color:
                continue
            directions = PLUS_DIRS if MODE[piece] == "plus" else CROSS_DIRS
            source = label(col, row, n)
            for dc, dr in directions:
                cx, cy = col, row
                while True:
                    cx, cy = cx + dc, cy + dr
                    if not (0 <= cx < n and 0 <= cy < n):
                        break
                    target_index = idx(cx, cy, n)
                    target = board[target_index]
                    if target == EMPTY:
                        moves.append(Move(source, label(cx, cy, n)))
                        continue
                    if target_index in goal_indices and COLOR[target] != color:
                        moves.append(Move(source, label(cx, cy, n)))
                    break
    return moves


def legal_recaptures(
    board,
    n: int,
    side_to_move: str,
    home_row=DEFAULT_HOME_ROW,
    *,
    moves=None,
):
    """Return legal moves that remove the enemy currently on the friendly goal."""
    if current_threat(board, n, side_to_move, home_row) is None:
        return []
    friendly_goal = goal_square(n, side_to_move, home_row)
    if moves is None:
        moves = legal_moves(board, n, side_to_move, home_row)
    return [
        move
        for move in moves
        if move.to == friendly_goal
    ]


def survival_moves(
    board,
    n: int,
    side_to_move: str,
    home_row=DEFAULT_HOME_ROW,
    *,
    moves=None,
):
    """Select moves that avoid an immediate survived-goal loss.

    This is a search-policy selection, not legal move generation.  When a goal
    threat exists, only legal recaptures survive.  If none exist, the returned
    list is empty even though losing non-recaptures may remain rule-legal.
    """
    if moves is None:
        moves = legal_moves(board, n, side_to_move, home_row)
    if current_threat(board, n, side_to_move, home_row) is None:
        return moves
    friendly_goal = goal_square(n, side_to_move, home_row)
    return [move for move in moves if move.to == friendly_goal]


def turn_moves(board, n: int, color: str, pending=None, home_row=DEFAULT_HOME_ROW):
    """Backward-compatible alias for :func:`survival_moves`.

    ``pending`` is intentionally ignored. Goal status is derived from the board
    plus the side to move. Search and adapters will migrate to the explicit APIs
    in their dedicated phases.
    """
    return survival_moves(board, n, color, home_row)


def _move_indices(board, n: int, move: Move):
    from_col, from_row = parse_label(move.frm, n)
    to_col, to_row = parse_label(move.to, n)
    from_index = idx(from_col, from_row, n)
    to_index = idx(to_col, to_row, n)
    piece = board[from_index]
    if piece == EMPTY:
        raise ValueError(f"cannot move from empty square {move.frm}")
    if piece not in COLOR:
        raise ValueError(f"unknown piece {piece!r} on {move.frm}")
    return from_index, to_index, piece


def apply_generated_move(board, n: int, move: Move):
    """Fast apply for a move already returned by :func:`legal_moves`.

    Search uses this boundary so it does not regenerate the legal list merely
    to re-check a move selected from that same list. External callers should
    use :func:`apply_move`, which rejects illegal movement and captures.
    """
    from_index, to_index, piece = _move_indices(board, n, move)

    flipped_mode = "cross" if MODE[piece] == "plus" else "plus"
    flipped_piece = CHAR[(COLOR[piece], flipped_mode)]
    result = list(board)
    result[from_index] = EMPTY
    result[to_index] = flipped_piece
    return tuple(result)


def apply_move(board, n: int, move: Move, home_row=DEFAULT_HOME_ROW):
    """Validate and apply an external move immutably.

    The surviving mover flips exactly once. If the destination is an occupied
    goal, overwriting it removes the captured enemy; all other occupied cells
    remain blockers because such a move is rejected before application.
    """
    validate_board(board, n)
    _, _, piece = _move_indices(board, n, move)
    if move not in legal_moves(board, n, COLOR[piece], home_row):
        raise ValueError(f"illegal {COLOR[piece]} move: {move.frm}->{move.to}")
    return apply_generated_move(board, n, move)


def terminal_winner_at_turn_start(
    board, n: int, side_to_move: str, home_row=DEFAULT_HOME_ROW
):
    """Return an exact winner known before ``side_to_move`` chooses a move.

    Survived-goal victory is deliberately checked before immobilization. A
    current goal threat is not resolved here because the defender still owns a
    legal turn and may recapture.
    """
    winner = survived_goal_winner(board, n, side_to_move, home_row)
    if winner is not None:
        return winner
    if not legal_moves(board, n, side_to_move, home_row):
        return other(side_to_move)
    return None


def next_pending(n: int, mover: str, move: Move, home_row=DEFAULT_HOME_ROW):
    """Legacy compatibility helper; new code derives threats from the board."""
    return mover if creates_threat(n, mover, move.to, home_row) else None


if __name__ == "__main__":
    board, n = parse_board(SETUP[5])
    assert len(legal_moves(board, n, "white")) == 16
    assert all(parse_label(label(c, r, n), n) == (c, r) for r in range(n) for c in range(n))
    print("engine.py self-check: all assertions passed")
