"""Seeded, size-aware offline FlipFlop league runner.

The seed fixes RNG choices. Positive wall-clock search budgets can still vary
completed depth and telemetry between runs.
"""

import argparse
from collections import Counter
from dataclasses import dataclass, replace
import math
import random
import sys
import time

from engine import (
    Move,
    SETUP,
    apply_generated_move,
    infer_home_rows,
    legal_moves,
    other,
    parse_board,
    survived_goal_winner,
    survival_moves,
)
from greedy import greedy_move
from search import SearchStats, best_move


@dataclass(frozen=True, slots=True)
class PolicyDecision:
    move: Move | None
    completed_depth: int = 0
    nodes: int = 0
    tt_hits: int = 0
    cutoffs: int = 0
    elapsed_ns: int = 0
    actor: str = "unspecified"
    policy: str = "unspecified"
    color: str = ""


@dataclass(frozen=True, slots=True)
class GameResult:
    winner: str | None
    plies: int
    termination: str
    size: int
    moves: tuple[Move, ...]
    history: tuple[tuple[tuple[str, ...], int], ...]
    decisions: tuple[PolicyDecision, ...]


@dataclass(slots=True)
class LeagueRow:
    baseline: str
    full_color: str
    wins: int = 0
    draws: int = 0
    losses: int = 0
    games: int = 0
    plies: int = 0
    completed_depth: int = 0
    nodes: int = 0
    tt_hits: int = 0
    cutoffs: int = 0
    elapsed_ns: int = 0

    def add(self, result: GameResult) -> None:
        self.games += 1
        self.plies += result.plies
        if result.winner is None:
            self.draws += 1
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
            self.elapsed_ns += decision.elapsed_ns


def _history_snapshot(history):
    return tuple(sorted((board, count) for board, count in history.items()))


def play_game(
    white_policy,
    black_policy,
    *,
    size=5,
    max_plies=150,
    initial_board=None,
):
    if size not in SETUP:
        raise ValueError("size must be exactly 3 or 5")
    board, parsed_size = parse_board(SETUP[size] if initial_board is None else initial_board)
    if parsed_size != size:
        raise ValueError("initial board size does not match requested size")
    home_row = infer_home_rows(board, size)
    policies = {"white": white_policy, "black": black_policy}
    history = Counter()
    turn = "white"
    played_moves = []
    decisions = []

    for _ in range(max_plies + 1):
        history[board] += 1
        winner = survived_goal_winner(board, size, turn, home_row)
        if winner is not None:
            return GameResult(
                winner, len(played_moves), "goal", size, tuple(played_moves),
                _history_snapshot(history), tuple(decisions)
            )
        if history[board] >= 3:
            return GameResult(
                None, len(played_moves), "repetition", size, tuple(played_moves),
                _history_snapshot(history), tuple(decisions)
            )
        rule_moves = legal_moves(board, size, turn, home_row)
        if not rule_moves:
            return GameResult(
                other(turn), len(played_moves), "immobilization", size,
                tuple(played_moves), _history_snapshot(history), tuple(decisions)
            )
        if len(played_moves) >= max_plies:
            return GameResult(
                None, len(played_moves), "ply_limit", size, tuple(played_moves),
                _history_snapshot(history), tuple(decisions)
            )

        started = time.perf_counter_ns()
        decision = policies[turn](
            board, size, turn, home_row, history.copy(), tuple(rule_moves)
        )
        elapsed = time.perf_counter_ns() - started
        if isinstance(decision, Move):
            decision = PolicyDecision(decision, elapsed_ns=elapsed)
        elif decision.elapsed_ns == 0:
            decision = PolicyDecision(
                decision.move,
                decision.completed_depth,
                decision.nodes,
                decision.tt_hits,
                decision.cutoffs,
                elapsed,
                decision.actor,
                decision.policy,
                decision.color,
            )
        decision = replace(decision, color=turn)
        if decision.move not in rule_moves:
            raise ValueError(
                f"{turn} policy returned non-legal move {decision.move!r}"
            )
        decisions.append(decision)
        played_moves.append(decision.move)
        board = apply_generated_move(board, size, decision.move)
        turn = other(turn)


def random_policy(rng, *, actor="baseline"):
    def policy(board, n, turn, home_row, history, rule_moves):
        surviving = survival_moves(
            board, n, turn, home_row, moves=rule_moves
        )
        candidates = surviving or list(rule_moves)
        return PolicyDecision(
            rng.choice(candidates), actor=actor, policy="random"
        )

    return policy


def greedy_policy(rng, *, actor="baseline"):
    def policy(board, n, turn, home_row, history, rule_moves):
        move = greedy_move(board, n, turn, None, home_row, rng=rng)
        if move not in rule_moves:
            move = list(rule_moves)[0]
        return PolicyDecision(move, actor=actor, policy="greedy")

    return policy


def validate_time_budget(value) -> float:
    try:
        budget = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("time budget must be a finite non-negative number") from exc
    if not math.isfinite(budget) or budget < 0:
        raise ValueError("time budget must be a finite non-negative number")
    return budget


def search_policy(time_budget, *, max_depth=60, actor="search", policy_name="search"):
    time_budget = validate_time_budget(time_budget)
    def policy(board, n, turn, home_row, history, rule_moves):
        stats = SearchStats()
        started = time.perf_counter_ns()
        move, _, depth = best_move(
            board,
            n,
            turn,
            None,
            home_row,
            time_budget=time_budget,
            max_depth=max_depth,
            root_moves=rule_moves,
            known_history=history,
            stats=stats,
        )
        if move not in rule_moves:
            surviving = survival_moves(
                board, n, turn, home_row, moves=rule_moves
            )
            move = (surviving or list(rule_moves))[0]
        return PolicyDecision(
            move,
            completed_depth=depth,
            nodes=stats.nodes,
            tt_hits=stats.tt_hits,
            cutoffs=stats.beta_cutoffs + stats.tt_cutoffs,
            elapsed_ns=time.perf_counter_ns() - started,
            actor=actor,
            policy=policy_name,
        )

    return policy


def run_league(size=5, games_per_colour=1, budget=0.01, seed=0, max_plies=80):
    if size not in SETUP:
        raise ValueError("size must be exactly 3 or 5")
    if games_per_colour < 1:
        raise ValueError("games_per_colour must be positive")
    budget = validate_time_budget(budget)
    master = random.Random(seed)
    rows = []
    for baseline in ("random", "greedy", "shallow"):
        for full_color in ("white", "black"):
            row = LeagueRow(baseline, full_color)
            for _ in range(games_per_colour):
                rng = random.Random(master.randrange(2**63))
                if baseline == "random":
                    opponent = random_policy(rng, actor="baseline")
                elif baseline == "greedy":
                    opponent = greedy_policy(rng, actor="baseline")
                else:
                    opponent = search_policy(
                        budget,
                        max_depth=2,
                        actor="baseline",
                        policy_name="shallow",
                    )
                full = search_policy(
                    budget, actor="full", policy_name="full"
                )
                white = full if full_color == "white" else opponent
                black = full if full_color == "black" else opponent
                row.add(
                    play_game(
                        white,
                        black,
                        size=size,
                        max_plies=max_plies,
                    )
                )
            rows.append(row)
    return rows


def format_report(rows):
    lines = []
    for row in rows:
        games = max(1, row.games)
        lines.append(
            f"{row.baseline:7} full={row.full_color:5} "
            f"W/D/L={row.wins}/{row.draws}/{row.losses} "
            f"avg_plies={row.plies / games:.1f} depth_sum={row.completed_depth} "
            f"nodes={row.nodes} tt_hits={row.tt_hits} cutoffs={row.cutoffs} "
            f"elapsed_ms={row.elapsed_ns / 1_000_000:.1f}"
        )
    return "\n".join(lines)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("size", type=int, choices=(3, 5))
    parser.add_argument("games", type=int, help="games per baseline per colour")

    def budget_argument(value):
        try:
            return validate_time_budget(value)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(str(exc)) from exc

    parser.add_argument("budget", type=budget_argument, help="search seconds per move")
    parser.add_argument("seed", type=int)
    arguments = list(sys.argv[1:] if argv is None else argv)
    if len(arguments) >= 3 and arguments[2].startswith("-"):
        # Without this marker, argparse mistakes values such as "-inf" for an
        # option and emits a misleading missing-seed error.
        arguments.insert(2, "--")
    return parser.parse_args(arguments)


def main(argv=None):
    args = parse_args(argv)
    rows = run_league(args.size, args.games, args.budget, args.seed)
    print(format_report(rows))


if __name__ == "__main__":
    main()
