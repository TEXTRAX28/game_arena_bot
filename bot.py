import os
import sys
from pathlib import Path

from game_ai_arena_sdk import Bot, GameType, Move, GameStateLoop, start, start_practice
from engine import parse_board, infer_home_rows, infer_pending
from search import best_move

ENV_PATH = Path(__file__).parent / '.env'


def load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        k, v = line.split('=', 1)
        os.environ.setdefault(k.strip(), v.strip())


load_env(ENV_PATH)


class FlipFlopBot(Bot):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._home_row = None  # locked in from the first board this bot sees

    async def on_move(self, state: GameStateLoop) -> Move:
        board, n = parse_board(state.board)
        turn = state.current_turn.value if hasattr(state.current_turn, "value") else state.current_turn

        if self._home_row is None:
            self._home_row = infer_home_rows(board, n)
            print(f"[FlipFlopBot] inferred home rows: {self._home_row}")

        pending = infer_pending(board, n, self._home_row)

        mv, val, depth = best_move(
            board, n, turn, pending, self._home_row,
            time_budget=float(os.environ.get("SEARCH_TIME_BUDGET", "8.0")),
        )
        print(f"[FlipFlopBot] {turn} to move, pending={pending}: {mv} value={val} depth={depth}")

        legal = {(m.pos, v) for m in state.legal_moves for v in m.valid_moves}
        if mv is None or (mv.frm, mv.to) not in legal:
            # Our local rules model disagreed with the server -- don't risk
            # sending an illegal move, just take any move the server confirms.
            print("[FlipFlopBot] local move not in server legal_moves, falling back")
            piece = state.legal_moves[0]
            return Move(from_pos=piece.pos, to_pos=piece.valid_moves[0])
        return Move(from_pos=mv.frm, to_pos=mv.to)


def make_bot(mode: str) -> FlipFlopBot:
    suffix = mode.upper()  # "3x3" -> "3X3", "5x5" -> "5X5"
    return FlipFlopBot(
        bot_id=os.environ[f"GAME_ARENA_BOT_ID_{suffix}"],
        api_key=os.environ[f"GAME_ARENA_API_KEY_{suffix}"],
    )


if __name__ == "__main__":
    # usage: python bot.py [3x3|5x5] [practice]
    mode = sys.argv[1] if len(sys.argv) > 1 else "3x3"
    practice = len(sys.argv) > 2 and sys.argv[2] == "practice"
    suffix = mode.upper()
    bot = make_bot(mode)
    if practice:
        start_practice(bot, room_id=os.environ[f"ROOM_ID_{suffix}"], game_server_ws=os.environ[f"GAME_SERVER_WS_{suffix}"])
    else:
        game_type = GameType.FLIPFLOP_5X5 if mode == "5x5" else GameType.FLIPFLOP_3X3
        start(bot, game_type, matchmaker_url=os.environ.get("MATCHMAKER_URL", "ws://192.168.3.143:4200/matchmaking/ws"))
