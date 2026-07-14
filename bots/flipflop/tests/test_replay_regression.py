import sys
import unittest
from pathlib import Path

MODULE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE_DIR))

from engine import (  # noqa: E402
    DEFAULT_HOME_ROW,
    Move,
    SETUP,
    apply_move,
    board_to_str,
    goal_square,
    infer_home_rows,
    parse_board,
    turn_moves,
)
from search import best_move  # noqa: E402


REPLAY = [
    ("B1", "B2", "aaa/oyo/xox"),
    ("A3", "A2", "oaa/byo/xox"),
    ("C1", "C2", "oaa/byy/xoo"),
    ("A2", "B1", "oaa/oyy/xao"),
    ("C2", "B1", "oaa/oyo/xxo"),
    ("B3", "A3", "boa/oyo/xxo"),
    ("A1", "A2", "boa/yyo/oxo"),
    ("C3", "C2", "boo/yyb/oxo"),
    ("B2", "A1", "boo/yob/xxo"),
    ("C2", "B1", "boo/yoo/xao"),
    ("A1", "B1", "boo/yoo/oyo"),
    ("A3", "B2", "ooo/yao/oyo"),
    ("B1", "C2", "ooo/yax/ooo"),
    ("B2", "B1", "ooo/yox/obo"),
    ("A2", "B1", "ooo/oox/oxo"),
]


class ReplayRegressionTests(unittest.TestCase):
    def test_server_coordinates_count_from_white_home_row(self):
        self.assertEqual("B3", goal_square(3, "black", DEFAULT_HOME_ROW))
        self.assertEqual("B1", goal_square(3, "white", DEFAULT_HOME_ROW))

    def test_every_exported_replay_move_reproduces_server_board(self):
        board, n = parse_board(SETUP[3])
        home_row = infer_home_rows(board, n)
        turn = "white"
        pending = None

        for move_number, (source, target, expected) in enumerate(REPLAY, 1):
            move = Move(source, target)
            self.assertIn(
                move,
                turn_moves(board, n, turn, pending, home_row),
                f"replay move {move_number} must be locally legal",
            )
            board = apply_move(board, n, move)
            self.assertEqual(
                expected,
                board_to_str(board, n),
                f"board mismatch after replay move {move_number}",
            )
            opponent_goal = goal_square(
                n, "black" if turn == "white" else "white", home_row
            )
            pending = turn if target == opponent_goal else None
            turn = "black" if turn == "white" else "white"

    def test_search_returns_a_server_coordinate(self):
        board, n = parse_board("aaa/oyo/xox")
        home_row = infer_home_rows(board, n)
        legal = turn_moves(board, n, "black", None, home_row)
        move, _, completed_depth = best_move(
            board,
            n,
            "black",
            None,
            home_row,
            time_budget=0.25,
            max_depth=6,
            root_moves=legal,
        )
        self.assertIn(move, legal)
        self.assertGreaterEqual(completed_depth, 1)
        self.assertTrue(move.frm.endswith(("2", "3")))


if __name__ == "__main__":
    unittest.main()
