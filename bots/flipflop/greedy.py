# A literal implementation of the user's original strategy, for empirical
# comparison against full search (see selfplay.py): count attackers on the
# opponent's goal for both sides; if yours is >= the opponent's and you have
# a move that lands on their goal, take it. Otherwise play whatever single
# move most increases your own attacker count next turn (a 1-ply greedy
# "build toward the goal" policy, ignoring the opponent's reply).
import random
from engine import apply_generated_move, goal_square, legal_moves, other, turn_moves


def count_attackers(board, n, color, home_row):
    opp_goal = goal_square(n, other(color), home_row)
    return sum(1 for m in legal_moves(board, n, color, home_row) if m.to == opp_goal)


def greedy_move(board, n, turn, pending, home_row, rng=None):
    rng = random if rng is None else rng
    moves = turn_moves(board, n, turn, pending, home_row)
    if not moves:
        return None

    my_attackers = count_attackers(board, n, turn, home_row)
    opp_attackers = count_attackers(board, n, other(turn), home_row)
    opp_goal = goal_square(n, other(turn), home_row)
    attack_moves = [m for m in moves if m.to == opp_goal]
    if attack_moves and my_attackers >= opp_attackers:
        return rng.choice(attack_moves)

    best_ms, best_score = [], -1
    for m in moves:
        after = apply_generated_move(board, n, m)
        score = count_attackers(after, n, turn, home_row)
        if score > best_score:
            best_ms, best_score = [m], score
        elif score == best_score:
            best_ms.append(m)
    return rng.choice(best_ms)
