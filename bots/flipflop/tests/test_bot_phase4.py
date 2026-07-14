import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


MODULE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE_DIR))

from game_ai_arena_sdk import GameStateLoop, PieceMovesInfo, PlayerSide  # noqa: E402

import bot  # noqa: E402
from engine import (  # noqa: E402
    Move,
    SETUP,
    apply_generated_move,
    infer_home_rows,
    legal_moves,
    parse_board,
)


def sdk_state(board_string, turn, moves):
    grouped = {}
    for move in moves:
        grouped.setdefault(move.frm, []).append(move.to)
    infos = [
        PieceMovesInfo(name="piece", pos=source, valid_moves=destinations)
        for source, destinations in grouped.items()
    ]
    side = PlayerSide.WHITE if turn == "white" else PlayerSide.BLACK
    return GameStateLoop(
        board=board_string,
        current_turn=side,
        my_side=side,
        legal_moves=infos,
    )


class ConfigurationTests(unittest.TestCase):
    def test_exact_mode_and_cli_validation(self):
        self.assertEqual("3x3", bot.validate_mode("3x3"))
        self.assertEqual(("5x5", True), bot.parse_cli(["5x5", "practice"]))
        for argv in ([], ["3X3"], ["4x4"], ["5x5", "ranked"], ["3x3", "practice", "extra"]):
            with self.subTest(argv=argv):
                with self.assertRaises(bot.ConfigurationError):
                    bot.parse_cli(argv)

    def test_missing_configuration_lists_keys_without_values(self):
        with self.assertRaises(bot.ConfigurationError) as caught:
            bot.read_configuration("5x5", True, {})
        message = str(caught.exception)
        for key in (
            "GAME_ARENA_BOT_ID_5X5",
            "GAME_ARENA_API_KEY_5X5",
            "ROOM_ID_5X5",
            "GAME_SERVER_WS_5X5",
        ):
            self.assertIn(key, message)
        self.assertNotIn("secret-value", message)

    def test_search_budget_must_be_finite_and_non_negative(self):
        self.assertEqual(0.25, bot.validate_search_time_budget("0.25"))
        for value in ("-1", "nan", "inf", "-inf", "not-a-number"):
            with self.subTest(value=value):
                with self.assertRaises(bot.ConfigurationError) as caught:
                    bot.validate_search_time_budget(value)
                self.assertIn("SEARCH_TIME_BUDGET", str(caught.exception))
                self.assertNotIn(value, str(caught.exception))

    def test_dotenv_does_not_override_runtime_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text("KEEP=from-file\nNEW_KEY=loaded\n", encoding="utf-8")
            with patch.dict(os.environ, {"KEEP": "runtime"}, clear=True):
                bot.load_environment(path)
                self.assertEqual("runtime", os.environ["KEEP"])
                self.assertEqual("loaded", os.environ["NEW_KEY"])


class AdapterTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def threatened_position():
        board_string = "oooox/ooooo/ooooa/ooooo/xoboo"
        board, n = parse_board(board_string)
        home_row = {"black": 0, "white": 4}
        moves = legal_moves(board, n, "white", home_row)
        return board_string, board, n, home_row, moves

    async def test_full_rule_legal_intersection_history_and_stats_are_passed(self):
        board, n = parse_board(SETUP[5])
        home_row = infer_home_rows(board, n)
        moves = legal_moves(board, n, "white", home_row)
        chosen = Move("A1", "A2")
        state = sdk_state(SETUP[5], "white", moves)
        instance = bot.FlipFlopBot("bot", "key", search_time_budget=0)

        with patch.object(bot, "best_move", return_value=(chosen, 10, 2)) as search:
            await instance.on_game_start(state)
            sdk_move = await instance.on_move(state)
            await instance.on_move(state)  # duplicated callback must not recount

        self.assertEqual(("A1", "A2"), (sdk_move.from_pos, sdk_move.to_pos))
        kwargs = search.call_args.kwargs
        self.assertEqual(set(moves), set(kwargs["root_moves"]))
        self.assertEqual(1, kwargs["known_history"][board])
        self.assertIsInstance(kwargs["stats"], bot.SearchStats)
        predicted = apply_generated_move(board, n, chosen)
        self.assertEqual(1, instance._history[board])
        self.assertEqual(1, instance._history[predicted])

    async def test_observed_event_dedup_recurrence_and_new_game_reset(self):
        board_a, n = parse_board(SETUP[3])
        move = legal_moves(board_a, n, "white")[0]
        board_b = apply_generated_move(board_a, n, move)
        board_c = apply_generated_move(
            board_b, n, legal_moves(board_b, n, "black")[0]
        )
        state = sdk_state(SETUP[3], "white", legal_moves(board_a, n, "white"))
        instance = bot.FlipFlopBot("bot", "key", search_time_budget=0)
        await instance.on_game_start(state)
        instance._record_sequence_board(board_b)  # predicted
        instance._record_observed_board(board_a)  # immediate retry: suppress
        self.assertEqual(1, instance._history[board_a])
        instance._record_observed_board(board_c)  # distinct observed event
        instance._record_observed_board(board_a)  # real later recurrence
        self.assertEqual(2, instance._history[board_a])

        instance.last_search_stats = object()
        await instance.on_game_start(state)
        self.assertIsNone(instance.last_search_stats)
        self.assertEqual(1, instance._history[board_a])
        self.assertEqual(1, sum(instance._history.values()))

    async def test_adapter_compares_server_against_unpruned_rule_moves(self):
        board_string = "ooooo/ooooa/ooooo/ooooo/xoboo"
        board, n = parse_board(board_string)
        home_row = {"black": 0, "white": 4}
        rule_moves = legal_moves(board, n, "white", home_row)
        self.assertIn(Move("A1", "C1"), rule_moves)
        self.assertIn(Move("A1", "A2"), rule_moves)
        state = sdk_state(board_string, "white", rule_moves)
        instance = bot.FlipFlopBot("bot", "key", search_time_budget=0)
        instance._home_row = home_row
        instance._board_size = n
        with patch.object(
            bot, "best_move", return_value=(Move("A1", "C1"), 0, 0)
        ) as search:
            await instance.on_move(state)
        self.assertEqual(set(rule_moves), set(search.call_args.kwargs["root_moves"]))

    async def test_ambiguous_orientation_uses_sdk_fallback_without_search(self):
        board_string = "ooooo/ooooo/aoxoo/ooooo/ooooo"
        fallback = Move("A3", "A4")
        state = sdk_state(board_string, "black", [fallback])
        instance = bot.FlipFlopBot("bot", "key", search_time_budget=0)
        with patch.object(bot, "best_move") as search:
            move = await instance.on_move(state)
        search.assert_not_called()
        self.assertEqual((fallback.frm, fallback.to), (move.from_pos, move.to_pos))
        predicted = apply_generated_move(
            parse_board(board_string)[0], 5, fallback
        )
        self.assertEqual(1, instance._history[predicted])

    async def test_empty_intersection_fallback_records_prediction(self):
        board, n = parse_board(SETUP[3])
        server_only = Move("A1", "B2")
        state = sdk_state(SETUP[3], "white", [server_only])
        instance = bot.FlipFlopBot("bot", "key", search_time_budget=0)
        with patch.object(bot, "best_move") as search:
            result = await instance.on_move(state)
        search.assert_not_called()
        self.assertEqual(
            (server_only.frm, server_only.to),
            (result.from_pos, result.to_pos),
        )
        predicted = apply_generated_move(board, n, server_only)
        self.assertEqual(1, instance._history[predicted])

    async def test_search_exception_prefers_survival_recapture(self):
        board_string, board, n, home_row, moves = self.threatened_position()
        recapture = Move("A1", "C1")
        self.assertNotEqual(recapture, moves[0])
        state = sdk_state(board_string, "white", moves)
        instance = bot.FlipFlopBot("bot", "key", search_time_budget=0)
        instance._home_row = home_row
        instance._board_size = n

        with (
            patch.object(bot, "best_move", side_effect=RuntimeError("search failed")),
            patch.object(bot.traceback, "print_exc"),
        ):
            result = await instance.on_move(state)

        self.assertEqual(("A1", "C1"), (result.from_pos, result.to_pos))
        predicted = apply_generated_move(board, n, recapture)
        self.assertEqual(1, instance._history[predicted])

    async def test_invalid_search_result_prefers_survival_recapture(self):
        board_string, board, n, home_row, moves = self.threatened_position()
        recapture = Move("A1", "C1")
        state = sdk_state(board_string, "white", moves)
        instance = bot.FlipFlopBot("bot", "key", search_time_budget=0)
        instance._home_row = home_row
        instance._board_size = n

        with patch.object(bot, "best_move", return_value=(None, 0, 0)):
            result = await instance.on_move(state)

        self.assertEqual(("A1", "C1"), (result.from_pos, result.to_pos))
        predicted = apply_generated_move(board, n, recapture)
        self.assertEqual(1, instance._history[predicted])

    async def test_server_listed_move_outside_local_candidates_is_rejected(self):
        board_string = SETUP[5]
        board, n = parse_board(board_string)
        home_row = {"black": 0, "white": 4}
        local = legal_moves(board, n, "white", home_row)
        server_only = Move("A1", "B2")
        self.assertNotIn(server_only, local)
        state = sdk_state(board_string, "white", [*local, server_only])
        instance = bot.FlipFlopBot("bot", "key", search_time_budget=0)
        instance._home_row = home_row
        instance._board_size = n

        with patch.object(
            bot, "best_move", return_value=(server_only, 0, 1)
        ):
            result = await instance.on_move(state)

        expected = local[0]
        self.assertEqual(
            (expected.frm, expected.to),
            (result.from_pos, result.to_pos),
        )
        self.assertNotEqual(
            (server_only.frm, server_only.to),
            (result.from_pos, result.to_pos),
        )


if __name__ == "__main__":
    unittest.main()
