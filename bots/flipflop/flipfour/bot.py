"""GameArena SDK 0.5.3 adapter for the FlipFour search bot.

Usage: ``python bot.py [practice]``. With no argument the bot joins FlipFour
matchmaking; ``practice`` connects to the configured practice room.
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import sys
import traceback

from dotenv import load_dotenv
from game_ai_arena_sdk import (
    Bot,
    GameStateEnd,
    GameStateLoop,
    GameType,
    Move as SDKMove,
    start,
    start_practice,
)

try:  # Support both ``python bot.py`` and package-style imports.
    from .engine import (
        HAND,
        Action,
        apply_action,
        legal_actions,
        parse_server_board,
        validate_color,
    )
    from .search import SearchStats, best_action
except ImportError:  # pragma: no cover - exercised by direct script use
    from engine import (
        HAND,
        Action,
        apply_action,
        legal_actions,
        parse_server_board,
        validate_color,
    )
    from search import SearchStats, best_action


PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = PROJECT_ROOT / ".env"
SUFFIX = "FLIPFOUR"
BOT_ID_KEY = f"GAME_ARENA_BOT_ID_{SUFFIX}"
API_KEY_KEY = f"GAME_ARENA_API_KEY_{SUFFIX}"
ROOM_ID_KEY = f"ROOM_ID_{SUFFIX}"
GAME_SERVER_KEY = f"GAME_SERVER_WS_{SUFFIX}"
BUDGET_KEY = f"SEARCH_TIME_BUDGET_{SUFFIX}"
MATCHMAKER_KEY = f"MATCHMAKER_URL_{SUFFIX}"
DEFAULT_MATCHMAKER_URL = "ws://192.168.3.143:4200/matchmaking/ws"


class ConfigurationError(ValueError):
    """Configuration is missing or invalid; messages never include values."""


def load_environment(path=ENV_PATH) -> None:
    """Load only missing `.env` values and never replace process settings."""
    load_dotenv(path, override=False)


load_environment()


def parse_cli(argv) -> bool:
    """Return whether practice mode was explicitly requested."""
    if not argv:
        return False
    if list(argv) == ["practice"]:
        return True
    raise ConfigurationError("usage: bot.py [practice]")


def required_environment(practice: bool) -> tuple[str, ...]:
    keys = (BOT_ID_KEY, API_KEY_KEY)
    if practice:
        keys += (ROOM_ID_KEY, GAME_SERVER_KEY)
    return keys


def read_configuration(practice: bool, environ=None) -> dict[str, str]:
    environ = os.environ if environ is None else environ
    keys = required_environment(practice)
    missing = [key for key in keys if not environ.get(key)]
    if missing:
        raise ConfigurationError(
            "missing required environment keys: " + ", ".join(missing)
        )
    return {key: environ[key] for key in keys}


def validate_search_time_budget(value) -> float:
    if isinstance(value, bool):
        raise ConfigurationError(
            f"{BUDGET_KEY} must be a finite non-negative number"
        )
    try:
        budget = float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigurationError(
            f"{BUDGET_KEY} must be a finite non-negative number"
        ) from exc
    if not math.isfinite(budget) or budget < 0:
        raise ConfigurationError(
            f"{BUDGET_KEY} must be a finite non-negative number"
        )
    return budget


def _turn_value(value) -> str:
    color = str(getattr(value, "value", value)).lower()
    return validate_color(color)


def _format_actions(actions, limit=12) -> str:
    ordered = sorted(
        ((action.from_pos, action.to_pos, action.side) for action in actions),
        key=lambda item: (item[0], item[1], "" if item[2] is None else item[2]),
    )
    suffix = "" if len(ordered) <= limit else f" ... (+{len(ordered) - limit})"
    return f"{ordered[:limit]}{suffix}"


class FlipFourBot(Bot):
    def __init__(self, *args, search_time_budget=5.0, **kwargs):
        super().__init__(*args, **kwargs)
        self.search_time_budget = validate_search_time_budget(search_time_budget)
        self.last_search_stats: SearchStats | None = None

    @staticmethod
    def _server_actions(state: GameStateLoop) -> tuple[Action, ...]:
        actions = []
        for entry in state.legal_moves:
            for destination in entry.valid_moves:
                if entry.pos == HAND:
                    # Preserve the legal entry's face name byte-for-byte.
                    actions.append(Action(HAND, destination, entry.name))
                else:
                    actions.append(Action(entry.pos, destination))
        return tuple(actions)

    @classmethod
    def _server_fallback(cls, state: GameStateLoop) -> Action:
        actions = cls._server_actions(state)
        if not actions:
            raise RuntimeError("server supplied no legal FlipFour action")
        return actions[0]

    @staticmethod
    def _to_sdk_move(action: Action) -> SDKMove:
        if action.is_placement:
            return SDKMove(
                from_pos=HAND,
                to_pos=action.to_pos,
                side=action.side,
            )
        # SDK 0.5.3 serializes with exclude_none=True; side is omitted.
        return SDKMove(from_pos=action.from_pos, to_pos=action.to_pos)

    async def on_game_start(self, state: GameStateLoop) -> None:
        try:
            parsed = parse_server_board(state.board, _turn_value(state.current_turn))
            print(
                "[FlipFourBot] game start "
                f"turn={parsed.turn} white_hand={parsed.in_hand('white')} "
                f"black_hand={parsed.in_hand('black')}"
            )
        except ValueError as exc:
            # In particular, fail safe if the provisional black-cross symbol is
            # wrong rather than guessing at an unknown live board character.
            print(f"[FlipFourBot] game-start parse warning: {exc}")

    async def on_move(self, state: GameStateLoop) -> SDKMove:
        fallback = self._server_fallback(state)
        server_actions = self._server_actions(state)
        server_set = set(server_actions)
        try:
            turn = _turn_value(state.current_turn)
            parsed = parse_server_board(state.board, turn)
        except ValueError as exc:
            print(f"[FlipFourBot] parse mismatch; using server fallback: {exc}")
            return self._to_sdk_move(fallback)

        local_actions = legal_actions(parsed)
        local_set = set(local_actions)
        if local_set != server_set:
            print(
                "[FlipFourBot] rules mismatch "
                f"local_only={_format_actions(local_set - server_set)} "
                f"server_only={_format_actions(server_set - local_set)}"
            )

        server_has_hand = any(action.is_placement for action in server_actions)
        if server_has_hand != (parsed.in_hand(turn) > 0):
            print(
                "[FlipFourBot] hand mismatch "
                f"derived_in_hand={parsed.in_hand(turn)} "
                f"server_has_hand={server_has_hand}"
            )

        # Iterate server actions so placement face strings remain those supplied
        # by PieceMovesInfo.name, even after set membership comparison.
        candidates = tuple(action for action in server_actions if action in local_set)
        if not candidates:
            print("[FlipFourBot] no local/server intersection; using server fallback")
            return self._to_sdk_move(fallback)

        stats = SearchStats()
        try:
            chosen, value, depth = best_action(
                parsed,
                time_budget=self.search_time_budget,
                root_actions=candidates,
                stats=stats,
            )
            self.last_search_stats = stats
            print(
                f"[FlipFourBot] {turn}: {chosen} value={value} depth={depth} "
                f"nodes={stats.nodes} tt_hits={stats.tt_hits} "
                f"cutoffs={stats.cutoffs} elapsed={stats.elapsed:.3f}s"
            )
        except Exception:
            traceback.print_exc()
            chosen = candidates[0]
            self.last_search_stats = stats

        candidate_set = set(candidates)
        if chosen not in candidate_set:
            print("[FlipFourBot] search returned non-candidate; using legal fallback")
            chosen = candidates[0]
        try:
            apply_action(parsed, chosen)
        except ValueError as exc:
            print(f"[FlipFourBot] final local revalidation failed: {exc}")
            chosen = candidates[0]
        if chosen not in server_set:
            chosen = fallback
        return self._to_sdk_move(chosen)

    async def on_game_end(self, winner_value: str | None, state: GameStateEnd) -> None:
        own = _turn_value(state.my_side)
        winner_text = getattr(winner_value, "value", winner_value)
        result = "draw" if winner_text is None else ("win" if str(winner_text) == own else "loss")
        print(f"[FlipFourBot] game end result={result} winner={winner_text}")


def make_bot(practice=False, environ=None) -> FlipFourBot:
    environ = os.environ if environ is None else environ
    config = read_configuration(practice, environ)
    return FlipFourBot(
        bot_id=config[BOT_ID_KEY],
        api_key=config[API_KEY_KEY],
        search_time_budget=validate_search_time_budget(
            environ.get(BUDGET_KEY, "5.0")
        ),
    )


def run(argv=None) -> None:
    practice = parse_cli(sys.argv[1:] if argv is None else argv)
    config = read_configuration(practice)
    bot = make_bot(practice)
    if practice:
        start_practice(
            bot,
            room_id=config[ROOM_ID_KEY],
            game_server_ws=config[GAME_SERVER_KEY],
        )
    else:
        start(
            bot,
            GameType.FLIPFOUR,
            matchmaker_url=os.environ.get(MATCHMAKER_KEY, DEFAULT_MATCHMAKER_URL),
        )


if __name__ == "__main__":
    try:
        run()
    except ConfigurationError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        raise SystemExit(2)
