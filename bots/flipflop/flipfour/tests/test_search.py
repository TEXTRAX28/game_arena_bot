import ast
import math
import sys
import unittest
from dataclasses import fields
from pathlib import Path
from unittest.mock import patch


MODULE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE_DIR))

import engine  # noqa: E402
import search  # noqa: E402


def mask(*squares):
    result = 0
    for square in squares:
        result |= 1 << engine.parse_coordinate(square)
    return result


def state_from(white=(), black=(), plus=(), turn=engine.WHITE):
    return engine.State(mask(*white), mask(*black), mask(*plus), turn)


def context():
    return search._Context(math.inf, search.SearchStats(), {})


def reference_negamax(state, depth, ply=0):
    """Small independent, unpruned oracle with no tactical extensions."""
    found = engine.winner(state)
    if found is not None:
        return (
            search.MATE_SCORE - ply
            if found == state.turn
            else -search.MATE_SCORE + ply
        )
    if depth <= 0:
        return search.evaluate(state)
    actions = engine.legal_actions(state)
    if not actions:
        return search.evaluate(state)
    return max(
        -reference_negamax(engine.apply_action(state, action), depth - 1, ply + 1)
        for action in actions
    )


def reference_root(state, actions, depth):
    scored = [
        (
            -reference_negamax(engine.apply_action(state, action), depth - 1, 1),
            action,
        )
        for action in actions
    ]
    best_value = max(value for value, _ in scored)
    best_action = min(
        (action for value, action in scored if value == best_value),
        key=search._action_key,
    )
    return best_action, best_value


class ReferenceSearchTests(unittest.TestCase):
    def setUp(self):
        self.quiet = state_from(
            white=("A1", "C2", "E3", "B5"),
            black=("E1", "D2", "A3", "D5"),
            plus=("A1", "E3", "D2", "D5"),
            turn=engine.WHITE,
        )
        self.assertIsNone(engine.winner(self.quiet))

    def test_alpha_beta_matches_unpruned_oracle_at_small_depths(self):
        for depth in (0, 1, 2):
            with self.subTest(depth=depth):
                expected = reference_negamax(self.quiet, depth)
                actual = search._negamax(
                    self.quiet,
                    depth,
                    -search.INF,
                    search.INF,
                    0,
                    0,
                    context(),
                )
                self.assertEqual(expected, actual)

    def test_root_choice_matches_unpruned_oracle(self):
        actions = tuple(
            sorted(engine.legal_actions(self.quiet), key=search._action_key)[:8]
        )
        for depth in (1, 2):
            with self.subTest(depth=depth):
                expected = reference_root(self.quiet, actions, depth)
                with patch.object(search, "MAX_THREAT_EXTENSIONS", 0):
                    actual = search._search_root(
                        self.quiet, actions, depth, context()
                    )
                self.assertEqual(expected, actual)


class TacticalAndTerminalTests(unittest.TestCase):
    def test_zero_budget_still_returns_exact_immediate_win(self):
        state = state_from(white=("A1", "B1", "C1"), turn=engine.WHITE)
        stats = search.SearchStats()
        action, value, depth = search.best_action(
            state, time_budget=0, stats=stats
        )
        self.assertEqual(engine.Action(engine.HAND, "D1", engine.PLUS), action)
        self.assertEqual(search.MATE_SCORE - 1, value)
        self.assertEqual(1, depth)
        self.assertFalse(stats.timed_out)

    def test_zero_budget_forced_block_beats_lexical_fallback(self):
        state = state_from(
            white=("A1",),
            black=("A5", "B5", "C5"),
            plus=("A1", "A5", "B5", "C5"),
            turn=engine.WHITE,
        )
        non_block = engine.Action(engine.HAND, "A2", engine.PLUS)
        block = engine.Action(engine.HAND, "D5", engine.PLUS)
        action, value, depth = search.best_action(
            state,
            time_budget=0,
            root_actions=(non_block, block),
        )
        self.assertEqual(block, action)
        self.assertEqual((0, 0), (value, depth))

    def test_terminal_scores_encode_distance(self):
        lost = state_from(
            white=("A1", "B1", "C1", "D1"), turn=engine.BLACK
        )
        won = engine.State(lost.white, lost.black, lost.plus, engine.WHITE)
        loss_at_three = search._negamax(
            lost, 4, -search.INF, search.INF, 3, 0, context()
        )
        loss_at_seven = search._negamax(
            lost, 4, -search.INF, search.INF, 7, 0, context()
        )
        win_at_three = search._negamax(
            won, 4, -search.INF, search.INF, 3, 0, context()
        )
        win_at_seven = search._negamax(
            won, 4, -search.INF, search.INF, 7, 0, context()
        )
        self.assertEqual(-search.MATE_SCORE + 3, loss_at_three)
        self.assertEqual(-search.MATE_SCORE + 7, loss_at_seven)
        self.assertEqual(search.MATE_SCORE - 3, win_at_three)
        self.assertEqual(search.MATE_SCORE - 7, win_at_seven)
        self.assertGreater(loss_at_seven, loss_at_three)
        self.assertGreater(win_at_three, win_at_seven)


class DeadlineAndRestrictionTests(unittest.TestCase):
    def test_zero_budget_returns_stable_legal_fallback(self):
        stats = search.SearchStats()
        action, value, depth = search.best_action(
            engine.EMPTY_STATE, time_budget=0, stats=stats
        )
        self.assertEqual(engine.Action(engine.HAND, "A1", engine.PLUS), action)
        self.assertIn(action, engine.legal_actions(engine.EMPTY_STATE))
        self.assertEqual((0, 0), (value, depth))
        self.assertTrue(stats.timed_out)

    def test_tiny_budget_returns_legal_fallback(self):
        stats = search.SearchStats()
        action, _, depth = search.best_action(
            engine.EMPTY_STATE, time_budget=1e-12, stats=stats
        )
        self.assertIn(action, engine.legal_actions(engine.EMPTY_STATE))
        self.assertEqual(0, depth)
        self.assertTrue(stats.timed_out)

    def test_root_restriction_excludes_unlisted_immediate_win(self):
        state = state_from(white=("A1", "B1", "C1"), turn=engine.WHITE)
        restricted = engine.Action(engine.HAND, "A2", engine.CROSS)
        winning = engine.Action(engine.HAND, "D1", engine.PLUS)
        self.assertIn(winning, search.winning_actions(state))
        action, value, depth = search.best_action(
            state, time_budget=0, root_actions=(restricted,)
        )
        self.assertEqual(restricted, action)
        self.assertEqual((0, 0), (value, depth))

    def test_incomplete_iteration_cannot_replace_completed_result(self):
        candidates = tuple(
            sorted(engine.legal_actions(engine.EMPTY_STATE), key=search._action_key)
        )
        completed_action = candidates[-1]
        calls = 0

        def fake_root(state, actions, depth, search_context):
            nonlocal calls
            calls += 1
            if calls == 1:
                return completed_action, 123
            raise search.SearchTimeout

        stats = search.SearchStats()
        with patch.object(search, "_search_root", side_effect=fake_root):
            action, value, depth = search.best_action(
                engine.EMPTY_STATE, time_budget=10, stats=stats
            )
        self.assertEqual((completed_action, 123, 1), (action, value, depth))
        self.assertEqual(1, stats.completed_depth)
        self.assertTrue(stats.timed_out)


class EvaluationAndIsolationTests(unittest.TestCase):
    def setUp(self):
        self.state = state_from(
            white=("A1", "C2", "E3"),
            black=("E1", "B3", "D5"),
            plus=("A1", "E3", "B3"),
            turn=engine.WHITE,
        )

    def test_evaluation_is_colour_antisymmetric_and_below_mate_band(self):
        opposite = engine.State(
            self.state.white,
            self.state.black,
            self.state.plus,
            engine.BLACK,
        )
        white_value = search.evaluate(self.state)
        black_value = search.evaluate(opposite)
        self.assertEqual(white_value, -black_value)
        self.assertLessEqual(abs(white_value), search.EVALUATION_LIMIT)
        self.assertLess(search.EVALUATION_LIMIT, search.MATE_THRESHOLD)

    def test_symmetries_preserve_evaluation_and_search_value(self):
        expected_eval = search.evaluate(self.state)
        expected_search = search._negamax(
            self.state, 1, -search.INF, search.INF, 0, 0, context()
        )
        for transform in range(8):
            with self.subTest(transform=transform):
                transformed = engine.transform_state(self.state, transform)
                self.assertEqual(expected_eval, search.evaluate(transformed))
                self.assertEqual(
                    expected_search,
                    search._negamax(
                        transformed,
                        1,
                        -search.INF,
                        search.INF,
                        0,
                        0,
                        context(),
                    ),
                )

    def test_search_state_has_no_goal_material_or_repetition_context(self):
        self.assertEqual(
            ["white", "black", "plus", "turn"],
            [field.name for field in fields(engine.State)],
        )
        self.assertEqual(
            ["deadline", "stats", "table"],
            [field.name for field in fields(search._Context)],
        )
        tree = ast.parse(Path(search.__file__).read_text(encoding="utf-8"))
        identifiers = {
            node.id.casefold()
            for node in ast.walk(tree)
            if isinstance(node, ast.Name)
        }
        self.assertTrue(
            {"goal", "material", "repetition", "history", "capture"}.isdisjoint(
                identifiers
            )
        )
        populated = context()
        search._negamax(
            self.state, 1, -search.INF, search.INF, 0, 0, populated
        )
        self.assertTrue(populated.table)
        self.assertTrue(all(len(key) == 4 for key in populated.table))


if __name__ == "__main__":
    unittest.main()
