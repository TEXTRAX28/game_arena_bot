"""Standalone check for the Rust-subprocess glue in bot.py, independent of
the SDK/live server. Run directly: python test_bot.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bot import RustEngine, _predict_board  # noqa: E402
from engine import parse_board  # noqa: E402


def test_engine_responds_to_initial_position():
    engine = RustEngine()
    try:
        response = engine.best_move(
            "aaaaa/ooooo/ooooo/ooooo/xxxxx",
            "white",
            black_home_row=0,
            white_home_row=4,
            time_budget_s=0.3,
            history=["aaaaa/ooooo/ooooo/ooooo/xxxxx"],
        )
    finally:
        engine.close()
    assert response["from"] and response["to"], response
    assert response["depth"] >= 1, response
    print("engine responded:", response)


def test_engine_reports_malformed_board_as_error():
    engine = RustEngine()
    try:
        try:
            engine.best_move(
                "not-a-board",
                "white",
                black_home_row=0,
                white_home_row=4,
                time_budget_s=0.1,
                history=[],
            )
        except RuntimeError as exc:
            assert "error" in str(exc).lower()
        else:
            raise AssertionError("expected a RuntimeError for a malformed board")
    finally:
        engine.close()
    print("malformed board correctly rejected")


def test_predict_board_flips_and_moves_the_piece():
    board, n = parse_board("aaaaa/ooooo/ooooo/ooooo/xxxxx")
    predicted = _predict_board(board, n, "C1", "C5")
    from engine import idx, parse_label

    to_idx = idx(*parse_label("C5", n), n)
    from_idx = idx(*parse_label("C1", n), n)
    assert predicted[to_idx] == "y", predicted  # white plus -> flipped to cross
    assert predicted[from_idx] == "o", predicted
    print("predict_board: ok")


if __name__ == "__main__":
    test_engine_responds_to_initial_position()
    test_engine_reports_malformed_board_as_error()
    test_predict_board_flips_and_moves_the_piece()
    print("all checks passed")
