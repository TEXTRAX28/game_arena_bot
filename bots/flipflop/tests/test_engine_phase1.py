import sys
import unittest
from pathlib import Path


MODULE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE_DIR))

from engine import (  # noqa: E402
    EMPTY,
    Move,
    SETUP,
    apply_move,
    current_threat,
    goal_square,
    goal_occupant,
    idx,
    infer_home_rows,
    label,
    legal_moves,
    legal_recaptures,
    parse_board,
    parse_label,
    survived_goal_winner,
    survival_moves,
    terminal_winner_at_turn_start,
    validate_board,
)


def position(*placements, n=5):
    board = [EMPTY] * (n * n)
    for square, piece in placements:
        board[idx(*parse_label(square, n), n)] = piece
    return tuple(board)


class BoardAndCoordinateTests(unittest.TestCase):
    def test_board_validation_rejects_non_square_and_unknown_symbols(self):
        with self.assertRaisesRegex(ValueError, "square"):
            parse_board("aaaaa/oooo/ooooo/ooooo/xxxxx")
        with self.assertRaisesRegex(ValueError, "unknown symbols"):
            parse_board("aaaaa/ooooo/oozoo/ooooo/xxxxx")
        with self.assertRaisesRegex(ValueError, "expected exactly 25"):
            validate_board(("o",) * 24, 5)

    def test_every_5x5_coordinate_round_trips(self):
        expected = {f"{file}{rank}" for file in "ABCDE" for rank in range(1, 6)}
        actual = set()
        for row in range(5):
            for col in range(5):
                square = label(col, row, 5)
                actual.add(square)
                self.assertEqual((col, row), parse_label(square, 5))
        self.assertEqual(expected, actual)

    def test_invalid_coordinate_and_colour_fail_clearly(self):
        board, n = parse_board(SETUP[5])
        for coordinate in ("", "A0", "F1", "A6", "AA1"):
            with self.subTest(coordinate=coordinate):
                with self.assertRaises(ValueError):
                    parse_label(coordinate, n)
        with self.assertRaisesRegex(ValueError, "unknown colour"):
            legal_moves(board, n, "red")


class MovementAndCaptureTests(unittest.TestCase):
    def test_standard_5x5_white_opening_has_exactly_16_moves(self):
        board, n = parse_board(SETUP[5])
        moves = set(legal_moves(board, n, "white"))
        expected = {
            Move(f"{file}1", f"{file}{rank}")
            for file in "ABCDE"
            for rank in (2, 3, 4)
        }
        expected.add(Move("C1", "C5"))
        self.assertEqual(expected, moves)

    def test_plus_and_cross_use_different_rays(self):
        plus_board = position(("C3", "a"))
        plus_moves = set(legal_moves(plus_board, 5, "black"))
        self.assertIn(Move("C3", "C4"), plus_moves)
        self.assertIn(Move("C3", "E3"), plus_moves)
        self.assertNotIn(Move("C3", "D4"), plus_moves)

        cross_board = position(("C3", "b"))
        cross_moves = set(legal_moves(cross_board, 5, "black"))
        self.assertIn(Move("C3", "D4"), cross_moves)
        self.assertIn(Move("C3", "A1"), cross_moves)
        self.assertNotIn(Move("C3", "C4"), cross_moves)

    def test_occupied_non_goal_blocks_without_capture_or_jumping(self):
        plus_board = position(("C3", "a"), ("C4", "x"), ("E3", "y"))
        plus_moves = set(legal_moves(plus_board, 5, "black"))
        self.assertNotIn(Move("C3", "C4"), plus_moves)
        self.assertNotIn(Move("C3", "C5"), plus_moves)
        self.assertIn(Move("C3", "D3"), plus_moves)
        self.assertNotIn(Move("C3", "E3"), plus_moves)

        cross_board = position(("C3", "b"), ("D4", "x"))
        cross_moves = set(legal_moves(cross_board, 5, "black"))
        self.assertNotIn(Move("C3", "D4"), cross_moves)
        self.assertNotIn(Move("C3", "E5"), cross_moves)
        self.assertIn(Move("C3", "B2"), cross_moves)

    def test_enemy_pieces_are_capturable_on_both_goals(self):
        board = position(
            ("C3", "a"),
            ("C1", "x"),
            ("C5", "y"),
            ("A1", "a"),
        )
        moves = set(legal_moves(board, 5, "black"))
        self.assertIn(Move("C3", "C1"), moves)
        self.assertIn(Move("C3", "C5"), moves)

        for target, untouched_target in (("C1", "C5"), ("C5", "C1")):
            with self.subTest(target=target):
                moved = apply_move(board, 5, Move("C3", target))
                self.assertEqual("b", goal_occupant(moved, 5, "white" if target == "C1" else "black"))
                self.assertEqual(EMPTY, moved[idx(*parse_label("C3", 5), 5)])
                self.assertEqual("a", moved[idx(*parse_label("A1", 5), 5)])
                self.assertEqual(
                    "y" if untouched_target == "C5" else "x",
                    moved[idx(*parse_label(untouched_target, 5), 5)],
                )

    def test_cross_face_can_capture_on_a_goal_and_flips_to_plus(self):
        board = position(("A3", "b"), ("C1", "x"))
        capture = Move("A3", "C1")
        self.assertIn(capture, legal_moves(board, 5, "black"))
        moved = apply_move(board, 5, capture)
        self.assertEqual("a", goal_occupant(moved, 5, "white"))
        self.assertEqual(EMPTY, moved[idx(*parse_label("A3", 5), 5)])

    def test_friendly_piece_on_goal_is_a_blocker_not_a_capture(self):
        board = position(("C3", "a"), ("C5", "b"))
        moves = set(legal_moves(board, 5, "black"))
        self.assertIn(Move("C3", "C4"), moves)
        self.assertNotIn(Move("C3", "C5"), moves)
        with self.assertRaisesRegex(ValueError, "illegal black move"):
            apply_move(board, 5, Move("C3", "C5"))

    def test_move_flips_survivor_once_and_no_other_piece(self):
        board = position(("B2", "b"), ("D4", "x"))
        moved = apply_move(board, 5, Move("B2", "C3"))
        self.assertEqual("a", moved[idx(*parse_label("C3", 5), 5)])
        self.assertEqual(EMPTY, moved[idx(*parse_label("B2", 5), 5)])
        self.assertEqual("x", moved[idx(*parse_label("D4", 5), 5)])


class GoalTimingTests(unittest.TestCase):
    def threatened_position(self):
        return position(
            ("C1", "b"),
            ("E3", "a"),
            ("A1", "x"),
            ("E5", "x"),
        )

    def test_rule_legal_moves_keep_recapture_and_unrelated_moves(self):
        board = self.threatened_position()
        moves = set(legal_moves(board, 5, "white"))
        self.assertEqual("black", current_threat(board, 5, "white"))
        self.assertIn(Move("A1", "C1"), moves)
        self.assertIn(Move("E5", "E4"), moves)
        self.assertEqual([Move("A1", "C1")], legal_recaptures(board, 5, "white"))
        self.assertEqual([Move("A1", "C1")], survival_moves(board, 5, "white"))

    def test_recapture_removes_attacker_and_prevents_goal_win(self):
        board = self.threatened_position()
        resolved = apply_move(board, 5, Move("A1", "C1"))
        self.assertEqual("y", goal_occupant(resolved, 5, "white"))
        self.assertIsNone(current_threat(resolved, 5, "black"))
        self.assertIsNone(survived_goal_winner(resolved, 5, "black"))
        self.assertIsNone(terminal_winner_at_turn_start(resolved, 5, "black"))

    def test_non_recapture_is_legal_but_goal_wins_after_defenders_turn(self):
        board = self.threatened_position()
        non_recapture = Move("E5", "E4")
        self.assertIn(non_recapture, legal_moves(board, 5, "white"))
        self.assertIsNone(survived_goal_winner(board, 5, "white"))

        after = apply_move(board, 5, non_recapture)
        self.assertEqual("black", survived_goal_winner(after, 5, "black"))
        self.assertEqual("black", terminal_winner_at_turn_start(after, 5, "black"))

    def test_survived_goal_win_precedes_winners_immobilization(self):
        board = position(
            ("C1", "a"),
            ("B1", "x"),
            ("D1", "x"),
            ("C2", "x"),
        )
        self.assertEqual([], legal_moves(board, 5, "black"))
        self.assertEqual("black", survived_goal_winner(board, 5, "black"))
        self.assertEqual("black", terminal_winner_at_turn_start(board, 5, "black"))

    def test_ordinary_immobilization_awards_opponent(self):
        board = position(
            ("A3", "a"),
            ("A2", "x"),
            ("A4", "x"),
            ("B3", "x"),
        )
        self.assertIsNone(survived_goal_winner(board, 5, "black"))
        self.assertEqual([], legal_moves(board, 5, "black"))
        self.assertEqual("white", terminal_winner_at_turn_start(board, 5, "black"))

    def test_reversed_home_rows_drive_goals_and_threats(self):
        home_row = {"white": 0, "black": 4}
        board = position(
            ("A5", "x"),
            ("B5", "x"),
            ("C5", "x"),
            ("D5", "x"),
            ("E5", "x"),
            ("A1", "a"),
            ("B1", "a"),
            ("C1", "a"),
            ("D1", "a"),
            ("E1", "a"),
        )
        self.assertEqual(home_row, infer_home_rows(board, 5))
        self.assertEqual("C5", goal_square(5, "white", home_row))
        self.assertEqual("C1", goal_square(5, "black", home_row))

        invaded = position(("C5", "a"), ("A5", "x"))
        self.assertEqual("black", current_threat(invaded, 5, "white", home_row))
        self.assertIsNone(survived_goal_winner(invaded, 5, "white", home_row))

    def test_own_goal_anchor_is_not_a_threat_or_survived_win(self):
        board = position(("C1", "x"), ("A5", "a"))
        self.assertIsNone(current_threat(board, 5, "white"))
        self.assertIsNone(survived_goal_winner(board, 5, "white"))


if __name__ == "__main__":
    unittest.main()
