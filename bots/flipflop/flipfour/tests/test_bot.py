import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PROJECT_ROOT))

from game_ai_arena_sdk import (  # noqa: E402
    GameStateLoop,
    GameType,
    PieceMovesInfo,
    PlayerSide,
)

from bots.flipfour import bot  # noqa: E402
from bots.flipfour.engine import CROSS, HAND, PLUS, Action  # noqa: E402


EMPTY_BOARD = "ooooo/ooooo/ooooo/ooooo/ooooo"


def legal_entry(name, pos, *destinations):
    return PieceMovesInfo(
        name=name,
        pos=pos,
        valid_moves=list(destinations),
    )


def sdk_state(board=EMPTY_BOARD, turn=PlayerSide.WHITE, legal_moves=()):
    return GameStateLoop(
        board=board,
        current_turn=turn,
        my_side=turn,
        legal_moves=list(legal_moves),
    )


def make_instance(search_time_budget=0):
    return bot.FlipFourBot(
        bot_id="test-bot",
        api_key="test-key",
        search_time_budget=search_time_budget,
    )


class ConfigurationTests(unittest.TestCase):
    def test_cli_accepts_only_ranked_default_or_exact_practice(self):
        self.assertFalse(bot.parse_cli([]))
        self.assertTrue(bot.parse_cli(["practice"]))
        for argv in (["ranked"], ["Practice"], ["practice", "extra"]):
            with self.subTest(argv=argv), self.assertRaises(bot.ConfigurationError):
                bot.parse_cli(argv)

    def test_configuration_lists_missing_keys_without_values(self):
        environ = {
            bot.BOT_ID_KEY: "VALUE_SHOULD_NOT_APPEAR",
            bot.API_KEY_KEY: "ANOTHER_VALUE_SHOULD_NOT_APPEAR",
        }
        with self.assertRaises(bot.ConfigurationError) as caught:
            bot.read_configuration(True, environ)
        message = str(caught.exception)
        self.assertIn(bot.ROOM_ID_KEY, message)
        self.assertIn(bot.GAME_SERVER_KEY, message)
        self.assertNotIn(environ[bot.BOT_ID_KEY], message)
        self.assertNotIn(environ[bot.API_KEY_KEY], message)

    def test_search_budget_is_finite_and_non_negative(self):
        self.assertEqual(0.0, bot.validate_search_time_budget("0"))
        self.assertEqual(0.25, bot.validate_search_time_budget("0.25"))
        for value in (True, -1, "nan", "inf", "-inf", "not-a-number", None):
            with self.subTest(value=value), self.assertRaises(
                bot.ConfigurationError
            ) as caught:
                bot.validate_search_time_budget(value)
            self.assertIn(bot.BUDGET_KEY, str(caught.exception))

    def test_dotenv_loads_missing_values_without_overriding_runtime_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text(
                "KEEP=from-file\nNEW_KEY=loaded\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"KEEP": "runtime"}, clear=True):
                bot.load_environment(path)
                self.assertEqual("runtime", os.environ["KEEP"])
                self.assertEqual("loaded", os.environ["NEW_KEY"])


class AdapterTests(unittest.IsolatedAsyncioTestCase):
    async def test_hand_side_is_preserved_and_intersection_includes_face(self):
        state = sdk_state(
            legal_moves=(
                legal_entry(PLUS, HAND, "A1"),
                legal_entry(CROSS, HAND, "A1", "B1"),
                legal_entry("unknown-face", HAND, "C1"),
            )
        )
        chosen = Action(HAND, "B1", CROSS)
        instance = make_instance()

        with patch.object(bot, "best_action", return_value=(chosen, 7, 1)) as search:
            result = await instance.on_move(state)

        self.assertEqual((HAND, "B1", CROSS), (result.from_pos, result.to_pos, result.side))
        self.assertEqual(
            {
                Action(HAND, "A1", PLUS),
                Action(HAND, "A1", CROSS),
                Action(HAND, "B1", CROSS),
            },
            set(search.call_args.kwargs["root_actions"]),
        )
        self.assertNotIn(
            Action(HAND, "C1", "unknown-face"),
            search.call_args.kwargs["root_actions"],
        )

    async def test_board_move_omits_side_from_sdk_payload(self):
        state = sdk_state(
            board="poooo/ooooo/ooooo/ooooo/ooooo",
            legal_moves=(legal_entry(PLUS, "A1", "A2"),),
        )
        chosen = Action("A1", "A2")
        instance = make_instance()

        with patch.object(bot, "best_action", return_value=(chosen, 0, 1)):
            result = await instance.on_move(state)

        self.assertEqual(("A1", "A2"), (result.from_pos, result.to_pos))
        self.assertIsNone(result.side)
        self.assertNotIn("side", result.model_dump(exclude_none=True))

    async def test_empty_intersection_returns_exact_server_fallback(self):
        server_only = legal_entry("server-face", HAND, "C3")
        state = sdk_state(legal_moves=(server_only,))
        instance = make_instance()

        with patch.object(bot, "best_action") as search:
            result = await instance.on_move(state)

        search.assert_not_called()
        self.assertEqual(
            (HAND, "C3", "server-face"),
            (result.from_pos, result.to_pos, result.side),
        )

    async def test_non_candidate_search_result_uses_intersection_fallback(self):
        state = sdk_state(
            legal_moves=(
                legal_entry(CROSS, HAND, "E5"),
                legal_entry(PLUS, HAND, "A1"),
            )
        )
        instance = make_instance()

        with patch.object(
            bot,
            "best_action",
            return_value=(Action(HAND, "C3", PLUS), 0, 1),
        ):
            result = await instance.on_move(state)

        self.assertEqual((HAND, "E5", CROSS), (result.from_pos, result.to_pos, result.side))

    async def test_search_exception_uses_intersection_fallback(self):
        state = sdk_state(
            legal_moves=(
                legal_entry(CROSS, HAND, "E5"),
                legal_entry(PLUS, HAND, "A1"),
            )
        )
        instance = make_instance()

        with (
            patch.object(bot, "best_action", side_effect=RuntimeError("search failed")),
            patch.object(bot.traceback, "print_exc") as print_exc,
        ):
            result = await instance.on_move(state)

        print_exc.assert_called_once_with()
        self.assertEqual((HAND, "E5", CROSS), (result.from_pos, result.to_pos, result.side))

    async def test_unknown_board_symbol_uses_exact_server_fallback_without_search(self):
        state = sdk_state(
            board="Zoooo/ooooo/ooooo/ooooo/ooooo",
            legal_moves=(legal_entry(CROSS, HAND, "B2"),),
        )
        instance = make_instance()

        with patch.object(bot, "best_action") as search:
            result = await instance.on_move(state)

        search.assert_not_called()
        self.assertEqual((HAND, "B2", CROSS), (result.from_pos, result.to_pos, result.side))

    async def test_server_with_no_legal_action_fails_before_search(self):
        state = sdk_state(legal_moves=())
        instance = make_instance()

        with (
            patch.object(bot, "best_action") as search,
            self.assertRaisesRegex(RuntimeError, "no legal FlipFour action"),
        ):
            await instance.on_move(state)

        search.assert_not_called()


class StartupTests(unittest.TestCase):
    def test_ranked_start_uses_flipfour_and_configured_matchmaker(self):
        matchmaker = "ws://example.invalid/matchmaking/ws"
        environ = {
            bot.BOT_ID_KEY: "test-bot",
            bot.API_KEY_KEY: "test-key",
            bot.BUDGET_KEY: "0.25",
            bot.MATCHMAKER_KEY: matchmaker,
        }
        with (
            patch.dict(os.environ, environ, clear=True),
            patch.object(bot, "start") as start,
            patch.object(bot, "start_practice") as start_practice,
        ):
            bot.run([])

        start_practice.assert_not_called()
        started_bot, game_type = start.call_args.args
        self.assertIsInstance(started_bot, bot.FlipFourBot)
        self.assertEqual(0.25, started_bot.search_time_budget)
        self.assertIs(game_type, GameType.FLIPFOUR)
        self.assertEqual(matchmaker, start.call_args.kwargs["matchmaker_url"])

    def test_practice_start_uses_room_and_server_without_matchmaking(self):
        environ = {
            bot.BOT_ID_KEY: "test-bot",
            bot.API_KEY_KEY: "test-key",
            bot.ROOM_ID_KEY: "test-room",
            bot.GAME_SERVER_KEY: "ws://example.invalid/arena",
            bot.BUDGET_KEY: "0",
        }
        with (
            patch.dict(os.environ, environ, clear=True),
            patch.object(bot, "start") as start,
            patch.object(bot, "start_practice") as start_practice,
        ):
            bot.run(["practice"])

        start.assert_not_called()
        self.assertIsInstance(start_practice.call_args.args[0], bot.FlipFourBot)
        self.assertEqual("test-room", start_practice.call_args.kwargs["room_id"])
        self.assertEqual(
            "ws://example.invalid/arena",
            start_practice.call_args.kwargs["game_server_ws"],
        )


if __name__ == "__main__":
    unittest.main()
