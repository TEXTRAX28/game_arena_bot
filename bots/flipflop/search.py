"""Time-bounded, repetition-safe negamax search for FlipFlop."""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
import time

from engine import (
    COLOR,
    EMPTY,
    MODE,
    Move,
    apply_generated_move,
    current_threat,
    goal_square,
    idx,
    legal_moves,
    legal_recaptures,
    other,
    parse_label,
    survived_goal_winner,
)


WIN = 100_000
INF = WIN + 1
# Phase-2 heuristics are far below this range. Values in the mate band are
# exact terminal distances and are adjusted one point at every parent edge.
MATE_FLOOR = WIN - 1_000
HEURISTIC_LIMIT = MATE_FLOOR - 1


class SearchTimeout(Exception):
    """Abort an incomplete iteration without publishing its partial result."""


@dataclass(frozen=True, slots=True)
class TTEntry:
    depth: int
    value: int
    flag: str
    best_move: Move | None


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


@dataclass(frozen=True, slots=True)
class EvalFeatures:
    """Inspectable, non-terminal features for one colour."""

    goal_attacks: int
    goal_defenses: int
    movable_pieces: int
    capped_destinations: int
    post_flip_ready_pieces: int
    material: int


@dataclass(frozen=True, slots=True)
class EvalWeights:
    """Phase-3 starting hypotheses, to be tuned only with match evidence."""

    goal_attacks: int = 1_200
    goal_defenses: int = 400
    movable_pieces: int = 140
    capped_destinations: int = 35
    post_flip_ready_pieces: int = 220
    material: int = 50


EVAL_WEIGHTS = EvalWeights()
DESTINATIONS_PER_PIECE_CAP = 3


def _reset_stats(stats: SearchStats) -> None:
    for field in SearchStats.__dataclass_fields__:
        setattr(stats, field, 0)


def _ray_is_clear_after_move(board, n, move, target_col, target_row) -> bool:
    """Check a future ray while treating the move's source as vacated."""
    from_col, from_row = parse_label(move.frm, n)
    to_col, to_row = parse_label(move.to, n)
    delta_col, delta_row = target_col - to_col, target_row - to_row
    step_col = 0 if delta_col == 0 else (1 if delta_col > 0 else -1)
    step_row = 0 if delta_row == 0 else (1 if delta_row > 0 else -1)
    col, row = to_col + step_col, to_row + step_row
    while (col, row) != (target_col, target_row):
        if (col, row) != (from_col, from_row) and board[idx(col, row, n)] != EMPTY:
            return False
        col, row = col + step_col, row + step_row
    return True


def is_useful_post_flip_ready(board, n, move, color, home_row) -> bool:
    """Whether the moved piece's new face has a clear opponent-goal ray."""
    opponent_goal = goal_square(n, other(color), home_row)
    if move.to == opponent_goal:
        return False  # already counted as an immediate goal attack
    from_col, from_row = parse_label(move.frm, n)
    piece = board[idx(from_col, from_row, n)]
    to_col, to_row = parse_label(move.to, n)
    goal_col, goal_row = parse_label(opponent_goal, n)
    goal_piece = board[idx(goal_col, goal_row, n)]
    # Inspect occupancy after the candidate move. A friendly piece remaining
    # on the target blocks future access; an enemy on the goal is legally
    # capturable. Moving the friendly occupant away vacates the goal.
    if (
        (goal_col, goal_row) != (from_col, from_row)
        and goal_piece != EMPTY
        and COLOR[goal_piece] == color
    ):
        return False
    delta_col, delta_row = goal_col - to_col, goal_row - to_row
    flipped_mode = "cross" if MODE[piece] == "plus" else "plus"
    aligned = (
        (delta_col == 0 or delta_row == 0)
        if flipped_mode == "plus"
        else abs(delta_col) == abs(delta_row)
    )
    return aligned and _ray_is_clear_after_move(
        board, n, move, goal_col, goal_row
    )


def evaluate_features(board, n, color, home_row, *, moves=None) -> EvalFeatures:
    """Extract non-terminal features, reusing a generated move list when given."""
    if moves is None:
        moves = legal_moves(board, n, color, home_row)
    own_goal = goal_square(n, color, home_row)
    opponent_goal = goal_square(n, other(color), home_row)
    destinations_by_piece = {}
    goal_attacks = 0
    goal_defenses = 0
    post_flip_ready = set()
    for move in moves:
        destinations_by_piece[move.frm] = destinations_by_piece.get(move.frm, 0) + 1
        if move.to == opponent_goal:
            goal_attacks += 1
        if move.to == own_goal:
            goal_defenses += 1
        if is_useful_post_flip_ready(board, n, move, color, home_row):
            post_flip_ready.add(move.frm)

    return EvalFeatures(
        goal_attacks=goal_attacks,
        goal_defenses=goal_defenses,
        movable_pieces=len(destinations_by_piece),
        capped_destinations=sum(
            min(DESTINATIONS_PER_PIECE_CAP, count)
            for count in destinations_by_piece.values()
        ),
        post_flip_ready_pieces=len(post_flip_ready),
        material=sum(COLOR.get(piece) == color for piece in board),
    )


def score_feature_difference(
    mine: EvalFeatures,
    theirs: EvalFeatures,
    weights: EvalWeights = EVAL_WEIGHTS,
) -> int:
    return sum(
        getattr(weights, field) * (getattr(mine, field) - getattr(theirs, field))
        for field in EvalFeatures.__dataclass_fields__
    )


def heuristic(
    board,
    n,
    turn,
    home_row,
    *,
    my_moves=None,
    opponent_moves=None,
    weights=EVAL_WEIGHTS,
):
    """Evaluate only non-terminal features from ``turn``'s perspective."""
    opponent = other(turn)
    mine = evaluate_features(board, n, turn, home_row, moves=my_moves)
    theirs = evaluate_features(
        board, n, opponent, home_row, moves=opponent_moves
    )
    value = score_feature_difference(mine, theirs, weights)
    return max(-HEURISTIC_LIMIT, min(HEURISTIC_LIMIT, value))


def history_signature(repetitions: Mapping) -> tuple:
    """Return an exact immutable repetition context for TT identity."""
    return tuple(sorted((tuple(board), count) for board, count in repetitions.items() if count > 0))


def transposition_key(board, turn: str, repetitions: Mapping) -> tuple:
    """Build a history-safe key; piece face is already encoded in ``board``."""
    return board, turn, history_signature(repetitions)


def _negated_child_value(child_value: int) -> int:
    """Negate a child score and advance exact terminal distance by one ply."""
    value = -child_value
    if value >= MATE_FLOOR:
        return value - 1
    if value <= -MATE_FLOOR:
        return value + 1
    return value


def _child_bound(parent_bound: int) -> int:
    """Map a parent alpha/beta bound across one distance-adjusted edge."""
    if parent_bound >= MATE_FLOOR:
        return -parent_bound - 1
    if parent_bound <= -MATE_FLOOR:
        return -parent_bound + 1
    return -parent_bound


def ordered_moves(board, moves, cached_move, n, turn, home_row, threatened):
    friendly_goal = goal_square(n, turn, home_row)
    opponent_goal = goal_square(n, other(turn), home_row)
    goals = {friendly_goal, opponent_goal}

    def order_key(move):
        target_col, target_row = parse_label(move.to, n)
        is_capture = move.to in goals and board[idx(target_col, target_row, n)] != EMPTY
        return (
            0 if threatened and move.to == friendly_goal else 1,
            0 if move == cached_move else 1,
            0 if move.to == opponent_goal else 1,
            0 if is_capture else 1,
            0 if is_useful_post_flip_ready(board, n, move, turn, home_row) else 1,
            move.frm,
            move.to,
        )

    return sorted(moves, key=order_key)


def _check_deadline(deadline_ns: int | None) -> None:
    if deadline_ns is not None and time.monotonic_ns() >= deadline_ns:
        raise SearchTimeout


def negamax(
    board,
    n,
    turn,
    pending,
    home_row,
    depth,
    alpha,
    beta,
    repetitions,
    deadline_ns,
    table,
    *,
    ply=0,
    root_moves=None,
    stats=None,
):
    """Search one node.

    ``repetitions`` contains board occurrence counts *before* this node. The
    current board is added exactly once on entry and removed on exit. ``pending``
    remains only for call compatibility; threat state is derived from the board
    and side to move. ``deadline_ns`` is an absolute ``time.monotonic_ns()``
    timestamp, or ``None`` for an untimed offline search.
    """
    _check_deadline(deadline_ns)
    if stats is not None:
        stats.nodes += 1
        stats.max_ply = max(stats.max_ply, ply)

    occurrence = repetitions.get(board, 0) + 1
    repetitions[board] = occurrence
    try:
        # Official terminal order: survived goal precedes repetition and
        # immobilization, including if the winner itself has no moves.
        if survived_goal_winner(board, n, turn, home_row) is not None:
            if stats is not None:
                stats.leaves += 1
            return WIN, None

        if occurrence >= 3:
            if stats is not None:
                stats.leaves += 1
                stats.repetition_draws += 1
            return 0, None

        all_rule_moves = legal_moves(board, n, turn, home_row)
        rule_moves = all_rule_moves
        if ply == 0 and root_moves is not None:
            allowed = {(move.frm, move.to) for move in root_moves}
            rule_moves = [
                move for move in rule_moves if (move.frm, move.to) in allowed
            ]
        if not rule_moves:
            if stats is not None:
                stats.leaves += 1
            return -WIN, None

        threatened = current_threat(board, n, turn, home_row) is not None
        if threatened:
            moves = legal_recaptures(
                board, n, turn, home_row, moves=rule_moves
            )
            if not moves:
                if stats is not None:
                    stats.leaves += 1
                # Losing non-recaptures remain legal, so the attacker wins at
                # the next node rather than at this one.
                fallback = sorted(rule_moves, key=lambda move: (move.frm, move.to))[0]
                return -WIN + 1, fallback
        else:
            moves = rule_moves

        # Resolve a forced goal reply even when nominal depth is exhausted.
        if depth <= 0 and not threatened:
            if stats is not None:
                stats.leaves += 1
            return heuristic(
                board, n, turn, home_row, my_moves=all_rule_moves
            ), None
        if depth <= 0 and threatened and stats is not None:
            stats.goal_extensions += 1

        key = transposition_key(board, turn, repetitions)
        alpha_original, beta_original = alpha, beta
        if stats is not None:
            stats.tt_probes += 1
        cached = table.get(key)
        cached_move = cached.best_move if cached is not None else None
        if cached is not None:
            if stats is not None:
                stats.tt_hits += 1
            if cached.depth >= depth:
                if cached.flag == "exact":
                    if stats is not None:
                        stats.tt_cutoffs += 1
                    return cached.value, cached.best_move
                if cached.flag == "lower":
                    alpha = max(alpha, cached.value)
                elif cached.flag == "upper":
                    beta = min(beta, cached.value)
                if alpha >= beta:
                    if stats is not None:
                        stats.tt_cutoffs += 1
                    return cached.value, cached.best_move

        best_value = -INF
        best = None
        for move in ordered_moves(
            board, moves, cached_move, n, turn, home_row, threatened
        ):
            _check_deadline(deadline_ns)
            child_board = apply_generated_move(board, n, move)
            child_alpha = _child_bound(beta)
            child_beta = _child_bound(alpha)
            child_value, _ = negamax(
                child_board,
                n,
                other(turn),
                None,
                home_row,
                depth - 1,
                child_alpha,
                child_beta,
                repetitions,
                deadline_ns,
                table,
                ply=ply + 1,
                stats=stats,
            )
            value = _negated_child_value(child_value)
            if value > best_value:
                best_value, best = value, move
            alpha = max(alpha, value)
            if alpha >= beta:
                if stats is not None:
                    stats.beta_cutoffs += 1
                break

        if best_value <= alpha_original:
            flag = "upper"
        elif best_value >= beta_original:
            flag = "lower"
        else:
            flag = "exact"
        table[key] = TTEntry(depth, best_value, flag, best)
        if stats is not None:
            stats.tt_stores += 1
        return best_value, best
    finally:
        if occurrence == 1:
            repetitions.pop(board, None)
        else:
            repetitions[board] = occurrence - 1


def _root_history(board, known_history):
    """Return history before root from the public root-inclusive contract."""
    if known_history is None:
        inclusive = Counter({board: 1})
    else:
        inclusive = Counter()
        for historical_board, count in known_history.items():
            if isinstance(count, bool) or not isinstance(count, int) or count < 0:
                raise ValueError("history occurrence counts must be non-negative integers")
            if count:
                inclusive[tuple(historical_board)] = count
        if inclusive.get(board, 0) < 1:
            raise ValueError(
                "known_history must include the current root board occurrence"
            )

    before_root = inclusive.copy()
    before_root[board] -= 1
    if before_root[board] <= 0:
        del before_root[board]
    return inclusive, before_root


def best_move(
    board,
    n,
    turn,
    pending,
    home_row,
    time_budget=5.0,
    max_depth=60,
    root_moves=None,
    *,
    known_history=None,
    stats=None,
):
    """Return ``(move, value, completed_depth)`` using iterative deepening.

    ``known_history`` maps immutable board tuples to occurrence counts through
    and including ``board`` at the current root. If omitted, the root is treated
    as its first known occurrence. The caller retains ownership of the mapping;
    search never mutates it.

    A legal fallback is selected before timed search begins. Root generation is
    allowed to overrun because no legal fallback exists before it completes.
    Only a fully completed iteration may replace the published result.
    """
    # Start the budget before history preparation and all root work. Legal root
    # generation is the unavoidable overrun because a fallback cannot be
    # guaranteed until at least one rule-legal move is known.
    started_ns = time.monotonic_ns()
    budget_ns = max(0, int(float(time_budget) * 1_000_000_000))
    deadline_ns = started_ns + budget_ns
    if stats is not None:
        _reset_stats(stats)
    inclusive_history, before_root = _root_history(board, known_history)

    # Root exact outcomes are still reported under a zero budget.
    if survived_goal_winner(board, n, turn, home_row) is not None:
        if stats is not None:
            stats.nodes = stats.leaves = 1
        return None, WIN, 0
    if inclusive_history[board] >= 3:
        if stats is not None:
            stats.nodes = stats.leaves = stats.repetition_draws = 1
        return None, 0, 0

    all_rule_root = legal_moves(board, n, turn, home_row)
    rule_root = all_rule_root
    if root_moves is not None:
        allowed = {(move.frm, move.to) for move in root_moves}
        rule_root = [
            move for move in rule_root if (move.frm, move.to) in allowed
        ]
    if not rule_root:
        if stats is not None:
            stats.nodes = stats.leaves = 1
        return None, -WIN, 0

    # Preserve a rule-legal fallback even in a forced loss with no recapture.
    legal_fallback = rule_root[0]
    threatened = current_threat(board, n, turn, home_row) is not None
    search_root = (
        legal_recaptures(board, n, turn, home_row, moves=rule_root)
        if threatened
        else rule_root
    )
    if not search_root:
        if stats is not None:
            stats.nodes = stats.leaves = 1
        return legal_fallback, -WIN + 1, 0

    survival_fallback = search_root[0]
    if time.monotonic_ns() >= deadline_ns:
        return survival_fallback, 0, 0
    ordered_root = ordered_moves(
        board, search_root, None, n, turn, home_row, threatened
    )
    result_move = ordered_root[0]
    if time.monotonic_ns() >= deadline_ns:
        return result_move, 0, 0
    result_value = heuristic(
        board, n, turn, home_row, my_moves=all_rule_root
    )
    completed_depth = 0
    if time.monotonic_ns() >= deadline_ns:
        return result_move, result_value, completed_depth
    table = {}

    for depth in range(1, max(0, max_depth) + 1):
        try:
            value, move = negamax(
                board,
                n,
                turn,
                None,
                home_row,
                depth,
                -INF,
                INF,
                before_root.copy(),
                deadline_ns,
                table,
                root_moves=search_root,
                stats=stats,
            )
        except SearchTimeout:
            break
        if move is not None:
            result_move, result_value = move, value
            completed_depth = depth
        if abs(value) >= MATE_FLOOR:
            break

    return result_move, result_value, completed_depth


if __name__ == "__main__":
    from engine import DEFAULT_HOME_ROW, SETUP, parse_board

    board, n = parse_board(SETUP[3])
    stats = SearchStats()
    move, value, depth = best_move(
        board,
        n,
        "white",
        None,
        DEFAULT_HOME_ROW,
        time_budget=2.0,
        stats=stats,
    )
    assert move in legal_moves(board, n, "white", DEFAULT_HOME_ROW)
    print(
        f"3x3 start: best={move}, value={value}, completed_depth={depth}, "
        f"nodes={stats.nodes}, tt_hits={stats.tt_hits}"
    )
