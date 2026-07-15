//! Evaluation: an exact, blocker-ignoring "moves to goal" BFS distance (after
//! the opponent engine's approach, generalised to any board size and to our
//! dynamically-inferred home rows) combined with the local tactical features
//! from the Python reference engine (`bots/flipflop/search.py`).

use crate::board::{Board, Color};
use crate::rules::legal_moves;
use std::collections::VecDeque;

const UNREACHABLE: u8 = 99;
const PLUS_DIRS: [(i32, i32); 4] = [(1, 0), (-1, 0), (0, 1), (0, -1)];
const CROSS_DIRS: [(i32, i32); 4] = [(1, 1), (1, -1), (-1, 1), (-1, -1)];
const DESTINATIONS_PER_PIECE_CAP: u32 = 3;

#[inline]
fn si(side: usize, sq: usize, sq_count: usize) -> usize {
    side * sq_count + sq
}

fn ray_targets(n: u8, sq: usize, dirs: &[(i32, i32); 4], out: &mut Vec<usize>) {
    out.clear();
    let n_i = n as i32;
    let (r0, c0) = (sq as i32 / n_i, sq as i32 % n_i);
    for &(dc, dr) in dirs {
        let (mut c, mut r) = (c0 + dc, r0 + dr);
        while (0..n_i).contains(&c) && (0..n_i).contains(&r) {
            out.push((r * n_i + c) as usize);
            c += dc;
            r += dr;
        }
    }
}

/// BFS the fewest flip-alternating moves from every (mode, square) state to
/// `goal`, sliding on an empty board (ignores blockers -- an optimistic race
/// distance). Mode 0 is a plus mover, mode 1 is a cross mover; every move
/// flips the mover's mode. Cheap enough (at most 50 states on 5x5) to
/// recompute per call -- goal squares change at most twice per game.
pub fn goal_distance_table(n: u8, goal: u8) -> Vec<u8> {
    let sq_count = n as usize * n as usize;
    let mut forward: Vec<Vec<usize>> = vec![Vec::new(); 2 * sq_count];
    let mut buf = Vec::new();
    for side in 0..2 {
        let dirs = if side == 0 { &PLUS_DIRS } else { &CROSS_DIRS };
        for sq in 0..sq_count {
            ray_targets(n, sq, dirs, &mut buf);
            let flipped = 1 - side;
            for &sq2 in &buf {
                forward[si(side, sq, sq_count)].push(si(flipped, sq2, sq_count));
            }
        }
    }
    let mut reverse: Vec<Vec<usize>> = vec![Vec::new(); 2 * sq_count];
    for (state, targets) in forward.iter().enumerate() {
        for &t in targets {
            reverse[t].push(state);
        }
    }

    let mut dist = vec![UNREACHABLE; 2 * sq_count];
    let mut queue = VecDeque::new();
    for side in 0..2 {
        let s = si(side, goal as usize, sq_count);
        dist[s] = 0;
        queue.push_back(s);
    }
    while let Some(v) = queue.pop_front() {
        let d = dist[v];
        for &u in &reverse[v] {
            if dist[u] == UNREACHABLE {
                dist[u] = d + 1;
                queue.push_back(u);
            }
        }
    }
    dist
}

/// Fewest moves for any of `color`'s own pieces to reach `color`'s target
/// goal (the opponent's back-rank centre square), ignoring blockers.
pub fn min_goal_distance(b: &Board, color: Color, table: &[u8]) -> i32 {
    let sq_count = b.sq_count();
    let (plus, cross) = match color {
        Color::White => (b.wr, b.wb),
        Color::Black => (b.br, b.bb),
    };
    let mut best = UNREACHABLE;
    let mut bb = plus;
    while bb != 0 {
        let sq = bb.trailing_zeros() as usize;
        bb &= bb - 1;
        best = best.min(table[si(0, sq, sq_count)]);
    }
    let mut bb = cross;
    while bb != 0 {
        let sq = bb.trailing_zeros() as usize;
        bb &= bb - 1;
        best = best.min(table[si(1, sq, sq_count)]);
    }
    best as i32
}

/// A cached pair of distance tables, one per colour's target goal. Goal
/// squares are fixed for the whole game once home rows are known, so this is
/// built once per game and reused for every node in the search.
pub struct GoalDistances {
    pub white_target: Vec<u8>, // distance-to-white's-target (black's own goal square)
    pub black_target: Vec<u8>, // distance-to-black's-target (white's own goal square)
}

impl GoalDistances {
    pub fn new(b: &Board) -> GoalDistances {
        GoalDistances {
            white_target: goal_distance_table(b.n, b.own_goal(Color::Black)),
            black_target: goal_distance_table(b.n, b.own_goal(Color::White)),
        }
    }

    fn table_for(&self, color: Color) -> &[u8] {
        match color {
            Color::White => &self.white_target,
            Color::Black => &self.black_target,
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Debug, Default)]
pub struct EvalFeatures {
    pub goal_attacks: i32,
    pub goal_defenses: i32,
    pub movable_pieces: i32,
    pub capped_destinations: i32,
    pub post_flip_ready_pieces: i32,
    pub material: i32,
    pub goal_proximity: i32,
}

#[derive(Clone, Copy, Debug)]
pub struct EvalWeights {
    pub goal_attacks: i32,
    pub goal_defenses: i32,
    pub movable_pieces: i32,
    pub capped_destinations: i32,
    pub post_flip_ready_pieces: i32,
    pub material: i32,
    pub goal_proximity: i32,
}

impl Default for EvalWeights {
    fn default() -> EvalWeights {
        // Same starting hypotheses as bots/flipflop/search.py's EVAL_WEIGHTS.
        EvalWeights {
            goal_attacks: 1_200,
            goal_defenses: 400,
            movable_pieces: 140,
            capped_destinations: 35,
            post_flip_ready_pieces: 220,
            material: 50,
            goal_proximity: 300,
        }
    }
}

pub fn score_feature_difference(mine: &EvalFeatures, theirs: &EvalFeatures, w: &EvalWeights) -> i32 {
    w.goal_attacks * (mine.goal_attacks - theirs.goal_attacks)
        + w.goal_defenses * (mine.goal_defenses - theirs.goal_defenses)
        + w.movable_pieces * (mine.movable_pieces - theirs.movable_pieces)
        + w.capped_destinations * (mine.capped_destinations - theirs.capped_destinations)
        + w.post_flip_ready_pieces * (mine.post_flip_ready_pieces - theirs.post_flip_ready_pieces)
        + w.material * (mine.material - theirs.material)
        + w.goal_proximity * (mine.goal_proximity - theirs.goal_proximity)
}

/// Whether the moved piece's post-flip face has a clear, currently-open ray
/// to the opponent's goal -- a one-move-ahead readiness signal, distinct
/// from `goal_attacks` (immediate entry, counted separately).
fn is_useful_post_flip_ready(b: &Board, m: crate::board::Move, color: Color, dist: &GoalDistances) -> bool {
    let n = b.n as i32;
    let opponent_goal = b.own_goal(color.opponent());
    if m.to == opponent_goal {
        return false; // already counted as an immediate goal attack
    }
    let (color_piece_side, _) = b.piece_at(m.from).expect("post-flip check: no piece at from");
    let _ = color_piece_side;
    let (_, side) = b.piece_at(m.from).unwrap();

    let goal_piece = b.piece_at(opponent_goal);
    if opponent_goal != m.from {
        if let Some((goal_color, _)) = goal_piece {
            if goal_color == color {
                return false; // a different own piece already blocks the goal
            }
        }
    }

    let (from_col, from_row) = ((m.from % b.n) as i32, (m.from / b.n) as i32);
    let (to_col, to_row) = ((m.to % b.n) as i32, (m.to / b.n) as i32);
    let (goal_col, goal_row) = ((opponent_goal % b.n) as i32, (opponent_goal / b.n) as i32);

    let flipped = side.flipped();
    let delta_col = goal_col - to_col;
    let delta_row = goal_row - to_row;
    let aligned = match flipped {
        crate::board::Side::Plus => delta_col == 0 || delta_row == 0,
        crate::board::Side::Cross => delta_col.abs() == delta_row.abs(),
    };
    if !aligned {
        return false;
    }

    // Ray from `to` towards the goal must be clear, treating `from` as
    // vacated (the mover left it) even though the board hasn't been applied.
    let step_col = if delta_col == 0 { 0 } else if delta_col > 0 { 1 } else { -1 };
    let step_row = if delta_row == 0 { 0 } else if delta_row > 0 { 1 } else { -1 };
    let (mut c, mut r) = (to_col + step_col, to_row + step_row);
    let occ = b.occupied();
    while (c, r) != (goal_col, goal_row) {
        let sq = (r * n + c) as u8;
        if (c, r) != (from_col, from_row) && occ & (1u32 << sq) != 0 {
            return false;
        }
        c += step_col;
        r += step_row;
    }
    let _ = dist; // reserved: distance table not needed for this local check
    true
}

/// Extract non-terminal features for `color`, reusing a generated move list
/// when the caller already has one (the search always does, at the root and
/// via move generation one ply up).
pub fn evaluate_features(
    b: &Board,
    color: Color,
    dist: &GoalDistances,
    moves: &[crate::board::Move],
) -> EvalFeatures {
    let own_goal = b.own_goal(color);
    let opponent_goal = b.own_goal(color.opponent());

    // At most 25 squares (5x5) and 5 pieces per side -- a HashMap/HashSet
    // here would be pure overhead. A per-square count array and a bitmask
    // (one bit per square) cover the same bounded domain with zero
    // allocation and no hashing, on a path called at every leaf node.
    const MAX_SQUARES: usize = 25;
    let mut per_square_counts = [0u32; MAX_SQUARES];
    let mut goal_attacks = 0;
    let mut goal_defenses = 0;
    let mut movable_mask: u32 = 0;
    let mut post_flip_ready_mask: u32 = 0;

    for &m in moves {
        per_square_counts[m.from as usize] += 1;
        movable_mask |= 1 << m.from;
        if m.to == opponent_goal {
            goal_attacks += 1;
        }
        if m.to == own_goal {
            goal_defenses += 1;
        }
        if is_useful_post_flip_ready(b, m, color, dist) {
            post_flip_ready_mask |= 1 << m.from;
        }
    }

    let capped_destinations: u32 = per_square_counts
        .iter()
        .map(|&count| count.min(DESTINATIONS_PER_PIECE_CAP))
        .sum();

    let material = match color {
        Color::White => b.white().count_ones(),
        Color::Black => b.black().count_ones(),
    };

    EvalFeatures {
        goal_attacks,
        goal_defenses,
        movable_pieces: movable_mask.count_ones() as i32,
        capped_destinations: capped_destinations as i32,
        post_flip_ready_pieces: post_flip_ready_mask.count_ones() as i32,
        material: material as i32,
        goal_proximity: -min_goal_distance(b, color, dist.table_for(color)),
    }
}

/// Evaluate from the perspective of `turn` (positive = good for `turn`).
/// `my_moves`, when given, must be `turn`'s own legal moves (the search
/// already generated them); the opponent's hypothetical moves are always
/// generated fresh since no caller has them yet at this point.
pub fn heuristic(
    b: &Board,
    turn: Color,
    dist: &GoalDistances,
    weights: &EvalWeights,
    my_moves: Option<&[crate::board::Move]>,
) -> i32 {
    let opponent = turn.opponent();
    // `legal_moves` generates for whichever colour `board.turn` names, so a
    // board whose own turn differs from the requested `turn` (evaluating a
    // position from the non-mover's perspective, as tests and any future
    // analysis tooling may do) needs a turn-forced copy, not `b` directly.
    let owned;
    let my_moves_ref: &[crate::board::Move] = match my_moves {
        Some(m) => m,
        None => {
            let mut mine_board = *b;
            mine_board.turn = turn;
            owned = legal_moves(&mine_board);
            &owned
        }
    };
    let mut flipped = *b;
    flipped.turn = opponent;
    let opponent_moves = legal_moves(&flipped);

    let mine = evaluate_features(b, turn, dist, my_moves_ref);
    let theirs = evaluate_features(b, opponent, dist, &opponent_moves);
    score_feature_difference(&mine, &theirs, weights)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::board::{Board, Color};

    #[test]
    fn goal_state_has_zero_distance_in_either_mode() {
        let b = Board::initial(5);
        let goal = b.own_goal(Color::Black); // C5
        let table = goal_distance_table(5, goal);
        let sq_count = 25;
        assert_eq!(table[si(0, goal as usize, sq_count)], 0);
        assert_eq!(table[si(1, goal as usize, sq_count)], 0);
    }

    #[test]
    fn plus_mover_on_goal_column_reaches_in_one() {
        let b = Board::initial(5);
        let goal = b.own_goal(Color::Black); // C5, top row centre
        let table = goal_distance_table(5, goal);
        let sq_count = 25;
        let c1 = b.own_goal(Color::White); // C1, same column, bottom row
        assert_eq!(table[si(0, c1 as usize, sq_count)], 1);
    }

    #[test]
    fn every_state_can_reach_each_goal_on_5x5() {
        let b = Board::initial(5);
        for goal in [b.own_goal(Color::Black), b.own_goal(Color::White)] {
            let table = goal_distance_table(5, goal);
            assert!(table.iter().all(|&d| d < UNREACHABLE));
        }
    }

    #[test]
    fn initial_position_goal_distance_is_symmetric() {
        let b = Board::initial(5);
        let dist = GoalDistances::new(&b);
        assert_eq!(
            min_goal_distance(&b, Color::White, &dist.white_target),
            min_goal_distance(&b, Color::Black, &dist.black_target),
        );
    }

    #[test]
    fn initial_position_heuristic_is_zero_by_symmetry() {
        let b = Board::initial(5);
        let dist = GoalDistances::new(&b);
        let weights = EvalWeights::default();
        assert_eq!(heuristic(&b, Color::White, &dist, &weights, None), 0);
    }

    #[test]
    fn colour_swap_is_antisymmetric() {
        let b = Board::try_parse("ooboo/oyoyo/ooooo/aoooo/xoooo", Color::White, 0, 4).unwrap();
        let dist = GoalDistances::new(&b);
        let weights = EvalWeights::default();
        let white_value = heuristic(&b, Color::White, &dist, &weights, None);
        let black_value = heuristic(&b, Color::Black, &dist, &weights, None);
        assert_eq!(white_value, -black_value);
    }
}
