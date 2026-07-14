"""Seeded 5x5 offline self-play and baseline league for FlipFour.

The ply limit is an offline safety outcome only. It is not asserted to be an
official FlipFour draw rule.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, replace
import math
import random
import sys
import time

try:
    from . import search
    from .engine import (
        BLACK,
        EMPTY_STATE,
        WHITE,
        Action,
        State,
        apply_action,
        legal_actions,
        other,
        winner,
    )
except ImportError:  # pragma: no cover - direct script execution
    import search
    from engine import (
        BLACK,
        EMPTY_STATE,
        WHITE,
        Action,
        State,
        apply_action,
        legal_actions,
        other,
        winner,
    )


DEFAULT_MAX_PLIES = 100


@dataclass(frozen=True, slots=True)
class PolicyDecision:
    action: Action | None
    value: int = 0
    completed_depth: int = 0
    nodes: int = 0
    tt_hits: int = 0
    cutoffs: int = 0
    extensions: int = 0
    elapsed_ns: int = 0
    actor: str = "unspecified"
    policy: str = "unspecified"
    color: str = ""


@dataclass(frozen=True, slots=True)
class GameResult:
    winner: str | None
    plies: int
    termination: str
    final_state: State
    moves: tuple[Action, ...]
    decisions: tuple[PolicyDecision, ...]


@dataclass(slots=True)
class LeagueRow:
    baseline: str
    full_color: str
    wins: int = 0
    offline_limits: int = 0
    losses: int = 0
    games: int = 0
    plies: int = 0
    completed_depth: int = 0
    nodes: int = 0
    tt_hits: int = 0
    cutoffs: int = 0
    extensions: int = 0
    elapsed_ns: int = 0

    def add(self, result: GameResult) -> None:
        self.games += 1
        self.plies += result.plies
        if result.termination == "offline_ply_limit":
            self.offline_limits += 1
        elif result.winner == self.full_color:
            self.wins += 1
        else:
            self.losses += 1
        for decision in result.decisions:
            if decision.actor != "full" or decision.color != self.full_color:
                continue
            self.completed_depth += decision.completed_depth
            self.nodes += decision.nodes
            self.tt_hits += decision.tt_hits
            self.cutoffs += decision.cutoffs
            self.extensions += decision.extensions
            self.elapsed_ns += decision.elapsed_ns


def validate_time_budget(value) -> float:
    if isinstance(value, bool):
        raise ValueError("time budget must be a finite non-negative number")
    try:
        budget = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("time budget must be a finite non-negative number") from exc
    if not math.isfinite(budget) or budget < 0:
        raise ValueError("time budget must be a finite non-negative number")
    return budget


def validate_positive_count(value, name="count") -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer")
    return value


def validate_max_plies(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("max_plies must be a non-negative integer")
    return value


def play_game(
    white_policy,
    black_policy,
    *,
    max_plies=DEFAULT_MAX_PLIES,
    initial_state=EMPTY_STATE,
) -> GameResult:
    """Play one exact-rules game with an explicitly offline move limit."""
    max_plies = validate_max_plies(max_plies)
    if not isinstance(initial_state, State):
        raise ValueError("initial_state must be a FlipFour State")
    policies = {WHITE: white_policy, BLACK: black_policy}
    state = initial_state
    moves = []
    decisions = []

    while True:
        found_winner = winner(state)
        if found_winner is not None:
            return GameResult(
                found_winner,
                len(moves),
                "four_in_a_row",
                state,
                tuple(moves),
                tuple(decisions),
            )
        if len(moves) >= max_plies:
            return GameResult(
                None,
                len(moves),
                "offline_ply_limit",
                state,
                tuple(moves),
                tuple(decisions),
            )

        actions = legal_actions(state)
        if not actions:
            raise RuntimeError(
                "reachable nonterminal state has no legal action; no official "
                "immobilization result is defined"
            )
        started = time.perf_counter_ns()
        decision = policies[state.turn](state, actions)
        elapsed = time.perf_counter_ns() - started
        if isinstance(decision, Action):
            decision = PolicyDecision(decision, elapsed_ns=elapsed)
        elif not isinstance(decision, PolicyDecision):
            raise ValueError("policy must return Action or PolicyDecision")
        elif decision.elapsed_ns == 0:
            decision = replace(decision, elapsed_ns=elapsed)
        decision = replace(decision, color=state.turn)
        if decision.action not in actions:
            raise ValueError(
                f"{state.turn} policy returned non-legal action {decision.action!r}"
            )
        decisions.append(decision)
        moves.append(decision.action)
        state = apply_action(state, decision.action)


def random_policy(rng: random.Random, *, actor="baseline"):
    def policy(state, actions):
        started = time.perf_counter_ns()
        return PolicyDecision(
            rng.choice(actions),
            elapsed_ns=max(1, time.perf_counter_ns() - started),
            actor=actor,
            policy="random",
        )

    return policy


def greedy_policy(rng: random.Random, *, actor="baseline"):
    """One-ply line/threat policy with seeded tie-breaking."""
    def policy(state, actions):
        started = time.perf_counter_ns()
        immediate = search.winning_actions(state, actions)
        candidates = immediate or actions
        if not immediate:
            opponent = State(state.white, state.black, state.plus, other(state.turn))
            if search.winning_actions(opponent, limit=1):
                blocks = tuple(
                    action
                    for action in actions
                    if not search.winning_actions(
                        apply_action(state, action), limit=1
                    )
                )
                if blocks:
                    candidates = blocks
        scored = []
        for action in candidates:
            child = apply_action(state, action)
            value = (
                search.MATE_SCORE - 1
                if winner(child) == state.turn
                else -search.evaluate(child)
            )
            scored.append((value, action))
        best = max(value for value, _ in scored)
        tied = sorted(
            (action for value, action in scored if value == best),
            key=search._action_key,
        )
        return PolicyDecision(
            rng.choice(tied),
            value=best,
            elapsed_ns=max(1, time.perf_counter_ns() - started),
            actor=actor,
            policy="greedy",
        )

    return policy


def _shallow_search(state, actions, seconds, stats):
    """Run the same alpha-beta core, capped at two completed plies."""
    fallback, value, depth = search.best_action(
        state, time_budget=0, root_actions=actions
    )
    if seconds == 0 or depth == 1:
        stats.completed_depth = depth
        stats.timed_out = seconds == 0 and depth == 0
        return fallback, value, depth

    ordered = tuple(sorted(set(actions), key=search._action_key))
    context = search._Context(time.monotonic() + seconds, stats, {})
    chosen = fallback
    for requested_depth in (1, 2):
        try:
            iteration_action, iteration_value = search._search_root(
                state, ordered, requested_depth, context
            )
        except search.SearchTimeout:
            stats.timed_out = True
            break
        chosen, value, depth = iteration_action, iteration_value, requested_depth
        stats.completed_depth = depth
        if abs(value) >= search.MATE_THRESHOLD:
            break
    return chosen, value, depth


def search_policy(
    seconds,
    *,
    shallow=False,
    actor="full",
    policy_name=None,
):
    seconds = validate_time_budget(seconds)
    name = policy_name or ("shallow" if shallow else "full")

    def policy(state, actions):
        stats = search.SearchStats()
        started = time.perf_counter_ns()
        if shallow:
            action, value, depth = _shallow_search(state, actions, seconds, stats)
        else:
            action, value, depth = search.best_action(
                state,
                time_budget=seconds,
                root_actions=actions,
                stats=stats,
            )
        return PolicyDecision(
            action,
            value=value,
            completed_depth=depth,
            nodes=stats.nodes,
            tt_hits=stats.tt_hits,
            cutoffs=stats.cutoffs,
            extensions=stats.extensions,
            elapsed_ns=time.perf_counter_ns() - started,
            actor=actor,
            policy=name,
        )

    return policy


def run_random_fuzz(*, games=10, seed=0, max_plies=DEFAULT_MAX_PLIES):
    """Run seeded random-v-random games as a simple state-transition fuzzer."""
    validate_positive_count(games, "games")
    validate_max_plies(max_plies)
    master = random.Random(seed)
    results = []
    for _ in range(games):
        white = random_policy(random.Random(master.randrange(2**63)))
        black = random_policy(random.Random(master.randrange(2**63)))
        results.append(play_game(white, black, max_plies=max_plies))
    return tuple(results)


def run_league(
    games_per_baseline_per_color=1,
    full_seconds=0.01,
    seed=0,
    max_plies=DEFAULT_MAX_PLIES,
):
    validate_positive_count(
        games_per_baseline_per_color, "games_per_baseline_per_color"
    )
    full_seconds = validate_time_budget(full_seconds)
    max_plies = validate_max_plies(max_plies)
    master = random.Random(seed)
    rows = []
    for baseline in ("random", "greedy", "shallow"):
        for full_color in (WHITE, BLACK):
            row = LeagueRow(baseline, full_color)
            for _ in range(games_per_baseline_per_color):
                rng = random.Random(master.randrange(2**63))
                if baseline == "random":
                    opponent = random_policy(rng)
                elif baseline == "greedy":
                    opponent = greedy_policy(rng)
                else:
                    opponent = search_policy(
                        full_seconds,
                        shallow=True,
                        actor="baseline",
                        policy_name="shallow",
                    )
                full = search_policy(full_seconds, actor="full")
                white = full if full_color == WHITE else opponent
                black = full if full_color == BLACK else opponent
                row.add(play_game(white, black, max_plies=max_plies))
            rows.append(row)
    return rows


def format_report(rows) -> str:
    lines = []
    for row in rows:
        games = max(1, row.games)
        lines.append(
            f"{row.baseline:7} full={row.full_color:5} "
            f"W/L/limit={row.wins}/{row.losses}/{row.offline_limits} "
            f"avg_plies={row.plies / games:.1f} depth_sum={row.completed_depth} "
            f"nodes={row.nodes} tt_hits={row.tt_hits} cutoffs={row.cutoffs} "
            f"extensions={row.extensions} elapsed_ms={row.elapsed_ns / 1_000_000:.1f}"
        )
    return "\n".join(lines)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)

    def positive(value):
        try:
            return validate_positive_count(int(value), "games")
        except (ValueError, TypeError) as exc:
            raise argparse.ArgumentTypeError("games must be a positive integer") from exc

    def budget(value):
        try:
            return validate_time_budget(value)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(str(exc)) from exc

    def plies(value):
        try:
            return validate_max_plies(int(value))
        except (ValueError, TypeError) as exc:
            raise argparse.ArgumentTypeError(
                "max_plies must be a non-negative integer"
            ) from exc

    parser.add_argument("games", type=positive, help="games per baseline per color")
    parser.add_argument("seconds", type=budget, help="seconds per full/shallow move")
    parser.add_argument("seed", type=int)
    parser.add_argument("max_plies", type=plies, nargs="?", default=DEFAULT_MAX_PLIES)
    arguments = list(sys.argv[1:] if argv is None else argv)
    if len(arguments) >= 2 and arguments[1].startswith("-"):
        arguments.insert(1, "--")
    return parser.parse_args(arguments)


def main(argv=None) -> None:
    args = parse_args(argv)
    rows = run_league(args.games, args.seconds, args.seed, args.max_plies)
    print(format_report(rows))


if __name__ == "__main__":
    main()
