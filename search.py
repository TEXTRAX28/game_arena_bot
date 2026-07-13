# Negamax + alpha-beta, iterative deepening, transposition table, repetition
# guard. 3x3 is small enough to solve exactly. 5x5 uses a time budget; if it
# runs out mid-search we fall back to a static heuristic at the cutoff depth.
#
# Unlike the old (broken) version, forced tactical sequences -- a goal
# threat, the mandatory recapture, an unanswerable capture -- are resolved
# EXACTLY by the engine's own pending-move filtering and terminal detection,
# not smuggled into the heuristic as a linear weight. The heuristic below
# only has to be a reasonable static guess for quiet, non-forced positions;
# the strategy doc's Tier-S "goal threat status" is the search itself, for
# free, courtesy of the game's own forced-reply rule.
import random
import time
from engine import COLOR, legal_moves, apply_move, other, goal_square

WIN = 100_000


def heuristic(board, n, turn, home_row):
    my_goal = goal_square(n, turn, home_row)
    opp_goal = goal_square(n, other(turn), home_row)
    my_moves = legal_moves(board, n, turn, home_row)
    opp_moves = legal_moves(board, n, other(turn), home_row)

    my_attackers = sum(1 for m in my_moves if m.to == opp_goal)   # threats I can create right now
    opp_attackers = sum(1 for m in opp_moves if m.to == my_goal)  # threats opponent can create right now
    my_defenders = sum(1 for m in my_moves if m.to == my_goal)    # can I recapture my own goal if needed
    opp_defenders = sum(1 for m in opp_moves if m.to == opp_goal)
    material = (sum(1 for ch in board if COLOR.get(ch) == turn)
                - sum(1 for ch in board if COLOR.get(ch) == other(turn)))
    mobility = len(my_moves) - len(opp_moves)

    return (1200 * (my_attackers - opp_attackers)
            + 400 * (my_defenders - opp_defenders)
            + 150 * mobility
            + 100 * material)


def negamax(board, n, turn, pending, home_row, depth, alpha, beta, path, deadline, table):
    moves = legal_moves(board, n, turn, home_row)
    if pending is not None:
        # By construction, pending is only ever set when it's precisely the
        # defender's (=turn's) turn to answer -- the only legal replies are
        # ones that recapture on turn's own goal square.
        my_goal = goal_square(n, turn, home_row)
        moves = [m for m in moves if m.to == my_goal]
    if not moves:
        return -WIN, None

    key = (board, turn, pending)
    if key in path:
        return 0, None  # repetition -> draw
    if (deadline and time.monotonic() > deadline) or depth <= 0:
        return heuristic(board, n, turn, home_row), None

    cached = table.get(key)
    if cached is not None and cached[0] >= depth:
        return cached[1], cached[2]

    # Move ordering: TT best-move first (if known), otherwise moves landing
    # on either goal square first -- those either win, force a reply, or
    # answer a threat, so checking them early tightens alpha/beta sooner.
    if cached is not None and cached[2] in moves:
        moves = [cached[2]] + [m for m in moves if m != cached[2]]
    else:
        goals = (goal_square(n, 'black', home_row), goal_square(n, 'white', home_row))
        moves = sorted(moves, key=lambda m: m.to not in goals)

    path.add(key)
    best_val, best_move = -WIN - 1, moves[0]
    for m in moves:
        new_board = apply_move(board, n, m)
        new_pending = turn if m.to == goal_square(n, other(turn), home_row) else None
        val, _ = negamax(new_board, n, other(turn), new_pending, home_row, depth - 1,
                          -beta, -alpha, path, deadline, table)
        val = -val
        if val > best_val:
            best_val, best_move = val, m
        alpha = max(alpha, val)
        if alpha >= beta:
            break
    path.discard(key)
    table[key] = (depth, best_val, best_move)
    return best_val, best_move


def best_move(board, n, turn, pending, home_row, time_budget=5.0, max_depth=60):
    deadline = time.monotonic() + time_budget
    table = {}
    result_move, result_val = None, None
    depth = 1
    while depth <= max_depth:
        val, move = negamax(board, n, turn, pending, home_row, depth, -WIN - 1, WIN + 1, set(), deadline, table)
        if move is not None:
            result_move, result_val = move, val
        if time.monotonic() > deadline:
            break
        if abs(val) >= WIN - 1000:
            break  # forced win/loss found, deeper search won't change the decision
        depth += 1

    if result_move is not None:
        # Tie-break randomly among root moves that share the best score, so
        # repeated games/self-play aren't just 1 fixed line replayed. The
        # root's children were already fully searched (full alpha-beta
        # window at the root never triggers a cutoff there, so every child
        # got explored and cached) as part of the loop above -- read their
        # values back out of the table instead of re-searching them.
        moves = legal_moves(board, n, turn, home_row)
        if pending is not None:
            my_goal = goal_square(n, turn, home_row)
            moves = [m for m in moves if m.to == my_goal]
        tied = []
        for m in moves:
            nb = apply_move(board, n, m)
            np_ = turn if m.to == goal_square(n, other(turn), home_row) else None
            cached = table.get((nb, other(turn), np_))
            if cached is not None and -cached[1] == result_val:
                tied.append(m)
        if tied:
            result_move = random.choice(tied)

    return result_move, result_val, depth


if __name__ == "__main__":
    from engine import parse_board, SETUP, DEFAULT_HOME_ROW
    board, n = parse_board(SETUP[3])
    move, val, depth = best_move(board, n, 'white', None, DEFAULT_HOME_ROW, time_budget=5.0)
    assert move is not None
    print(f"3x3 start, white to move: best={move}, value={val}, searched depth={depth}")
    print("search.py self-check: got a move and a value, as expected")
