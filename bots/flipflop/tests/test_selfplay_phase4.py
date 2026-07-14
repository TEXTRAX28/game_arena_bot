import contextlib
import io
import random
import sys
import unittest
from pathlib import Path


MODULE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE_DIR))

from engine import Move, SETUP, legal_moves, parse_board  # noqa: E402
from selfplay import (  # noqa: E402
    GameResult,
    LeagueRow,
    PolicyDecision,
    format_report,
    parse_args,
    play_game,
    random_policy,
    run_league,
    search_policy,
    validate_time_budget,
)


class SelfPlayTests(unittest.TestCase):
    def test_5x5_uses_size_specific_setup_and_board_history(self):
        unused = random_policy(random.Random(1))
        result = play_game(unused, unused, size=5, max_plies=0)
        board, _ = parse_board(SETUP[5])
        self.assertEqual(5, result.size)
        self.assertEqual("ply_limit", result.termination)
        self.assertIn((board, 1), result.history)

    def test_illegal_policy_output_is_rejected(self):
        def illegal(*args):
            return PolicyDecision(Move("A1", "A1"))

        with self.assertRaisesRegex(ValueError, "non-legal move"):
            play_game(illegal, illegal, size=5, max_plies=1)

    def test_board_only_third_repetition_is_exact_draw(self):
        cycle = (
            Move("C2", "B2"),
            Move("A2", "A1"),
            Move("B2", "C1"),
            Move("A1", "B2"),
            Move("C1", "B1"),
            Move("B2", "B3"),
            Move("B1", "C2"),
            Move("B3", "A2"),
        )
        white_moves = cycle[0::2]
        black_moves = cycle[1::2]
        calls = {"white": 0, "black": 0}

        def scripted(color, moves):
            def policy(*args):
                index = calls[color]
                calls[color] += 1
                return PolicyDecision(moves[index % len(moves)])
            return policy

        result = play_game(
            scripted("white", white_moves),
            scripted("black", black_moves),
            size=3,
            max_plies=20,
            initial_board="ooo/aox/ooo",
        )
        self.assertEqual("repetition", result.termination)
        self.assertEqual(16, result.plies)
        initial, _ = parse_board("ooo/aox/ooo")
        self.assertIn((initial, 3), result.history)

    def test_seeded_league_is_deterministic_and_plays_both_colours(self):
        first = run_league(5, 1, 0, 17, max_plies=4)
        second = run_league(5, 1, 0, 17, max_plies=4)

        def stable(rows):
            return [
                (
                    row.baseline,
                    row.full_color,
                    row.wins,
                    row.draws,
                    row.losses,
                    row.plies,
                    row.completed_depth,
                    row.nodes,
                    row.tt_hits,
                    row.cutoffs,
                )
                for row in rows
            ]

        self.assertEqual(stable(first), stable(second))
        for baseline in ("random", "greedy", "shallow"):
            colors = {row.full_color for row in first if row.baseline == baseline}
            self.assertEqual({"white", "black"}, colors)
        report = format_report(first)
        for label in ("W/D/L", "avg_plies", "depth_sum", "nodes", "tt_hits", "cutoffs", "elapsed_ms"):
            self.assertIn(label, report)

    def test_search_policy_returns_legal_move_and_telemetry(self):
        board, n = parse_board(SETUP[5])
        legal = tuple(legal_moves(board, n, "white"))
        history = {board: 1}
        decision = search_policy(0)(
            board,
            n,
            "white",
            {"black": 0, "white": 4},
            history,
            legal,
        )
        self.assertIn(decision.move, legal)
        self.assertEqual(0, decision.completed_depth)
        self.assertGreater(decision.elapsed_ns, 0)
        self.assertGreaterEqual(decision.nodes, 0)

    def test_time_budget_is_finite_and_non_negative_at_all_boundaries(self):
        self.assertEqual(0.25, validate_time_budget("0.25"))
        for value in (-1, "nan", "inf", "-inf", "secret-text"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "finite non-negative") as caught:
                    validate_time_budget(value)
                self.assertNotIn(str(value), str(caught.exception))
                with self.assertRaisesRegex(ValueError, "finite non-negative"):
                    search_policy(value)
                with self.assertRaisesRegex(ValueError, "finite non-negative"):
                    run_league(5, 1, value, 1, max_plies=1)

        for value in ("-1", "nan", "inf", "-inf", "secret-text"):
            with self.subTest(cli_value=value):
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit):
                    parse_args(["5", "1", value, "1"])
                message = stderr.getvalue()
                self.assertIn("finite non-negative", message)
                self.assertNotIn("secret-text", message)

    def test_league_row_counts_only_full_actor_for_labeled_color(self):
        full_white = PolicyDecision(
            Move("A1", "A2"),
            completed_depth=3,
            nodes=10,
            tt_hits=4,
            cutoffs=2,
            elapsed_ns=100,
            actor="full",
            policy="full",
            color="white",
        )
        shallow_black = PolicyDecision(
            Move("A3", "A2"),
            completed_depth=9,
            nodes=999,
            tt_hits=888,
            cutoffs=777,
            elapsed_ns=10_000,
            actor="baseline",
            policy="shallow",
            color="black",
        )
        result = GameResult(
            winner="white",
            plies=2,
            termination="goal",
            size=3,
            moves=(full_white.move, shallow_black.move),
            history=(),
            decisions=(full_white, shallow_black),
        )
        row = LeagueRow("shallow", "white")
        row.add(result)
        self.assertEqual((3, 10, 4, 2, 100), (
            row.completed_depth,
            row.nodes,
            row.tt_hits,
            row.cutoffs,
            row.elapsed_ns,
        ))


if __name__ == "__main__":
    unittest.main()
