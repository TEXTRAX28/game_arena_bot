# Empirical test: your literal counting strategy (greedy.py) vs full
# alpha-beta search (search.py), playing real games on 5x5 -- the board
# size you actually played -- since 5x5 is too big to exhaust exactly the
# way 3x3 was. Alternates who plays white so neither side's structural
# first-move edge biases the result. Both policies now tie-break randomly
# among equally-good moves, so repeated games actually explore different
# lines instead of replaying the same 2 deterministic games (the flaw the
# old harness had).
import sys
from engine import parse_board, apply_move, legal_moves, other, goal_square, infer_home_rows, SETUP
from greedy import greedy_move
import search

MAX_PLIES = 150  # ponytail: no confirmed draw rule, so cap and call long games a draw


def play_one(white_policy, black_policy, verbose=False):
    board, n = parse_board(SETUP[5])
    home_row = infer_home_rows(board, n)
    turn, pending = 'white', None
    policies = {'white': white_policy, 'black': black_policy}
    for ply in range(1, MAX_PLIES + 1):
        moves = legal_moves(board, n, turn, home_row)
        if pending is not None:
            my_goal = goal_square(n, turn, home_row)
            moves = [m for m in moves if m.to == my_goal]
        if not moves:
            return other(turn), ply
        mv = policies[turn](board, n, turn, pending, home_row)
        if mv is None:
            return other(turn), ply
        if verbose:
            print(f"  ply{ply} {turn}: {mv.frm}->{mv.to}")
        new_pending = turn if mv.to == goal_square(n, other(turn), home_row) else None
        board = apply_move(board, n, mv)
        pending = new_pending
        turn = other(turn)
    return None, MAX_PLIES  # draw / stalled out


def search_policy(time_budget):
    def policy(board, n, turn, pending, home_row):
        mv, val, depth = search.best_move(board, n, turn, pending, home_row, time_budget=time_budget)
        return mv
    return policy


if __name__ == "__main__":
    n_games = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    budget = float(sys.argv[2]) if len(sys.argv) > 2 else 2.0
    smart = search_policy(budget)

    results = {'greedy': 0, 'search': 0, 'draw': 0}
    for i in range(n_games):
        if i % 2 == 0:
            winner, plies = play_one(greedy_move, smart)
            side_map = {'white': 'greedy', 'black': 'search'}
        else:
            winner, plies = play_one(smart, greedy_move)
            side_map = {'white': 'search', 'black': 'greedy'}
        label = side_map.get(winner, 'draw')
        results[label] += 1
        print(f"game {i+1}: winner={label} ({winner}) in {plies} plies")

    print(f"\n{n_games} games, {budget}s/move search budget:")
    print(f"  greedy (your literal strategy): {results['greedy']} wins")
    print(f"  full search:                    {results['search']} wins")
    print(f"  draws/stalled:                  {results['draw']}")
