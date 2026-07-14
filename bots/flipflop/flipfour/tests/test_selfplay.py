import contextlib
import io
import random
import sys
import unittest
from pathlib import Path


MODULE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE_DIR))

from engine import HAND, PLUS, WHITE, Action, EMPTY_STATE, State, legal_actions  # noqa: E402
from selfplay import (  # noqa: E402
    PolicyDecision,
    format_report,
    greedy_policy,
    parse_args,
    play_game,
    random_policy,
    run_league,
    run_random_fuzz,
    search_policy,
    validate_max_plies,
    validate_time_budget,
)


class GameRunnerTests(unittest.TestCase):
    def test_ply_limit_is_explicitly_offline_not_an_official_draw_rule(self):
        unused = random_policy(random.Random(1))
        result = play_game(unused, unused, max_plies=0)
        self.assertEqual("offline_ply_limit", result.termination)
        self.assertIsNone(result.winner)
        self.assertEqual(0, result.plies)
        self.assertEqual(EMPTY_STATE, result.final_state)

    def test_illegal_policy_action_is_rejected(self):
        def illegal(*args):
            return PolicyDecision(Action(HAND, "A1", "bad-face"))

        with self.assertRaisesRegex(ValueError, "non-legal action"):
            play_game(illegal, illegal, max_plies=1)

    def test_existing_winning_state_terminates_without_calling_policy(self):
        white_line = sum(1 << index for index in range(4))
        won = State(white=white_line, turn="black")

        def unused(*args):
            self.fail("policy should not be called")

        result = play_game(unused, unused, initial_state=won)
        self.assertEqual((WHITE, "four_in_a_row", 0), (
            result.winner, result.termination, result.plies
        ))

    def test_seeded_random_games_are_reproducible(self):
        def moves(seed):
            result = play_game(
                random_policy(random.Random(seed)),
                random_policy(random.Random(seed + 1)),
                max_plies=12,
            )
            return result.moves

        self.assertEqual(moves(9), moves(9))


class PolicyAndLeagueTests(unittest.TestCase):
    def test_all_policy_levels_return_legal_actions_and_telemetry(self):
        actions = legal_actions(EMPTY_STATE)
        policies = (
            random_policy(random.Random(1)),
            greedy_policy(random.Random(1)),
            search_policy(0, shallow=True, actor="baseline"),
            search_policy(0, actor="full"),
        )
        for policy in policies:
            with self.subTest(policy=policy):
                decision = policy(EMPTY_STATE, actions)
                self.assertIn(decision.action, actions)
                self.assertGreaterEqual(decision.completed_depth, 0)
                self.assertGreaterEqual(decision.nodes, 0)
                self.assertGreater(decision.elapsed_ns, 0)

    def test_greedy_takes_immediate_line_win(self):
        state = State(white=(1 << 0) | (1 << 1) | (1 << 2), turn=WHITE)
        decision = greedy_policy(random.Random(1))(state, legal_actions(state))
        self.assertEqual(Action(HAND, "D1", PLUS), decision.action)

    def test_league_schedules_every_baseline_as_both_colors(self):
        rows = run_league(1, 0, 17, max_plies=2)
        self.assertEqual(6, len(rows))
        for baseline in ("random", "greedy", "shallow"):
            self.assertEqual(
                {"white", "black"},
                {row.full_color for row in rows if row.baseline == baseline},
            )
        report = format_report(rows)
        for label in (
            "W/L/limit", "avg_plies", "depth_sum", "nodes", "tt_hits",
            "cutoffs", "extensions", "elapsed_ms",
        ):
            self.assertIn(label, report)

    def test_random_fuzz_keeps_every_recorded_action_legal(self):
        results = run_random_fuzz(games=3, seed=5, max_plies=15)
        self.assertEqual(3, len(results))
        for result in results:
            state = EMPTY_STATE
            for action in result.moves:
                self.assertIn(action, legal_actions(state))
                from engine import apply_action
                state = apply_action(state, action)


class ValidationTests(unittest.TestCase):
    def test_time_and_ply_limits_validate_all_boundaries(self):
        self.assertEqual(0.25, validate_time_budget("0.25"))
        self.assertEqual(0, validate_max_plies(0))
        for value in (True, -1, "nan", "inf", "-inf", "secret"):
            with self.subTest(value=value), self.assertRaisesRegex(
                ValueError, "finite non-negative"
            ):
                validate_time_budget(value)
        for value in (True, -1, 1.5, "3"):
            with self.subTest(value=value), self.assertRaisesRegex(
                ValueError, "non-negative integer"
            ):
                validate_max_plies(value)

    def test_cli_is_fixed_5x5_and_accepts_optional_max_plies(self):
        args = parse_args(["2", "0.1", "17"])
        self.assertEqual((2, 0.1, 17, 100), (
            args.games, args.seconds, args.seed, args.max_plies
        ))
        args = parse_args(["2", "0", "17", "30"])
        self.assertEqual(30, args.max_plies)
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit):
            parse_args(["5", "1", "0.1", "17"])


if __name__ == "__main__":
    unittest.main()
