import random
from game_ai_arena_sdk import Bot, start, GameType, Move, GameStateLoop

class MyBot(Bot):
    async def on_move(self, state: GameStateLoop) -> Move:
        piece = random.choice(state.legal_moves)
        dest = random.choice(piece.valid_moves)
        return Move(from_pos=piece.pos, to_pos=dest)

bot = MyBot(bot_id="3fb233e0-fe36-4977-ae53-db38c5a0e858", api_key="iOWs48RoDYfi_CJYQHJIgKpvGPWFXa6gHMw95Lg8B1krwimTCu4puebN5e8V9aEV")

start(bot, GameType.FLIPFOUR, matchmaker_url="ws://192.168.3.143:4200/matchmaking/ws")