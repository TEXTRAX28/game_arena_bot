"""GameArena SDK 0.5.3 adapter for the FlipFlop search bot."""

from collections import Counter
import math
import os
import sys
import traceback
from pathlib import Path

from dotenv import load_dotenv
from game_ai_arena_sdk import (
    Bot,
    GameStateLoop,
    GameType,
    Move as SDKMove,
    start,
    start_practice,
)

from engine import (
    COLOR,
    EMPTY,
    Move as EngineMove,
    apply_generated_move,
    current_threat,
    idx,
    legal_recaptures,
    legal_moves,
    parse_board,
)
from search import SearchStats, best_move


PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = PROJECT_ROOT / ".env"
VALID_MODES = ("3x3", "5x5")


class ConfigurationError(ValueError):
    """Configuration is missing or invalid; messages never include values."""


def load_environment(path=ENV_PATH) -> None:
    """Load missing `.env` keys without replacing runtime environment values."""
    load_dotenv(path, override=False)


load_environment()


def validate_mode(mode: str) -> str:
    normalized = str(mode)
    if normalized not in VALID_MODES:
        raise ConfigurationError(
            f"invalid mode {mode!r}; expected exactly '3x3' or '5x5'"
        )
    return normalized


def required_environment(mode: str, practice: bool) -> tuple[str, ...]:
    suffix = validate_mode(mode).upper()
    keys = (
        f"GAME_ARENA_BOT_ID_{suffix}",
        f"GAME_ARENA_API_KEY_{suffix}",
    )
    if practice:
        keys += (f"ROOM_ID_{suffix}", f"GAME_SERVER_WS_{suffix}")
    return keys


def read_configuration(mode: str, practice: bool, environ=None) -> dict[str, str]:
    environ = os.environ if environ is None else environ
    keys = required_environment(mode, practice)
    missing = [key for key in keys if not environ.get(key)]
    if missing:
        raise ConfigurationError(
            "missing required environment keys: " + ", ".join(missing)
        )
    return {key: environ[key] for key in keys}


def validate_search_time_budget(value) -> float:
    try:
        budget = float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigurationError(
            "SEARCH_TIME_BUDGET must be a finite non-negative number"
        ) from exc
    if not math.isfinite(budget) or budget < 0:
        raise ConfigurationError(
            "SEARCH_TIME_BUDGET must be a finite non-negative number"
        )
    return budget


def parse_cli(argv) -> tuple[str, bool]:
    if not 1 <= len(argv) <= 2:
        raise ConfigurationError("usage: bot.py [3x3|5x5] [practice]")
    mode = validate_mode(argv[0])
    if len(argv) == 2 and argv[1] != "practice":
        raise ConfigurationError("second argument must be exactly 'practice'")
    return mode, len(argv) == 2


def infer_home_rows_safely(board, n: int):
    """Infer orientation only when both extreme rows identify one colour each."""
    def row_colors(row):
        return {
            COLOR[board[idx(col, row, n)]]
            for col in range(n)
            if board[idx(col, row, n)] != EMPTY
        }

    top, bottom = row_colors(0), row_colors(n - 1)
    if top == {"black"} and bottom == {"white"}:
        return {"black": 0, "white": n - 1}
    if top == {"white"} and bottom == {"black"}:
        return {"black": n - 1, "white": 0}
    return None


class FlipFlopBot(Bot):
    def __init__(self, *args, search_time_budget=5.0, **kwargs):
        super().__init__(*args, **kwargs)
        self.search_time_budget = validate_search_time_budget(search_time_budget)
        self._home_row = None
        self._board_size = None
        self._history = Counter()
        self._last_sequence_board = None
        self._last_observed_board = None
        self.last_search_stats = None

    def _record_sequence_board(self, board) -> None:
        if board != self._last_sequence_board:
            self._history[board] += 1
            self._last_sequence_board = board

    def _record_observed_board(self, board) -> None:
        # A -> predicted B -> observed A is a duplicate/retry: one opponent
        # move cannot undo our moved piece. A true recurrence has an
        # intervening distinct observed board, which advances this marker.
        if board != self._last_observed_board:
            self._record_sequence_board(board)
            self._last_observed_board = board

    async def on_game_start(self, state: GameStateLoop) -> None:
        """Record the SDK-provided initial board before the first move callback."""
        board, n = parse_board(state.board)
        self._board_size = n
        self._home_row = infer_home_rows_safely(board, n)
        self._history.clear()
        self._last_sequence_board = None
        self._last_observed_board = None
        self.last_search_stats = None
        self._record_observed_board(board)

    @staticmethod
    def _server_moves(state: GameStateLoop):
        return [
            EngineMove(piece.pos, destination)
            for piece in state.legal_moves
            for destination in piece.valid_moves
        ]

    @staticmethod
    def _server_fallback(state: GameStateLoop) -> EngineMove:
        for piece in state.legal_moves:
            if piece.valid_moves:
                return EngineMove(piece.pos, piece.valid_moves[0])
        raise RuntimeError("server supplied no legal FlipFlop move")

    def _finalize_move(self, board, n: int, move: EngineMove) -> SDKMove:
        """Record the submitted move's predicted board and create the SDK move."""
        predicted = apply_generated_move(board, n, move)
        self._record_sequence_board(predicted)
        return SDKMove(from_pos=move.frm, to_pos=move.to)

    def _candidate_fallback(self, board, n: int, turn: str, candidates):
        """Prefer a surviving recapture, then the stable first candidate."""
        if current_threat(board, n, turn, self._home_row) is not None:
            recaptures = legal_recaptures(
                board,
                n,
                turn,
                self._home_row,
                moves=candidates,
            )
            if recaptures:
                return recaptures[0]
        return candidates[0]

    async def on_move(self, state: GameStateLoop) -> SDKMove:
        board, n = parse_board(state.board)
        turn_value = getattr(state.current_turn, "value", state.current_turn)
        turn = str(turn_value).lower()

        if self._board_size is None:
            self._board_size = n
        elif self._board_size != n:
            raise RuntimeError("bot instance received a different board size")
        self._record_observed_board(board)

        if self._home_row is None:
            self._home_row = infer_home_rows_safely(board, n)
        if self._home_row is None:
            # Defensive fallback if a callback is missing or its board cannot
            # establish orientation unambiguously. Never guess home rows.
            return self._finalize_move(board, n, self._server_fallback(state))

        server_moves = self._server_moves(state)
        server_pairs = {(move.frm, move.to) for move in server_moves}
        local_moves = legal_moves(board, n, turn, self._home_row)
        local_pairs = {(move.frm, move.to) for move in local_moves}
        if server_pairs != local_pairs:
            print(
                "[FlipFlopBot] rules mismatch "
                f"local_only={sorted(local_pairs - server_pairs)} "
                f"server_only={sorted(server_pairs - local_pairs)}"
            )

        candidates = [
            move for move in local_moves if (move.frm, move.to) in server_pairs
        ]
        if not candidates:
            print("[FlipFlopBot] no local/server intersection; using server fallback")
            return self._finalize_move(board, n, self._server_fallback(state))
        candidate_pairs = {(move.frm, move.to) for move in candidates}

        stats = SearchStats()
        try:
            move, value, depth = best_move(
                board,
                n,
                turn,
                None,
                self._home_row,
                time_budget=self.search_time_budget,
                root_moves=candidates,
                known_history=self._history.copy(),
                stats=stats,
            )
            self.last_search_stats = stats
            print(
                f"[FlipFlopBot] {turn}: {move} value={value} depth={depth} "
                f"nodes={stats.nodes} tt_hits={stats.tt_hits}"
            )
        except Exception:
            traceback.print_exc()
            move = self._candidate_fallback(board, n, turn, candidates)
            self.last_search_stats = stats

        if move is None or (move.frm, move.to) not in candidate_pairs:
            move = self._candidate_fallback(board, n, turn, candidates)

        return self._finalize_move(board, n, move)


def make_bot(mode: str, practice=False, environ=None) -> FlipFlopBot:
    mode = validate_mode(mode)
    environ = os.environ if environ is None else environ
    config = read_configuration(mode, practice, environ)
    suffix = mode.upper()
    return FlipFlopBot(
        bot_id=config[f"GAME_ARENA_BOT_ID_{suffix}"],
        api_key=config[f"GAME_ARENA_API_KEY_{suffix}"],
        search_time_budget=validate_search_time_budget(
            environ.get("SEARCH_TIME_BUDGET", "5.0")
        ),
    )


def run(argv=None) -> None:
    mode, practice = parse_cli(sys.argv[1:] if argv is None else argv)
    config = read_configuration(mode, practice)
    bot = make_bot(mode, practice)
    suffix = mode.upper()
    if practice:
        start_practice(
            bot,
            room_id=config[f"ROOM_ID_{suffix}"],
            game_server_ws=config[f"GAME_SERVER_WS_{suffix}"],
        )
    else:
        game_type = (
            GameType.FLIPFLOP_5X5
            if mode == "5x5"
            else GameType.FLIPFLOP_3X3
        )
        start(
            bot,
            game_type,
            matchmaker_url=os.environ.get(
                "MATCHMAKER_URL", "ws://192.168.3.143:4200/matchmaking/ws"
            ),
        )


if __name__ == "__main__":
    try:
        run()
    except ConfigurationError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        raise SystemExit(2)
