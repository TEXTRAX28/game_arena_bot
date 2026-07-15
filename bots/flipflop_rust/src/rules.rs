//! Move generation, move application, and terminal detection for FlipFlop.
//!
//! Mirrors the validated Python reference engine (`bots/flipflop/engine.py`)
//! plus the forced-capture convention confirmed against the live server (see
//! `bots/flipflop/bot.py`'s rules-mismatch diagnostic): captures only happen
//! on goal squares, and if an enemy sits on your own goal, every other move
//! is suppressed -- you must try to remove it or you have no legal move at
//! all (which is exactly "no legal moves -> you lose", so no separate
//! "survived goal" terminal check is needed).

use crate::board::{Bitboard, Board, Color, Move};

const PLUS_DIRS: [(i32, i32); 4] = [(1, 0), (-1, 0), (0, 1), (0, -1)];
const CROSS_DIRS: [(i32, i32); 4] = [(1, 1), (1, -1), (-1, 1), (-1, -1)];

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Status {
    Ongoing,
    Win(Color),
    Draw,
}

/// Draw threshold: plies since the last capture (matches the server's
/// staleness rule, confirmed present in the opponent engine's differential
/// tests against the canonical server; not otherwise documented publicly).
pub const STALENESS_DRAW: u16 = 50;

fn gen_slides(
    n: u8,
    mut pieces: Bitboard,
    dirs: &[(i32, i32); 4],
    occ: Bitboard,
    enemy: Bitboard,
    is_goal: impl Fn(u8) -> bool,
    out: &mut Vec<Move>,
) {
    let n_i = n as i32;
    while pieces != 0 {
        let from = pieces.trailing_zeros() as u8;
        pieces &= pieces - 1;
        let (r0, c0) = ((from / n) as i32, (from % n) as i32);
        for &(dc, dr) in dirs {
            let (mut c, mut r) = (c0 + dc, r0 + dr);
            while (0..n_i).contains(&c) && (0..n_i).contains(&r) {
                let to = (r * n_i + c) as u8;
                let bit = 1u32 << to;
                if occ & bit != 0 {
                    // A piece blocks the ray. It can only be taken if it is
                    // an enemy standing on a goal square -- the sole capture
                    // rule in this game.
                    if enemy & bit != 0 && is_goal(to) {
                        out.push(Move::new(from, to));
                    }
                    break;
                }
                out.push(Move::new(from, to));
                c += dc;
                r += dr;
            }
        }
    }
}

/// All legal moves for the side to move.
pub fn legal_moves(b: &Board) -> Vec<Move> {
    let us = b.turn;
    let occ = b.occupied();
    let enemy = b.color_bb(us.opponent());
    let n = b.n;
    let mut moves = Vec::with_capacity(4 * n as usize * n as usize / 3 + 2);

    let (plus, cross) = match us {
        Color::White => (b.wr, b.wb),
        Color::Black => (b.br, b.bb),
    };
    let is_goal = |sq: u8| b.is_goal(sq);
    gen_slides(n, plus, &PLUS_DIRS, occ, enemy, is_goal, &mut moves);
    gen_slides(n, cross, &CROSS_DIRS, occ, enemy, is_goal, &mut moves);

    // Forced capture: if an enemy sits on our own goal we must remove it,
    // and every other move is suppressed. If nothing can reach it, we have
    // no legal moves at all.
    let own_goal = b.own_goal(us);
    if enemy & (1u32 << own_goal) != 0 {
        moves.retain(|m| m.to == own_goal);
    }
    moves
}

/// Terminal status of `b`. `threefold` is supplied by the caller, which
/// tracks board-key repetition out of band (the wire carries no history).
pub fn terminal(b: &Board, threefold: bool) -> Status {
    if threefold {
        return Status::Draw;
    }
    if b.since_capture >= STALENESS_DRAW {
        return Status::Draw;
    }
    if legal_moves(b).is_empty() {
        // Side to move cannot move (or was forced into an unreachable
        // recapture) -> they lose.
        return Status::Win(b.turn.opponent());
    }
    Status::Ongoing
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::board::{str_to_pos, Side};

    fn mv(from: &str, to: &str, n: u8) -> Move {
        Move::new(str_to_pos(from, n).unwrap(), str_to_pos(to, n).unwrap())
    }

    #[test]
    fn initial_position_has_sixteen_moves_on_5x5() {
        // Matches both the Python engine's self-check and Latch's own test:
        // each of five back-rank pieces slides up to 3 empty squares, and the
        // centre-column piece can additionally capture on the enemy goal.
        let b = Board::initial(5);
        assert_eq!(legal_moves(&b).len(), 16);
    }

    #[test]
    fn initial_position_has_expected_move_count_on_3x3() {
        // Each of three back-rank pieces slides 1 empty square up; the centre
        // piece can additionally capture on the enemy goal one square away.
        let b = Board::initial(3);
        assert_eq!(legal_moves(&b).len(), 4);
    }

    #[test]
    fn moving_flips_plus_to_cross() {
        let b = Board::initial(5);
        let m = mv("A1", "A2", 5);
        let nb = b.make(m);
        assert_eq!(nb.piece_at(str_to_pos("A2", 5).unwrap()), Some((Color::White, Side::Cross)));
        assert_eq!(nb.piece_at(str_to_pos("A1", 5).unwrap()), None);
        assert_eq!(nb.turn, Color::Black);
    }

    #[test]
    fn capture_only_happens_on_goal_square() {
        let b = Board::try_parse("ooaoo/ooxoo/ooooo/ooooo/ooooo", Color::White, 0, 4).unwrap();
        let cap = mv("C4", "C5", 5);
        assert!(legal_moves(&b).contains(&cap), "goal capture must be legal");
        let nb = b.make(cap);
        assert_eq!(nb.piece_at(str_to_pos("C5", 5).unwrap()), Some((Color::White, Side::Cross)));
        // Black has no pieces left -> black (to move) has no moves -> white wins.
        assert_eq!(terminal(&nb, false), Status::Win(Color::White));
    }

    #[test]
    fn enemy_on_own_goal_forces_the_capture() {
        let b = Board::try_parse("ooooo/ooooo/ooooo/ooooo/xoaoo", Color::White, 0, 4).unwrap();
        let moves = legal_moves(&b);
        assert_eq!(moves, vec![mv("A1", "C1", 5)]);
    }

    #[test]
    fn no_capture_off_goal_square() {
        // White plus on A3 with a black plus directly above on A4 (neither a
        // goal square) -- no capture, ray simply blocked.
        let b = Board::try_parse("ooooo/xoooo/aoooo/ooooo/ooooo", Color::Black, 0, 4).unwrap();
        let moves = legal_moves(&b);
        assert!(!moves.iter().any(|m| crate::board::pos_to_str(m.to, 5) == "A4"));
    }

    #[test]
    fn forced_capture_with_no_reachable_piece_yields_no_moves() {
        // Black sits on white's own goal (C1); white has no piece that can
        // reach it at all -> white has zero legal moves -> white loses.
        let b = Board::try_parse("ooooo/ooooo/ooooo/ooooo/ooaoo", Color::White, 0, 4).unwrap();
        assert!(legal_moves(&b).is_empty());
        assert_eq!(terminal(&b, false), Status::Win(Color::Black));
    }

    #[test]
    fn staleness_draw_at_threshold() {
        let mut b = Board::initial(5);
        b.since_capture = STALENESS_DRAW;
        assert_eq!(terminal(&b, false), Status::Draw);
    }

    #[test]
    fn threefold_flag_forces_a_draw_regardless_of_position() {
        let b = Board::initial(5);
        assert_eq!(terminal(&b, true), Status::Draw);
    }
}
