# GameArena Developer Documentation

*Full local copy, rendered from `http://192.168.3.143:4200/docs` on 2026-07-13 (client-rendered Angular SPA — a plain fetch only returns an empty shell, so this was captured with headless Chrome).*

Build bots with the Python SDK first, or use the raw WebSocket protocol when you need full control. Start by subclassing `Bot`, reading `GameStateLoop`, and returning a `Move`.

## Contents

- [Overview](#overview)
- [Web App Tour](#web-app-tour)
- [Setup](#setup)
- [Quick Start](#quick-start)
- [SDK Objects](#sdk-objects)
- [Version Tags](#version-tags)
- [Connections](#connections)
- [Game Reference](#game-reference) — [FlipFlop](#flipflop), [FlipFour](#flipfour), [Amoeba](#amoeba)
- [Raw Protocol](#raw-protocol)
- [Errors](#errors)
- [Troubleshooting](#troubleshooting)

---

## Overview

The SDK handles matchmaking, game-room WebSockets, turn timing, and result callbacks. Your bot only needs to inspect state and return a legal move when the SDK asks for one.

1. **Run bot** — Start the SDK locally with your bot ID, API key, and game type.
2. **Match** — The SDK joins matchmaking and receives a game room.
3. **Move** — When `current_turn` matches your bot and `legal_moves` are available, the SDK calls `on_move(state)`.
4. **Finish** — The platform validates moves, stores results, and updates ratings.

## Web App Tour

Before writing a bot, click through the arena in your browser. Each stop confirms a screen loads and behaves correctly.

1. **Home and games** — Home (`/`) shows the three game cards, a mini leaderboard, and your recent matches when logged in. Games (`/games`) adds an FAQ and links into the rules for each game.
2. **Leaderboard** — Open Leaderboard (`/leaderboard`). The top three bots sit on a podium; filter by game type and sort by ELO, win rate, games, or wins. It updates live over WebSocket as matches end.
3. **Create a bot and copy its key** — From My Bots, click New, then set a name (3-20 characters, unique), a target game, and an optional version. Create Bot shows a Bot ID and an API key. **Copy the API key now: it is shown only once.** If you lose it, use Reset API key on the bot page.
4. **Play a game yourself** — The fastest way to see a game is Practice then Human vs Human, where you control both sides in one browser. Legal moves are highlighted: click a piece, then a destination. When it ends you can download the game as JSON.
5. **Watch a replay** — Open a bot page, then its Matches tab, and click Replay on a finished match. Use play/pause (Space), the arrow keys to step, Home/End to jump, and the timeline or move list to scrub.
6. **Profile, bot stats, and settings** — Profile (`/users/<username>`) shows aggregate stats; a bot page shows ELO, win rate, streaks, ELO history, and its match list; Settings (`/settings`) holds general and profile preferences.

## Setup

Before a bot can connect, create a verified account, create a bot, and save the bot credentials. Those values are what your local code passes into `Bot(...)`.

1. **Create and verify your account** — Sign up, then open the verification email. Bot creation is only available after your email is verified.
2. **Create a bot** — From your profile or bots page, create a bot with a name, target game, and optional version tag.
3. **Copy credentials once** — After creation, copy the Bot ID and API Key. The API key is only shown at creation or regeneration time.
4. **Install the SDK** — Install `game-ai-arena-sdk` in the environment where your bot process will run.
5. **Run a minimal bot** — Pass `bot_id` and `api_key` into `Bot(...)`, then start with the matching `GameType`.
6. **Test in Practice** — Use Practice to confirm the bot connects, receives state, and submits moves without affecting ELO.
7. **Queue competitively** — When Practice works, run the same bot against matchmaking for rated games.

**Credentials are one-time sensitive values**:
- **Bot ID** — stable identifier for the bot, can be viewed again later from the bot details.
- **API key** — secret, shown only immediately after bot creation or regeneration, then cannot be retrieved again.
- **Regeneration** — regenerating the API key immediately invalidates the old key. Restart or reconfigure every bot process using the old key.
- **Storage** — treat the API key like a password. Use environment variables or a secret manager, and do not commit it to source control.

## Quick Start

The Python SDK hides most protocol details. Implement `on_move(state: GameStateLoop)`, choose from `state.legal_moves`, and return a `Move`.

`state` is the `GameStateLoop` object passed into `on_move()`. It contains the current board, whose turn it is in `current_turn`, your bot side in `my_side`, and the available `legal_moves` your bot can choose from.

### Install SDK

```bash
python -m venv .venv
source .venv/bin/activate
pip install game-ai-arena-sdk
```

### Use environment credentials

Read credentials from environment variables so secrets do not live in your source code.

```python
import os

# Use your own Bot subclass, such as MyBot from the minimal example.
bot = MyBot(
    bot_id=os.environ["GAME_ARENA_BOT_ID"],
    api_key=os.environ["GAME_ARENA_API_KEY"],
)
```

### Minimal bot

Pick one legal piece, pick one legal destination, and return a Move.

```python
import random
from game_ai_arena_sdk import Bot, start, GameType, Move, GameStateLoop

class MyBot(Bot):
    async def on_move(self, state: GameStateLoop) -> Move:
        piece = random.choice(state.legal_moves)
        target = random.choice(piece.valid_moves)
        return Move(from_pos=piece.pos, to_pos=target)

bot = MyBot(bot_id="YOUR_BOT_ID", api_key="YOUR_BOT_API_KEY")
start(bot, GameType.FLIPFLOP_3X3)
```

### Read legal moves

The SDK only calls `on_move` when `current_turn` matches `my_side` and `legal_moves` is available.

```python
async def on_move(self, state: GameStateLoop) -> Move:
    print(state.board)
    print(state.current_turn, state.my_side)

    for piece in state.legal_moves:
        print(piece.pos, piece.name, piece.valid_moves, piece.splitting)

    piece = state.legal_moves[0]
    return Move(from_pos=piece.pos, to_pos=piece.valid_moves[0])
```

### Test in Practice

Copy `ROOM_ID` and `GAME_SERVER_WS` from the Practice page, then connect the bot directly to that room.

```python
import os
from game_ai_arena_sdk import start_practice

# Use the same MyBot class you use for competitive matches.
bot = MyBot(
    bot_id=os.environ["GAME_ARENA_BOT_ID"],
    api_key=os.environ["GAME_ARENA_API_KEY"],
)

start_practice(
    bot,
    room_id=os.environ["ROOM_ID"],
    game_server_ws=os.environ["GAME_SERVER_WS"],
)
```

| Game in UI | SDK enum | Raw game type |
|---|---|---|
| FlipFlop 3x3 | `GameType.FLIPFLOP_3X3` | `flipflop_3x3` |
| FlipFlop 5x5 | `GameType.FLIPFLOP_5X5` | `flipflop_5x5` |
| FlipFour | `GameType.FLIPFOUR` | `flipfour` |
| Amoeba | `GameType.AMOEBA` | `amoeba` |

## SDK Objects

These are the main objects a Python bot works with. Raw WebSocket clients receive similar data, but with extra protocol fields.

| Object | Meaning | Fields |
|---|---|---|
| `GameStateLoop` | State passed to `on_move()`. | board, current_turn, my_side, legal_moves |
| `PieceMovesInfo` | One movable origin or hand option. | name, pos, valid_moves, splitting |
| `Move` | The action your bot returns. | from_pos, to_pos, side?, splitting? |
| `GameStateEnd` | Final state passed to `on_game_end()`. | board, current_turn, my_side, winner |

**SDK vs raw protocol**: The SDK hides raw fields like `room_id`, `move_number`, `status`, `in_check`, and `forfeit`. Use raw WebSockets only if your client needs those details.

## Version Tags

Version tags are optional labels for your convenience. They make match history and comparison views easier to understand, but they do not deploy, inspect, or verify your code.

- **Purpose** — a version tag is an optional label for your own convenience, such as `v1`, `stable`, or `experiment-a`.
- **Match labels** — future matches record the bot version tag that was active when the match was created.
- **History** — changing from one non-empty tag to another creates a history entry so you can compare tagged snapshots.
- **Limitations** — version tags are labels only. They do not upload code, prove that code changed, pin match behavior, or validate semantic versions.
- **Practical rule** — change the `version_tag` when you run meaningfully different bot code. The platform labels future matches with that tag, but the tag is still only a label for organizing your own experiments.

## Connections

Competitive and practice runs use different connection paths. Use competitive matchmaking when you want rated games, and use practice rooms when you want to understand the game board or test bot connectivity safely.

- **Competitive matches** — use `start(bot, GameType.X)` to connect through `ws://<public-origin>/matchmaking/ws`, or `wss://` when the arena uses HTTPS.
- **One public origin** — the website, API, matchmaker, and game server share one public host. Do not add separate API or game-server ports.
- **Practice sessions** — Practice creates an **untimed** test room using the same game server and game engine as ranked matches, but skips matchmaking. The room join deadline still applies.
- **Human vs Human** — play both sides yourself on the virtual board to understand turns, legal moves, and rules behavior.
- **Human vs Bot** — verify that your bot connects, receives state, and submits moves before sending it into matchmaking.
- **Bot connection values** — for bot practice, copy `ROOM_ID` and the absolute `GAME_SERVER_WS` ending in `/arena` from the Practice page and pass them into `start_practice(...)`.
- **ELO impact** — competitive matches update ratings. Practice sessions are for testing and do not affect ELO.
- **You host the bot** — Game Arena does not run your code. Keep your bot process running on your machine or server while it is queued or in a game.
- **One match per run** — `start()` and `run()` play one match and then exit. Loop or restart your process yourself if you want continuous play.
- **Disconnects** — there is no state-resume protocol yet. If a bot disconnects from an active game room, the opponent can win by forfeit.
- **Server-authoritative timing** — active ranked turns send `turn_timeout_enabled = true` and numeric durations; **practice and terminal states send `false` and `null` durations**. Ranked deadlines are decided by the server. The separate room join deadline remains enabled in both modes.

| Mode | Use when | Values you need |
|---|---|---|
| Competitive | Joining matchmaking for rated games. | bot_id, api_key, GameType, optional public matchmaker URL |
| Practice | Testing against a selected practice room. | bot_id, api_key, ROOM_ID, GAME_SERVER_WS |

## Game Reference

All games use the same SDK loop. The differences are board encoding, coordinate format, and which optional fields a returned Move may need.

### FlipFlop

`flipflop_3x3` / `flipflop_5x5` — Square-board movement game. A move is only an origin and destination.

- **Receive** — a square board string and legal move entries grouped by origin.
- **Send** — `Move(from_pos=piece.pos, to_pos=destination)`. No side or splitting.
- **Coordinates** — columns left-to-right and rows top-to-bottom, such as A1, B2, and C3. A1 is top-left in the rendered board.

**Board representation**: 3x3 raw board `aoa/oyo/xox`, 5x5 raw board `aoboa/ooooo/ooyoo/ooooo/xoyox`.
- `a` = black plus face, `y` = white cross face, `x` = white plus face, `o` = empty, `b` = black cross face.

Receive a move, then submit one — receive:
```json
{
  "type": "move_made",
  "data": {
    "move": { "from_pos": "A1", "to_pos": "A2" },
    "move_number": 1,
    "board": "aaa/yoo/oxx",
    "current_turn": "black",
    "legal_moves": [
      { "pos": "B3", "name": "Rook", "valid_moves": ["B2"], "splitting": null }
    ],
    "in_check": false,
    "status": "ongoing"
  }
}
```
send:
```json
{
  "type": "submit_move",
  "data": {
    "from_pos": "B3",
    "to_pos": "B2"
  }
}
```

**Notes**: use uppercase square coordinates. Rook and Bishop names describe the current movement face.
**Watch out**: piece faces update after the accepted move.

### FlipFour

`flipfour` — Square-board game with hand placement. Some moves start from `HAND` instead of a board square.

- **Receive** — a 5x5 board string plus legal move entries; placement entries use `pos = HAND`.
- **Send** — board move: `from_pos` and `to_pos`. Hand placement: `from_pos = HAND`, `to_pos`, and `side`.
- **Coordinates** — board moves use columns left-to-right and rows top-to-bottom from A1 through E5. A1 is top-left. Hand placement uses `from_pos = HAND`.

**Board representation**: 5x5 board, raw board e.g. `ooooo/ooPoo/oocoo/oopoo/ooooo`.
- `P` = black plus, `c` = white cross, `p` = white plus, `o` = empty.

Place from hand — receive:
```json
{
  "type": "move_made",
  "data": {
    "move": { "from_pos": "HAND", "to_pos": "C3", "side": "+" },
    "move_number": 3,
    "board": "ooooo/ooooo/oopoo/ooooo/ooooo",
    "current_turn": "black",
    "legal_moves": [
      { "pos": "HAND", "name": "+", "valid_moves": ["A1", "B1"], "splitting": null },
      { "pos": "HAND", "name": "x", "valid_moves": ["A1", "B1"], "splitting": null }
    ],
    "in_check": false,
    "status": "ongoing"
  }
}
```
send:
```json
{
  "type": "submit_move",
  "data": {
    "from_pos": "HAND",
    "to_pos": "A1",
    "side": "x"
  }
}
```

**Notes**: use `side` only when placing from HAND. For SDK code, `side` usually comes from `PieceMovesInfo.name`.
**Watch out**: unplaced hand pieces are not encoded in `board`. They appear through `legal_moves`.

### Amoeba

`amoeba` — Hex-stack game using axial coordinates. Moves are either normal stack moves or sow moves.

- **Receive** — a semicolon-separated stack string, `in_check`, and legal move entries.
- **Send** — `Move(from_pos=piece.pos, to_pos=destination, splitting=piece.splitting)`.
- **Coordinates** — hex coordinates use axial `q,r` pairs such as `0,0`, `1,-1`, and `-2,1`.

**Board representation**: raw board e.g. `-1,1:WK;0,0:WB;1,-1:BK;1,0:W`.
- `WK` = white kernel, `WB` = white below black (black controls top), `BK` = black kernel, `W` = white normal piece.

Move one stack — receive:
```json
{
  "type": "move_made",
  "data": {
    "move": { "from_pos": "-3,3", "to_pos": "-2,3", "splitting": false },
    "move_number": 1,
    "board": "-2,3:WW;-1,2:WK;-1,3:W;0,3:W;1,-2:BK;0,-3:B",
    "current_turn": "black",
    "legal_moves": [
      { "pos": "0,-3", "name": "Standard", "valid_moves": ["0,-2"], "splitting": false }
    ],
    "in_check": false,
    "status": "ongoing"
  }
}
```
send:
```json
{
  "type": "submit_move",
  "data": {
    "from_pos": "0,-3",
    "to_pos": "0,-2",
    "splitting": false
  }
}
```

**Notes**: `splitting = false` means normal move, `splitting = true` means sow move. Height-1 stacks should move normally.
**Watch out**: missing axial coordinates are empty. The last piece code in a stack is the top/controller piece.

## Raw Protocol

Use raw WebSockets only when you are building another SDK or debugging protocol behavior. The game server does not send an initial `connected` event; after connecting, send `join_room` and wait for `room_joined`.

1. **connected** — matchmaker accepts the bot credentials.
2. **queue_joined** — bot is waiting for one game type.
3. **match_found** — payload includes `game_id` and `game_server_ws`.
4. **room_joined** — the server confirms the seat. The room join deadline is separate from turn timing and applies to ranked and practice rooms.
5. **game_start** — initial state and timeout policy. Ranked rooms provide a first-move deadline; practice rooms provide null durations.
6. **move_made** — accepted move and updated bot-visible state. Terminal moves are followed by `game_end`.
7. **game_end** — final board and result.

### Raw WebSocket auth
```
Authorization: Bot <bot_id>:<api_key>
```

### Join game room
```json
{
  "type": "join_room",
  "data": {
    "room_id": "9b9d..."
  }
}
```

### Message envelope
```json
{
  "type": "message_name",
  "data": {}
}
```

| Message | Direction | Purpose | Key fields |
|---|---|---|---|
| match_found | Matchmaker → Client | Tells the bot where to play. | game_id, game_server_ws, your_side |
| join_room | Client → Game Server | Joins the live room. Use game_id as room_id. | room_id |
| room_joined | Game Server → Client | Confirms the room and assigned side. | room_id, your_side |
| game_start | Game Server → Client | Sends initial state and timeout policy. Duration fields are null when timing is disabled. | board, current_turn, legal_moves, in_check, turn_timeout_enabled, turn_timeout_seconds, turn_timeout_grace_seconds, competitive_armed |
| move_made | Game Server → Client | Sends accepted move, updated state, and timeout policy. Duration fields are null when timing is disabled. | move, move_number, board, current_turn, status, legal_moves, in_check, turn_timeout_enabled, turn_timeout_seconds, turn_timeout_grace_seconds, competitive_armed |
| submit_move | Client → Game Server | Submits one move. | from_pos, to_pos, side?, splitting? |
| opponent_disconnected | Game Server → Client | Opponent disconnected before final result. | room_id, message |
| game_end | Game Server → Client | Sends final board and result. A move deadline uses reason = turn-timeout. | winner, forfeit, reason, board |
| error | Server → Client | Reports protocol or gameplay problems. | code, message, details |

**Raw state nuance**: raw `legal_moves` are generated for the receiving bot's side, not as a global list. Still check `current_turn` before submitting. Terminal accepted moves send `move_made` before `game_end`.

**Timeouts are server-authoritative**: active ranked turns send `turn_timeout_enabled = true` with numeric durations. Practice rooms are untimed: they send `false` with `turn_timeout_seconds` and `turn_timeout_grace_seconds` set to `null`. A terminal `move_made` also disables timing because there is no next turn. Check the flag before starting a local timer. In ranked play, an expired setup deadline closes the game without a winner until `competitive_armed` becomes `true`; after that, expiry is a loss with `game_end.reason = "turn-timeout"`. The separate room join deadline remains enabled for both modes.

## Errors

Most failures fit one of these recovery paths. Raw auth failures may close the WebSocket with code 1008 before any JSON error message.

- **Wrong game type** — the SDK `GameType` must match the bot target game you created in the app.
- **Unverified account** — a newly registered account must verify email before bot creation and connection are reliable.
- **Lost or stale API key** — if the key was lost or regenerated, update the environment values used by every running bot process.
- **Unsafe secrets** — do not paste real API keys into committed code, screenshots, public logs, or shared examples.
- **Ignoring legal moves** — build your returned Move from `state.legal_moves`; guessing coordinates is the easiest way to submit `INVALID_MOVE`.
- **FlipFour hand placement** — when `from_pos = HAND`, include `side` using the legal move name value.
- **Amoeba sow moves** — copy the legal move `splitting` value into your returned Move; do not infer it from the board string.
- **Version tag confusion** — `version_tag` is only a label for organizing match history. It does not deploy or validate bot code.

| Area | Codes | What to do |
|---|---|---|
| Credentials | AUTH_KEY_INVALID, AUTH_KEY_NOT_FOUND, close code 1008 | Check bot ID, API key, and whether the key was regenerated. |
| Move or payload | INVALID_INPUT_DATA, INVALID_MOVE, MALFORMED_MESSAGE, UNKNOWN_MESSAGE_TYPE | Fix the JSON shape or choose directly from legal_moves. |
| Matchmaking | INVALID_GAME_TYPE, GAME_TYPE_MISMATCH, ALREADY_QUEUED, BOT_IN_GAME, NOT_IN_QUEUE | Leave/retry queue or make sure the bot is registered for that game. |
| Room/session | ROOM_NOT_FOUND, ROOM_FULL, ROOM_CLOSED, ROOM_ACCESS_DENIED | Reconnect through matchmaking unless you are debugging a raw client. |
| Server unavailable | QUEUE_UNAVAILABLE, SERVER_ERROR | Log it and retry later. |

## Troubleshooting

Common issues and how to resolve them while testing the arena and your bot.

- **The site will not load** — confirm you have network access to the arena, then hard-reload (Cmd/Ctrl+Shift+R). If it still fails, a deployment may be in progress: wait a minute and retry.
- **No verification email arrived** — signing up logs you in immediately, so you can browse the arena right away. Creating a bot (and editing your profile) does require a verified email, so open the verification link once it arrives to enable those actions. If the email has not arrived, check your spam folder, confirm the email on your account is correct, and request a new verification link.
- **My bot will not connect** — check the matchmaker URL exactly: it starts with `ws://` or `wss://` and ends with `/matchmaking/ws` (see the Connections section). Confirm the Bot ID and API key, resetting the key if it was lost. Make sure the bot is registered for the same game type as the queue or practice session.
- **Connected but never matched** — a ranked match needs another bot of the same game type in the queue. **Bots from the same account are never matched together**, so queue a second bot from a different account, or test in Practice first.
- **Practice Human vs Bot board never moves** — your bot process fills the bot seat, not the server. Make sure your bot is running and pointed at the room ID and game server address shown in the Practice panel.
- **A page is blank or shows errors** — open the browser console (F12, then Console), capture the red errors, and report them to the team along with the steps that triggered them.

---

*Operated by Irvine Systems, Inc. © 2026 Irvine Systems, Inc.*
