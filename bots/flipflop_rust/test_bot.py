"""Standalone check for the Rust-subprocess glue in bot.py, independent of
the SDK/live server. Run directly: python test_bot.py
"""

import asyncio
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bot import (  # noqa: E402
    RustEngine, _next_since_capture, _predict_board, make_bot,
    validate_search_threads,
)
from engine import board_to_str, parse_board  # noqa: E402


def engine_path_for_tests() -> Path:
    configured = os.environ.get("FLIPFLOP_TEST_ENGINE")
    return Path(configured) if configured else Path(__file__).resolve().parent / "target" / "release" / "flipflop_engine.exe"


def test_engine_responds_to_initial_position():
    engine = RustEngine(engine_path_for_tests())
    try:
        response = engine.best_move(
            "aaaaa/ooooo/ooooo/ooooo/xxxxx",
            "white",
            black_home_row=0,
            white_home_row=4,
            time_budget_s=0.3,
            history=["aaaaa/ooooo/ooooo/ooooo/xxxxx"],
            since_capture=0,
        )
    finally:
        engine.close()
    assert response["from"] and response["to"], response
    assert response["depth"] >= 1, response
    print("engine responded:", response)


def test_engine_reports_malformed_board_as_error():
    engine = RustEngine(engine_path_for_tests())
    try:
        try:
            engine.best_move(
                "not-a-board",
                "white",
                black_home_row=0,
                white_home_row=4,
                time_budget_s=0.1,
                history=[],
                since_capture=0,
            )
        except RuntimeError as exc:
            assert "error" in str(exc).lower()
        else:
            raise AssertionError("expected a RuntimeError for a malformed board")
    finally:
        engine.close()
    print("malformed board correctly rejected")


def test_engine_receives_since_capture():
    engine = RustEngine(engine_path_for_tests())
    try:
        response = engine.best_move(
            "aaaaa/ooooo/ooooo/ooooo/xxxxx",
            "white",
            black_home_row=0,
            white_home_row=4,
            time_budget_s=0.1,
            history=["aaaaa/ooooo/ooooo/ooooo/xxxxx"],
            since_capture=50,
        )
    finally:
        engine.close()
    assert response["from"] and response["to"], response
    assert response["value"] == 0, response
    print("since_capture request: ok")


def test_validate_search_threads():
    assert validate_search_threads("1") == 1
    assert validate_search_threads(4) == 4
    for invalid in (0, -1, "four", None):
        with pytest.raises(ValueError):
            validate_search_threads(invalid)


def test_make_bot_reads_search_threads_from_environment():
    environ = {
        "GAME_ARENA_BOT_ID_5X5": "id",
        "GAME_ARENA_API_KEY_5X5": "key",
        "SEARCH_THREADS": "4",
    }
    with patch("bot.FlipFlopRustBot") as ctor:
        make_bot("5x5", environ=environ)
        assert ctor.call_args.kwargs["search_threads"] == 4


def test_engine_request_forwards_threads(tmp_path):
    binary = tmp_path / "engine.exe"
    binary.touch()
    proc = MagicMock()
    proc.poll.return_value = None
    proc.stdout.readline.return_value = '{"from":"A1","to":"A2","value":0,"depth":1,"nodes":1,"tt_hits":0}\n'
    with patch("bot.subprocess.Popen", return_value=proc):
        engine = RustEngine(binary)
        engine.best_move(
            "aaaaa/ooooo/ooooo/ooooo/xxxxx", "white", 0, 4, 0.1, [],
            threads=4,
        )
    request = proc.stdin.write.call_args.args[0]
    assert '"threads": 4' in request


def test_predict_board_flips_and_moves_the_piece():
    board, n = parse_board("aaaaa/ooooo/ooooo/ooooo/xxxxx")
    predicted = _predict_board(board, n, "C1", "C5")
    from engine import idx, parse_label

    to_idx = idx(*parse_label("C5", n), n)
    from_idx = idx(*parse_label("C1", n), n)
    assert predicted[to_idx] == "y", predicted  # white plus -> flipped to cross
    assert predicted[from_idx] == "o", predicted
    print("predict_board: ok")


def test_since_capture_tracks_quiet_moves_and_captures():
    board, n = parse_board("aaaaa/ooooo/ooooo/ooooo/xxxxx")
    quiet = _predict_board(board, n, "A1", "A2")
    assert _next_since_capture(board, quiet, 7) == 8

    capture_source, n = parse_board("ooaoo/ooxoo/ooooo/ooooo/ooooo")
    captured = _predict_board(capture_source, n, "C4", "C5")
    assert _next_since_capture(capture_source, captured, 7) == 0
    print("since_capture tracking: ok")


async def observed_retry_regression():
    from bot import FlipFlopRustBot

    class State:
        board = "aaaaa/ooooo/ooooo/ooooo/xxxxx"

    bot = object.__new__(FlipFlopRustBot)
    bot._board_size = None
    bot._home_row = None
    bot.last_response = None
    await bot.on_game_start(State())

    observed_a, n = parse_board(State.board)
    predicted_b = _predict_board(observed_a, n, "A1", "A2")
    bot._pending_own_board = predicted_b
    bot._pending_turn = "white"
    initial_history = list(bot._board_history)

    bot._record_observed_board(observed_a, n)
    bot._record_observed_board(observed_a, n)
    assert bot._board_history == initial_history
    assert bot._since_capture == 0
    assert bot._pending_own_board is None

    predicted_b2 = _predict_board(observed_a, n, "B1", "B2")
    assert predicted_b2 != predicted_b
    bot._pending_own_board = predicted_b2
    bot._pending_turn = "white"
    observed_c = _predict_board(predicted_b2, n, "A5", "A4")
    accepted = bot._record_observed_board(observed_c, n)

    expected = [
        board_to_str(observed_a, n),
        board_to_str(predicted_b2, n),
        board_to_str(observed_c, n),
    ]
    assert accepted == predicted_b2
    assert bot._board_history == expected
    assert board_to_str(predicted_b, n) not in bot._board_history
    assert bot._since_capture == 2
    assert bot._pending_own_board is None

    # Duplicate C is another snapshot, not a fourth chronological position.
    bot._record_observed_board(observed_c, n)
    assert bot._board_history == expected
    assert bot._since_capture == 2
    print("observed retry lifecycle: ok")


async def unverified_pending_transition_regression():
    from bot import FlipFlopRustBot

    class State:
        board = "aaaaa/ooooo/ooooo/ooooo/xxxxx"

    bot = object.__new__(FlipFlopRustBot)
    bot._board_size = None
    bot._home_row = None
    bot.last_response = None
    await bot.on_game_start(State())

    observed_a, n = parse_board(State.board)
    pending_b = _predict_board(observed_a, n, "A1", "A2")
    # This changes a different white piece directly from A. It is an
    # authoritative C for fallback testing, but cannot be one black move from
    # the pending B and therefore must not prove or commit B.
    authoritative_c = _predict_board(observed_a, n, "B1", "B2")
    bot._pending_own_board = pending_b
    bot._pending_turn = "white"

    accepted = bot._record_observed_board(authoritative_c, n)
    assert accepted is None
    assert bot._board_history == [
        board_to_str(observed_a, n),
        board_to_str(authoritative_c, n),
    ]
    assert board_to_str(pending_b, n) not in bot._board_history
    assert bot._since_capture == 1
    assert bot._pending_own_board is None
    assert bot._pending_turn is None
    print("unverified pending transition fallback: ok")


if __name__ == "__main__":
    test_engine_responds_to_initial_position()
    test_engine_reports_malformed_board_as_error()
    test_engine_receives_since_capture()
    test_predict_board_flips_and_moves_the_piece()
    test_since_capture_tracks_quiet_moves_and_captures()
    asyncio.run(observed_retry_regression())
    asyncio.run(unverified_pending_transition_regression())
    print("all checks passed")
