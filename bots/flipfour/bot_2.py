"""Minimal random-move FlipFour bot: a connectivity smoke test, not a competitor.

Reuses the same FLIPFOUR credentials/addresses as bot.py (from .env) but skips
all local rules/search logic and just picks a random server-offered move.
Purpose: isolate whether ranked-matchmaking failures are server-side (this bot
hits the same wall too) or specific to the full bot's own logic.

Usage: ``python bot_2.py [practice]``. With no argument it joins FlipFour
ranked matchmaking; ``practice`` connects to the configured practice room.
"""

from __future__ import annotations

import os
from pathlib import Path
import random
import sys

from dotenv import load_dotenv
from game_ai_arena_sdk import Bot, GameStateLoop, GameType, Move, start, start_practice

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env", override=False)


BOT_ID = os.environ["3fb233e0-fe36-4977-ae53-db38c5a0e858"]
API_KEY = os.environ["eA8F1RATuxfNMKy7s5Ee6xFGf3DAZ7oVUCEN-D3eQKBZyG4Uz1OT4yn30YeLkFbV"]
ROOM_ID = os.environ.get("22198724-ef41-4453-8b2e-6d88a4678380", "")
GAME_SERVER_WS = os.environ.get("GAME_SERVER_WS_FLIPFOUR", "")
MATCHMAKER_URL = os.environ.get(
    "MATCHMAKER_URL_FLIPFOUR", "ws://192.168.3.143:4200/matchmaking/ws"
)


class MyBot(Bot):
    async def on_move(self, state: GameStateLoop) -> Move:
        piece = random.choice(state.legal_moves)
        dest = random.choice(piece.valid_moves)
        return Move(from_pos=piece.pos, to_pos=dest)


def run(argv=None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    practice = argv == ["practice"]

    bot = MyBot(bot_id=BOT_ID, api_key=API_KEY)

    if practice:
        start_practice(bot, room_id=ROOM_ID, game_server_ws=GAME_SERVER_WS)
    else:
        start(bot, GameType.FLIPFOUR, matchmaker_url=MATCHMAKER_URL)


if __name__ == "__main__":
    run()
