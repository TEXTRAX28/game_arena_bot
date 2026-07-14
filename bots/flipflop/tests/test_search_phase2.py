from collections import Counter
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


MODULE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE_DIR))

import search  # noqa: E402
from engine import (  # noqa: E402
    DEFAULT_HOME_ROW,
    EMPTY,
    Move,
    SETUP,
    apply_generated_move,
    current_threat,
    idx,
    legal_moves,
    legal_recaptures,
    other,
    parse_board,
    parse_label,
    survived_goal_winner,
)
from search import (  # noqa: E402
    INF,
    WIN,
    SearchStats,
    SearchTimeout,
    TTEntry,
    _negated_child_value,
    best_move,
    heuristic,
    negamax,
    transposition_key,
)


def position(*placements, n=5):
    board = [EMPTY] * (n * n)
    for square, piece in placements:
        board[idx(*parse_label(square, n), n)] = piece
    return tuple(board)


def reference_negamax(board, n, turn, home_row, depth, repetitions):
    """Small, unpruned correctness oracle with the same exact rule order."""
    occurrence = repetitions.get(board, 0) + 1
    repetitions[board] = occurrence
    try:
        if survived_goal_winner(board, n, turn, home_row) is not None:
            return WIN
        if occurrence >= 3:
            return 0

        rule_moves = legal_moves(board, n, turn, home_row)
        if not rule_moves:
            return -WIN
        threatened = current_threat(board, n, turn, home_row) is not None
        if threatened:
            moves = legal_recaptures(
                board, n, turn, home_row, moves=rule_moves
            )
            if not moves:
                return -WIN + 1
        else:
            moves = rule_moves
        if depth <= 0 and not threatened:
            return heuristic(board, n, turn, home_row)

        return max(
            _negated_child_value(
                reference_negamax(
                    apply_generated_move(board, n, move),
                    n,
                    other(turn),
                    home_row,
                    depth - 1,
                    repetitions,
                )
            )
            for move in moves
        )
    finally:
        if occurrence == 1:
            repetitions.pop(board, None)
        else:
            repetitions[board] = occurrence - 1


class RepetitionAndTranspositionTests(unittest.TestCase):
    def test_third_historical_root_occurrence_is_draw(self):
        board, n = parse_board(SETUP[5])
        history = Counter({board: 3})
        original = history.copy()
        stats = SearchStats()
        move, value, depth = best_move(
            board,
            n,
            "white",
            None,
            DEFAULT_HOME_ROW,
            known_history=history,
            time_budget=1.0,
            stats=stats,
        )
        self.assertEqual((None, 0, 0), (move, value, depth))
        self.assertEqual(original, history, "search must not mutate caller history")
        self.assertEqual(1, stats.repetition_draws)

    def test_root_history_contract_rejects_missing_current_board(self):
        board, n = parse_board(SETUP[3])
        with self.assertRaisesRegex(ValueError, "include the current root"):
            best_move(
                board,
                n,
                "white",
                None,
                DEFAULT_HOME_ROW,
                known_history={},
            )

    def test_exact_history_context_prevents_unsafe_tt_reuse(self):
        board, n = parse_board(SETUP[3])
        first_move = legal_moves(board, n, "white")[0]
        historical = apply_generated_move(board, n, first_move)
        root_move = legal_moves(board, n, "white")[1]

        cached_context = Counter({board: 1})
        cached_key = transposition_key(board, "white", cached_context)
        table = {
            cached_key: TTEntry(4, 12_345, "exact", root_move),
        }
        stats = SearchStats()
        value, _ = negamax(
            board,
            n,
            "white",
            None,
            DEFAULT_HOME_ROW,
            1,
            -INF,
            INF,
            Counter({historical: 1}),
            None,
            table,
            stats=stats,
        )
        self.assertNotEqual(12_345, value)
        self.assertEqual(0, stats.tt_hits)

    def test_key_distinguishes_turn_face_and_history(self):
        plus = position(("A3", "a"), n=3)
        cross = position(("A3", "b"), n=3)
        extra = position(("C1", "x"), n=3)
        plus_history = Counter({plus: 1})

        key = transposition_key(plus, "black", plus_history)
        self.assertNotEqual(
            key, transposition_key(cross, "black", Counter({cross: 1}))
        )
        self.assertNotEqual(key, transposition_key(plus, "white", plus_history))
        self.assertNotEqual(
            key,
            transposition_key(plus, "black", Counter({plus: 1, extra: 1})),
        )

    def test_timeout_restores_repetition_context_and_does_not_store(self):
        board, n = parse_board(SETUP[3])
        historical = apply_generated_move(
            board, n, legal_moves(board, n, "white")[0]
        )
        repetitions = Counter({historical: 1})
        original = repetitions.copy()
        table = {}
        with patch.object(search.time, "monotonic_ns", side_effect=[0, 10]):
            with self.assertRaises(SearchTimeout):
                negamax(
                    board,
                    n,
                    "white",
                    None,
                    DEFAULT_HOME_ROW,
                    2,
                    -INF,
                    INF,
                    repetitions,
                    deadline_ns=5,
                    table=table,
                )
        self.assertEqual(original, repetitions)
        self.assertEqual({}, table)


class SearchCorrectnessTests(unittest.TestCase):
    def test_alpha_beta_matches_unpruned_reference_at_small_depths(self):
        positions = [
            (parse_board(SETUP[3])[0], "white"),
            (parse_board("aaa/oyo/xox")[0], "black"),
        ]
        for board, turn in positions:
            for depth in (1, 2, 3):
                with self.subTest(board=board, turn=turn, depth=depth):
                    expected = reference_negamax(
                        board, 3, turn, DEFAULT_HOME_ROW, depth, Counter()
                    )
                    actual, _ = negamax(
                        board,
                        3,
                        turn,
                        None,
                        DEFAULT_HOME_ROW,
                        depth,
                        -INF,
                        INF,
                        Counter(),
                        None,
                        {},
                    )
                    self.assertEqual(expected, actual)

                    for alpha, beta in (
                        (-1_000, 1_000),
                        (expected - 1, expected + 1),
                    ):
                        narrow, _ = negamax(
                            board,
                            3,
                            turn,
                            None,
                            DEFAULT_HOME_ROW,
                            depth,
                            alpha,
                            beta,
                            Counter(),
                            None,
                            {},
                        )
                        if expected <= alpha:
                            self.assertLessEqual(narrow, alpha)
                        elif expected >= beta:
                            self.assertGreaterEqual(narrow, beta)
                        else:
                            self.assertEqual(expected, narrow)

    def test_reference_oracle_exercises_no_recapture_loss_in_one(self):
        board = position(("C1", "b"), ("E5", "x"))
        self.assertTrue(legal_moves(board, 5, "white"))
        self.assertEqual([], legal_recaptures(board, 5, "white"))
        expected = reference_negamax(
            board, 5, "white", DEFAULT_HOME_ROW, 2, Counter()
        )
        actual, _ = negamax(
            board,
            5,
            "white",
            None,
            DEFAULT_HOME_ROW,
            2,
            -INF,
            INF,
            Counter(),
            None,
            {},
        )
        self.assertEqual(-WIN + 1, expected)
        self.assertEqual(expected, actual)

    def test_root_tt_flags_match_full_and_narrow_windows(self):
        board, n = parse_board("aaa/oyo/xox")
        expected = reference_negamax(
            board, n, "black", DEFAULT_HOME_ROW, 2, Counter()
        )
        cases = (
            (expected - 1, expected + 1, "exact"),
            (-INF, expected, "lower"),
            (expected, INF, "upper"),
        )
        key = transposition_key(board, "black", Counter({board: 1}))
        for alpha, beta, flag in cases:
            with self.subTest(flag=flag):
                table = {}
                negamax(
                    board,
                    n,
                    "black",
                    None,
                    DEFAULT_HOME_ROW,
                    2,
                    alpha,
                    beta,
                    Counter(),
                    None,
                    table,
                )
                self.assertEqual(flag, table[key].flag)

    def test_distance_scores_prefer_shorter_wins_and_longer_losses(self):
        win_in_one = _negated_child_value(-WIN)
        win_in_three = _negated_child_value(
            _negated_child_value(_negated_child_value(-WIN))
        )
        loss_in_one = _negated_child_value(WIN)
        loss_in_three = _negated_child_value(
            _negated_child_value(_negated_child_value(WIN))
        )
        self.assertGreater(win_in_one, win_in_three)
        self.assertGreater(loss_in_three, loss_in_one)

    def test_goal_survival_precedes_winners_immobilization_in_search(self):
        board = position(
            ("C1", "a"),
            ("B1", "x"),
            ("D1", "x"),
            ("C2", "x"),
        )
        self.assertEqual([], legal_moves(board, 5, "black"))
        self.assertEqual(
            (None, WIN, 0),
            best_move(
                board, 5, "black", None, DEFAULT_HOME_ROW, time_budget=0
            ),
        )

    def test_threat_without_recapture_keeps_rule_legal_root_fallback(self):
        board = position(("C1", "b"), ("E5", "x"))
        rule_moves = legal_moves(board, 5, "white")
        self.assertTrue(rule_moves)
        self.assertEqual([], legal_recaptures(board, 5, "white"))
        stats = SearchStats()
        move, value, depth = best_move(
            board,
            5,
            "white",
            None,
            DEFAULT_HOME_ROW,
            time_budget=0,
            stats=stats,
        )
        self.assertIn(move, rule_moves)
        self.assertEqual((-WIN + 1, 0), (value, depth))
        self.assertEqual((1, 1), (stats.nodes, stats.leaves))

    def test_goal_reply_extends_past_nominal_depth(self):
        board = position(
            ("C1", "b"),
            ("A1", "x"),
            ("E3", "a"),
        )
        stats = SearchStats()
        value, move = negamax(
            board,
            5,
            "white",
            None,
            DEFAULT_HOME_ROW,
            0,
            -INF,
            INF,
            Counter(),
            None,
            {},
            stats=stats,
        )
        self.assertEqual(Move("A1", "C1"), move)
        self.assertGreaterEqual(stats.goal_extensions, 1)
        self.assertGreater(value, -WIN)


class DeadlineAndTelemetryTests(unittest.TestCase):
    def test_deadline_is_established_before_root_generation(self):
        board, n = parse_board(SETUP[5])
        real_legal_moves = search.legal_moves
        root_clock_counts = []

        def root_hook(*args, **kwargs):
            root_clock_counts.append(clock.call_count)
            return real_legal_moves(*args, **kwargs)

        with patch.object(search.time, "monotonic_ns", return_value=10) as clock:
            with patch.object(search, "legal_moves", side_effect=root_hook):
                move, _, depth = best_move(
                    board,
                    n,
                    "white",
                    None,
                    DEFAULT_HOME_ROW,
                    time_budget=0,
                )
        self.assertTrue(root_clock_counts)
        self.assertGreaterEqual(root_clock_counts[0], 1)
        self.assertIn(move, real_legal_moves(board, n, "white"))
        self.assertEqual(0, depth)

    def test_zero_and_tiny_budgets_retain_legal_fallback(self):
        board, n = parse_board(SETUP[5])
        legal = legal_moves(board, n, "white")
        zero = best_move(
            board, n, "white", None, DEFAULT_HOME_ROW, time_budget=0
        )
        tiny = best_move(
            board, n, "white", None, DEFAULT_HOME_ROW, time_budget=1e-9
        )
        self.assertIn(zero[0], legal)
        self.assertEqual(0, zero[2])
        self.assertIn(tiny[0], legal)
        self.assertGreaterEqual(tiny[2], 0)

        threatened = position(
            ("C1", "b"),
            ("A1", "x"),
            ("E3", "a"),
        )
        forced = best_move(
            threatened,
            5,
            "white",
            None,
            DEFAULT_HOME_ROW,
            time_budget=0,
        )
        self.assertEqual(Move("A1", "C1"), forced[0])

    def test_incomplete_iteration_does_not_replace_completed_result(self):
        board, n = parse_board(SETUP[3])
        chosen = legal_moves(board, n, "white")[-1]
        with patch.object(
            search,
            "negamax",
            side_effect=[(321, chosen), SearchTimeout()],
        ):
            result = best_move(
                board,
                n,
                "white",
                None,
                DEFAULT_HOME_ROW,
                time_budget=1,
                max_depth=4,
            )
        self.assertEqual((chosen, 321, 1), result)

    def test_stats_are_populated_for_completed_search(self):
        board, n = parse_board(SETUP[3])
        stats = SearchStats()
        move, _, depth = best_move(
            board,
            n,
            "white",
            None,
            DEFAULT_HOME_ROW,
            time_budget=1,
            max_depth=2,
            stats=stats,
        )
        self.assertIn(move, legal_moves(board, n, "white"))
        self.assertEqual(2, depth)
        self.assertGreater(stats.nodes, 0)
        self.assertGreater(stats.leaves, 0)
        self.assertGreater(stats.tt_probes, 0)
        self.assertGreater(stats.tt_hits, 0)
        self.assertGreater(stats.tt_stores, 0)
        self.assertGreaterEqual(stats.max_ply, 1)


if __name__ == "__main__":
    unittest.main()
