"""Deterministic, deadline-safe alpha-beta search for FlipFour."""

from __future__ import annotations

from dataclasses import dataclass
import math
import time
from typing import Iterable

try:  # Support both ``python bot.py`` and package-style imports.
    from .engine import (
        BLACK,
        DIAGONAL_DESTINATIONS,
        ORTHOGONAL_DESTINATIONS,
        WHITE,
        WIN_MASKS,
        Action,
        State,
        apply_action,
        canonical_key,
        legal_actions,
        other,
        winner,
    )
except ImportError:  # pragma: no cover - exercised by direct script use
    from engine import (
        BLACK,
        DIAGONAL_DESTINATIONS,
        ORTHOGONAL_DESTINATIONS,
        WHITE,
        WIN_MASKS,
        Action,
        State,
        apply_action,
        canonical_key,
        legal_actions,
        other,
        winner,
    )


MATE_SCORE = 1_000_000
MATE_THRESHOLD = 900_000
EVALUATION_LIMIT = 100_000
INF = MATE_SCORE + 100_000
MAX_THREAT_EXTENSIONS = 1

EXACT = 0
LOWER = 1
UPPER = 2


class SearchTimeout(RuntimeError):
    """Internal control flow used to abandon an incomplete iteration."""


@dataclass(slots=True)
class SearchStats:
    nodes: int = 0
    cutoffs: int = 0
    tt_hits: int = 0
    tt_stores: int = 0
    extensions: int = 0
    completed_depth: int = 0
    timed_out: bool = False
    elapsed: float = 0.0


@dataclass(frozen=True, slots=True)
class _TTEntry:
    depth: int
    value: int
    flag: int


@dataclass(slots=True)
class _Context:
    deadline: float
    stats: SearchStats
    table: dict[tuple[int, int, int, str], _TTEntry]


WIN_MASKS_BY_CELL = tuple(
    tuple(mask for mask in WIN_MASKS if mask & (1 << cell))
    for cell in range(25)
)


def _check_deadline(context: _Context) -> None:
    if time.monotonic() >= context.deadline:
        raise SearchTimeout


def _state_for_turn(state: State, color: str) -> State:
    if state.turn == color:
        return state
    return State(state.white, state.black, state.plus, color)


def _action_key(action: Action) -> tuple[str, str, str]:
    return (action.from_pos, action.to_pos, "" if action.side is None else action.side)


def winning_actions(
    state: State,
    actions: Iterable[Action] | None = None,
    *,
    limit: int | None = None,
) -> tuple[Action, ...]:
    """Return legal actions that win immediately for ``state.turn``."""
    mover = state.turn
    result = []
    candidates = legal_actions(state) if actions is None else actions
    for action in candidates:
        if winner(apply_action(state, action)) == mover:
            result.append(action)
            if limit is not None and len(result) >= limit:
                break
    return tuple(result)


def _count_winning_actions(
    state: State,
    context: _Context | None,
    *,
    limit: int = 3,
) -> int:
    mover = state.turn
    count = 0
    for action in legal_actions(state):
        if context is not None:
            _check_deadline(context)
        if winner(apply_action(state, action)) == mover:
            count += 1
            if count >= limit:
                break
    return count


def _board_mobility(state: State, color: str) -> int:
    empty = state.empty
    pieces = state.pieces(color)
    total = 0
    while pieces:
        least = pieces & -pieces
        source = least.bit_length() - 1
        destinations = (
            ORTHOGONAL_DESTINATIONS[source]
            if state.plus & least
            else DIAGONAL_DESTINATIONS[source]
        )
        total += (destinations & empty).bit_count()
        pieces ^= least
    return total


def _position_features(state: State, color: str) -> tuple[int, int, int, int]:
    """Return open-line, intersection, hand-flexibility, reachability scores."""
    own = state.pieces(color)
    enemy = state.pieces(other(color))
    open_line_score = 0
    viable_masks = []
    empty_frequency = [0] * 25
    for line in WIN_MASKS:
        if line & enemy:
            continue
        viable_masks.append(line)
        count = (line & own).bit_count()
        if count == 3:
            open_line_score += 850
        elif count == 2:
            open_line_score += 120
        elif count == 1:
            open_line_score += 12
        missing = line & state.empty
        while missing:
            least = missing & -missing
            empty_frequency[least.bit_length() - 1] += 1
            missing ^= least

    intersection_score = 0
    pieces = own
    while pieces:
        least = pieces & -pieces
        cell = least.bit_length() - 1
        participation = sum(1 for line in WIN_MASKS_BY_CELL[cell] if not line & enemy)
        intersection_score += max(0, participation - 1) * 7
        pieces ^= least

    hand = state.in_hand(color)
    # Hand is useful only in proportion to currently viable, shared line cells.
    hand_score = hand * max(empty_frequency, default=0) * 4

    reachable = 0
    pieces = own
    viable_missing = 0
    for line in viable_masks:
        viable_missing |= line & state.empty
    while pieces:
        least = pieces & -pieces
        source = least.bit_length() - 1
        destinations = (
            ORTHOGONAL_DESTINATIONS[source]
            if state.plus & least
            else DIAGONAL_DESTINATIONS[source]
        )
        reachable += (destinations & viable_missing & state.empty).bit_count()
        pieces ^= least
    return open_line_score, intersection_score, hand_score, reachable * 3


def evaluate(state: State, *, context: _Context | None = None) -> int:
    """Evaluate from the side-to-move perspective, below the mate score band."""
    side = state.turn
    opponent = other(side)
    own_wins = _count_winning_actions(state, context)
    opponent_state = _state_for_turn(state, opponent)
    opponent_wins = _count_winning_actions(opponent_state, context)

    own_features = _position_features(state, side)
    opponent_features = _position_features(state, opponent)
    score = 5_000 * (own_wins - opponent_wins)
    if own_wins >= 2:
        score += 14_000
    if opponent_wins >= 2:
        score -= 14_000
    score += sum(own_features) - sum(opponent_features)
    score += _board_mobility(state, side) - _board_mobility(state, opponent)
    return max(-EVALUATION_LIMIT, min(EVALUATION_LIMIT, score))


def _is_tactical(state: State, context: _Context) -> bool:
    if _count_winning_actions(state, context, limit=1):
        return True
    opponent_state = _state_for_turn(state, other(state.turn))
    return bool(_count_winning_actions(opponent_state, context, limit=1))


def _ordered_children(
    state: State,
    actions: Iterable[Action],
    context: _Context,
) -> list[tuple[Action, State]]:
    """Order exact wins, complete blocks, and double threats first."""
    mover = state.turn
    opponent_state = _state_for_turn(state, other(mover))
    opponent_threatened = bool(
        _count_winning_actions(opponent_state, context, limit=1)
    )
    ranked = []
    for action in actions:
        _check_deadline(context)
        child = apply_action(state, action)
        child_winner = winner(child)
        if child_winner == mover:
            rank = 3_000_000
        else:
            opponent_wins_after = _count_winning_actions(child, context, limit=2)
            blocks = opponent_threatened and opponent_wins_after == 0
            mover_again = _state_for_turn(child, mover)
            future_wins = _count_winning_actions(mover_again, context, limit=2)
            rank = (
                1_000_000 * int(blocks)
                + 300_000 * int(future_wins >= 2)
                - 400_000 * opponent_wins_after
                + 10_000 * future_wins
            )
        ranked.append((-rank, _action_key(action), action, child))
    ranked.sort(key=lambda item: (item[0], item[1]))
    return [(action, child) for _, _, action, child in ranked]


def _to_table_value(value: int, ply: int) -> int:
    if value >= MATE_THRESHOLD:
        return value + ply
    if value <= -MATE_THRESHOLD:
        return value - ply
    return value


def _from_table_value(value: int, ply: int) -> int:
    if value >= MATE_THRESHOLD:
        return value - ply
    if value <= -MATE_THRESHOLD:
        return value + ply
    return value


def _negamax(
    state: State,
    depth: int,
    alpha: int,
    beta: int,
    ply: int,
    extensions_left: int,
    context: _Context,
) -> int:
    _check_deadline(context)
    context.stats.nodes += 1

    found_winner = winner(state)
    if found_winner is not None:
        return MATE_SCORE - ply if found_winner == state.turn else -MATE_SCORE + ply

    if depth <= 0:
        if extensions_left and _is_tactical(state, context):
            depth = 1
            extensions_left -= 1
            context.stats.extensions += 1
        else:
            return evaluate(state, context=context)

    actions = legal_actions(state)
    if not actions:
        # The rules specify no passing but no immobilization result. Reachable
        # normal positions have moves, so do not invent a win/loss convention.
        return evaluate(state, context=context)

    key = canonical_key(state)
    alpha_original = alpha
    entry = context.table.get(key)
    if entry is not None and entry.depth >= depth:
        context.stats.tt_hits += 1
        value = _from_table_value(entry.value, ply)
        if entry.flag == EXACT:
            return value
        if entry.flag == LOWER:
            alpha = max(alpha, value)
        else:
            beta = min(beta, value)
        if alpha >= beta:
            return value

    best = -INF
    for _, child in _ordered_children(state, actions, context):
        value = -_negamax(
            child,
            depth - 1,
            -beta,
            -alpha,
            ply + 1,
            extensions_left,
            context,
        )
        best = max(best, value)
        alpha = max(alpha, value)
        if alpha >= beta:
            context.stats.cutoffs += 1
            break

    flag = EXACT
    if best <= alpha_original:
        flag = UPPER
    elif best >= beta:
        flag = LOWER
    context.table[key] = _TTEntry(depth, _to_table_value(best, ply), flag)
    context.stats.tt_stores += 1
    return best


def _search_root(
    state: State,
    actions: tuple[Action, ...],
    depth: int,
    context: _Context,
) -> tuple[Action, int]:
    best_action = actions[0]
    best_value = -INF
    alpha = -INF
    beta = INF
    for action, child in _ordered_children(state, actions, context):
        value = -_negamax(
            child,
            depth - 1,
            -beta,
            -alpha,
            1,
            MAX_THREAT_EXTENSIONS,
            context,
        )
        if value > best_value or (
            value == best_value and _action_key(action) < _action_key(best_action)
        ):
            best_action, best_value = action, value
        alpha = max(alpha, value)
    return best_action, best_value


def best_action(
    state: State,
    *,
    time_budget: float,
    root_actions: Iterable[Action] | None = None,
    stats: SearchStats | None = None,
) -> tuple[Action, int, int]:
    """Return ``(action, value, completed_depth)`` without missing the deadline.

    ``root_actions`` restricts only the root and is used for the exact
    server/local legal intersection. A stable legal fallback is selected before
    any timed work and only a fully completed iteration may replace it.
    """
    if isinstance(time_budget, bool):
        raise ValueError("time_budget must be a finite non-negative number")
    try:
        budget = float(time_budget)
    except (TypeError, ValueError) as exc:
        raise ValueError("time_budget must be a finite non-negative number") from exc
    if not math.isfinite(budget) or budget < 0:
        raise ValueError("time_budget must be a finite non-negative number")

    local = set(legal_actions(state))
    candidates = local if root_actions is None else set(root_actions) & local
    if not candidates:
        raise ValueError("no locally legal root action")
    ordered_candidates = tuple(sorted(candidates, key=_action_key))
    fallback = ordered_candidates[0]
    result = fallback
    result_value = 0
    completed_depth = 0
    search_stats = SearchStats() if stats is None else stats
    start = time.monotonic()

    # Exact wins are cheap and take precedence even with a zero search budget.
    immediate = winning_actions(state, ordered_candidates)
    if immediate:
        result = min(immediate, key=_action_key)
        search_stats.completed_depth = 1
        search_stats.elapsed = time.monotonic() - start
        return result, MATE_SCORE - 1, 1

    # A timeout fallback must not casually ignore a one-turn loss. If the
    # opponent has an immediate win and at least one candidate removes every
    # such win, non-blocking candidates are provably inferior (our own exact
    # wins were handled above) and can be removed from the root altogether.
    opponent_now = _state_for_turn(state, other(state.turn))
    if winning_actions(opponent_now, limit=1):
        blocking = []
        for action in ordered_candidates:
            child = apply_action(state, action)
            if not winning_actions(child, limit=1):
                blocking.append(action)
        if blocking:
            ordered_candidates = tuple(sorted(blocking, key=_action_key))
            fallback = ordered_candidates[0]
            result = fallback

    if budget == 0:
        search_stats.timed_out = True
        search_stats.elapsed = time.monotonic() - start
        return result, result_value, completed_depth

    context = _Context(start + budget, search_stats, {})
    depth = 1
    while True:
        try:
            iteration_action, iteration_value = _search_root(
                state, ordered_candidates, depth, context
            )
        except SearchTimeout:
            search_stats.timed_out = True
            break
        result = iteration_action
        result_value = iteration_value
        completed_depth = depth
        search_stats.completed_depth = depth
        if abs(iteration_value) >= MATE_THRESHOLD:
            break
        depth += 1
    search_stats.elapsed = time.monotonic() - start
    return result, result_value, completed_depth


if __name__ == "__main__":
    from engine import EMPTY_STATE

    chosen, value, depth = best_action(EMPTY_STATE, time_budget=0.05)
    print(f"search.py smoke-check: {chosen=} {value=} {depth=}")
