"""GameArena SDK adapter for the Rust-backed FlipFlop engine.

Reuses the validated Python `engine.py` from bots/flipflop for board parsing
and bookkeeping (wire format, home-row inference, history tracking) and
delegates the actual move search to the compiled `flipflop_engine` Rust
binary over a persistent stdio JSON pipe (see flipflop_rust/src/main.rs).
Every network/auth/matchmaking detail is handled by the same SDK glue
pattern as bots/flipflop/bot.py -- only the search itself moved.
"""

import json
import math
import os
import subprocess
import sys
import traceback
from pathlib import Path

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

FLIPFLOP_RUST_DIR = Path(__file__).resolve().parent
FLIPFLOP_DIR = FLIPFLOP_RUST_DIR.parent / "flipflop"
sys.path.insert(0, str(FLIPFLOP_DIR))

from engine import (  # noqa: E402
    COLOR,
    EMPTY,
    apply_generated_move,
    board_to_str,
    idx,
    label,
    legal_moves,
    parse_board,
    parse_label,
)

PROJECT_ROOT = FLIPFLOP_RUST_DIR.parents[1]
ENV_PATH = PROJECT_ROOT / ".env"
VALID_MODES = ("3x3", "5x5")
ENGINE_BINARY = FLIPFLOP_RUST_DIR / "target" / "release" / "flipflop_engine.exe"


class ConfigurationError(ValueError):
    """Configuration is missing or invalid; messages never include values."""


def load_environment(path=ENV_PATH) -> None:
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


def validate_search_threads(value) -> int:
    try:
        threads = int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigurationError("SEARCH_THREADS must be a positive integer") from exc
    if threads < 1:
        raise ConfigurationError("SEARCH_THREADS must be a positive integer")
    return threads


def parse_cli(argv) -> tuple[str, bool]:
    if not 1 <= len(argv) <= 2:
        raise ConfigurationError("usage: bot.py [3x3|5x5] [practice]")
    mode = validate_mode(argv[0])
    if len(argv) == 2 and argv[1] != "practice":
        raise ConfigurationError("second argument must be exactly 'practice'")
    return mode, len(argv) == 2


def infer_home_rows_safely(board, n: int):
    """Infer orientation only when both extreme rows identify one colour
    each. Copied from bots/flipflop/bot.py (same validated logic) rather than
    cross-importing between sibling bot modules, which are otherwise
    independent SDK adapters."""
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


class RustEngine:
    """Owns one persistent `flipflop_engine` subprocess for the bot's life.

    One JSON request per line in, one JSON response per line out -- see
    flipflop_rust/src/main.rs. Spawning once and reusing the process avoids
    per-move process-start overhead and lets the OS keep the binary's pages
    warm across the whole game.
    """

    def __init__(self, binary_path: Path = ENGINE_BINARY):
        if not binary_path.exists():
            raise ConfigurationError(
                f"Rust engine binary not found at {binary_path}; "
                "run `cargo build --release` in bots/flipflop_rust first"
            )
        self._proc = subprocess.Popen(
            [str(binary_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=sys.stderr,
            text=True,
            bufsize=1,
        )

    def best_move(
        self,
        board_wire: str,
        turn: str,
        black_home_row: int,
        white_home_row: int,
        time_budget_s: float,
        history: list[str],
        since_capture: int = 0,
        threads: int = 1,
    ) -> dict:
        if self._proc.poll() is not None:
            raise RuntimeError("Rust engine process is not running")
        request = {
            "board": board_wire,
            "turn": turn,
            "black_home_row": black_home_row,
            "white_home_row": white_home_row,
            "time_budget_ms": max(0, int(time_budget_s * 1000)),
            "history": history,
            "since_capture": since_capture,
            "threads": validate_search_threads(threads),
        }
        assert self._proc.stdin is not None and self._proc.stdout is not None
        self._proc.stdin.write(json.dumps(request) + "\n")
        self._proc.stdin.flush()
        line = self._proc.stdout.readline()
        if not line:
            raise RuntimeError("Rust engine process closed its output unexpectedly")
        response = json.loads(line)
        if "error" in response:
            raise RuntimeError(f"Rust engine reported an error: {response['error']}")
        return response

    def close(self) -> None:
        if self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._proc.kill()


class FlipFlopRustBot(Bot):
    def __init__(self, *args, search_time_budget=5.0, search_threads=1, **kwargs):
        super().__init__(*args, **kwargs)
        self.search_time_budget = validate_search_time_budget(search_time_budget)
        self.search_threads = validate_search_threads(search_threads)
        self._engine = RustEngine()
        self._home_row = None
        self._board_size = None
        # Board-only wire strings, chronological, root inclusive -- matches
        # the Rust engine's expected `history` contract (see main.rs).
        self._board_history: list[str] = []
        self._last_sequence_board = None
        # Our locally predicted post-move board is speculative until a later
        # authoritative callback proves the server accepted it. It must never
        # enter repetition history or advance staleness merely because we
        # submitted a move: the SDK can retry the same authoritative root.
        self._pending_own_board = None
        self._pending_turn = None
        self._since_capture = 0
        self.last_response: dict | None = None

    async def on_game_start(self, state: GameStateLoop) -> None:
        board, n = parse_board(state.board)
        self._board_size = n
        self._home_row = infer_home_rows_safely(board, n)
        self._board_history = []
        self._last_sequence_board = None
        self._pending_own_board = None
        self._pending_turn = None
        self._since_capture = 0
        self.last_response = None
        self._record_observed_board(board, n)

    def _record_sequence_board(self, board, n: int) -> None:
        if board == self._last_sequence_board:
            return
        if self._last_sequence_board is not None:
            self._since_capture = _next_since_capture(
                self._last_sequence_board, board, self._since_capture
            )
        self._board_history.append(board_to_str(board, n))
        self._last_sequence_board = board

    def _opponent_transition_reaches(self, pending, observed, n: int) -> bool:
        """Verify that ``observed`` is one opponent move after ``pending``.

        This uses the validated Python rules engine already imported by the
        adapter. A failed proof never commits the speculative board; the
        authoritative observation remains usable as a conservative new root.
        """
        if self._pending_turn not in ("white", "black") or self._home_row is None:
            return False
        opponent = "black" if self._pending_turn == "white" else "white"
        return any(
            apply_generated_move(pending, n, move) == observed
            for move in legal_moves(pending, n, opponent, self._home_row)
        )

    def _record_observed_board(self, board, n: int):
        """Reconcile one authoritative SDK board with a pending prediction.

        Returns the accepted predicted board when the observation proved the
        expected two-ply sequence. Callers use that only for enemy-move output.
        """
        if self._last_sequence_board is None:
            self._record_sequence_board(board, n)
            return None

        pending = self._pending_own_board
        if board == self._last_sequence_board:
            # Same authoritative root: submission retry. Discard the pending
            # prediction rather than inventing A -> B -> A history.
            self._pending_own_board = None
            self._pending_turn = None
            return None

        accepted_pending = None
        if pending is not None and self._opponent_transition_reaches(pending, board, n):
            self._record_sequence_board(pending, n)
            accepted_pending = pending
        elif pending is not None:
            print(
                "[FlipFlopRustBot] warning: authoritative board did not match "
                "one legal opponent move after the pending submission; "
                "discarding the unverified prediction"
            )

        # Either this is the verified C in A -> B -> C, or it is an
        # authoritative discontinuity. In the latter case we intentionally
        # record only C, never an unverified phantom B.
        self._record_sequence_board(board, n)
        self._pending_own_board = None
        self._pending_turn = None
        return accepted_pending

    async def on_game_end(self, winner: str | None, state: GameStateEnd) -> None:
        self._engine.close()

    async def on_disconnect(self, reason: str) -> None:
        self._engine.close()

    def _print_enemy_move(self, previous, board, n: int) -> None:
        """Diff against our last-submitted position to reveal the opponent's
        move, which the SDK otherwise never reports directly."""
        if previous is None or len(previous) != len(board):
            return
        changed = [i for i in range(len(board)) if previous[i] != board[i]]
        if len(changed) != 2:
            return
        i, j = changed
        src, dst = (i, j) if board[i] == EMPTY else (j, i)
        frm = label(src % n, src // n, n)
        to = label(dst % n, dst // n, n)
        print(f"[FlipFlopRustBot] enemy moved: {frm} -> {to}")

    async def on_move(self, state: GameStateLoop) -> SDKMove:
        board, n = parse_board(state.board)
        turn_value = getattr(state.current_turn, "value", state.current_turn)
        turn = str(turn_value).lower()

        if self._board_size is None:
            self._board_size = n
        elif self._board_size != n:
            raise RuntimeError("bot instance received a different board size")
        if self._home_row is None:
            self._home_row = infer_home_rows_safely(board, n)
        accepted_pending = self._record_observed_board(board, n)
        self._print_enemy_move(accepted_pending, board, n)
        wire = board_to_str(board, n)
        print(f"[FlipFlopRustBot] side={turn} board: {wire}")

        try:
            response = self._engine.best_move(
                wire,
                turn,
                self._home_row["black"],
                self._home_row["white"],
                self.search_time_budget,
                list(self._board_history),
                since_capture=self._since_capture,
                threads=self.search_threads,
            )
        except Exception:
            traceback.print_exc()
            raise
        self.last_response = response
        print(
            f"[FlipFlopRustBot] {turn}: {response['from']}->{response['to']} "
            f"value={response['value']} depth={response['depth']} "
            f"nodes={response['nodes']} tt_hits={response['tt_hits']}"
        )

        move = SDKMove(from_pos=response["from"], to_pos=response["to"])
        self._pending_own_board = _predict_board(
            board, n, response["from"], response["to"]
        )
        self._pending_turn = turn
        return move


def _predict_board(board, n: int, frm: str, to: str):
    """Apply our own chosen move locally so `_print_enemy_move` has a
    baseline to diff the server's next board against."""
    from_idx = idx(*parse_label(frm, n), n)
    to_idx = idx(*parse_label(to, n), n)
    piece = board[from_idx]
    flip = {"a": "b", "b": "a", "x": "y", "y": "x"}
    result = list(board)
    result[from_idx] = EMPTY
    result[to_idx] = flip[piece]
    return tuple(result)


def _next_since_capture(previous, current, since_capture: int) -> int:
    """Advance the staleness clock for one chronological board transition.

    FlipFlop never creates pieces, so a lower occupied-square count exactly
    identifies a capture. The caller only invokes this for a real move, not
    for duplicate SDK snapshots.
    """
    if len(previous) != len(current):
        raise ValueError("cannot track captures across different board sizes")
    previous_pieces = sum(cell != EMPTY for cell in previous)
    current_pieces = sum(cell != EMPTY for cell in current)
    if current_pieces < previous_pieces:
        return 0
    return min(since_capture + 1, 65_535)


def make_bot(mode: str, practice=False, environ=None) -> FlipFlopRustBot:
    mode = validate_mode(mode)
    environ = os.environ if environ is None else environ
    config = read_configuration(mode, practice, environ)
    suffix = mode.upper()
    return FlipFlopRustBot(
        bot_id=config[f"GAME_ARENA_BOT_ID_{suffix}"],
        api_key=config[f"GAME_ARENA_API_KEY_{suffix}"],
        search_time_budget=validate_search_time_budget(
            environ.get("SEARCH_TIME_BUDGET", "5.0")
        ),
        search_threads=validate_search_threads(environ.get("SEARCH_THREADS", "1")),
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
