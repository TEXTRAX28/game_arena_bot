//! Move generation, move application, and terminal detection for FlipFlop.
//!
//! Mirrors the validated Python reference engine (`bots/flipflop/engine.py`)
//! plus the forced-capture convention confirmed against the live server (see
//! `bots/flipflop/bot.py`'s rules-mismatch diagnostic): captures only happen
//! on goal squares, and if an enemy sits on your own goal, every other move
//! is suppressed -- you must try to remove it or you have no legal move at
//! all (which is exactly "no legal moves -> you lose", so no separate
//! "survived goal" terminal check is needed).

use crate::board::{Bitboard, Board, Color, Move, MoveList};

const PLUS_DIRS: [(i8, i8); 4] = [(1, 0), (-1, 0), (0, 1), (0, -1)];
const CROSS_DIRS: [(i8, i8); 4] = [(1, 1), (1, -1), (-1, 1), (-1, -1)];

#[derive(Clone, Copy)]
struct Ray {
    squares: [u8; 4],
    len: u8,
}

const EMPTY_RAY: Ray = Ray {
    squares: [0; 4],
    len: 0,
};

const fn build_rays(n: u8, dirs: [(i8, i8); 4]) -> [[Ray; 4]; 25] {
    let mut table = [[EMPTY_RAY; 4]; 25];
    let mut from = 0usize;
    while from < n as usize * n as usize {
        let row = (from as u8 / n) as i8;
        let col = (from as u8 % n) as i8;
        let mut direction = 0usize;
        while direction < 4 {
            let (dc, dr) = dirs[direction];
            let mut r = row + dr;
            let mut c = col + dc;
            let mut len = 0usize;
            while r >= 0 && r < n as i8 && c >= 0 && c < n as i8 {
                table[from][direction].squares[len] = r as u8 * n + c as u8;
                len += 1;
                r += dr;
                c += dc;
            }
            table[from][direction].len = len as u8;
            direction += 1;
        }
        from += 1;
    }
    table
}

const PLUS_RAYS_3: [[Ray; 4]; 25] = build_rays(3, PLUS_DIRS);
const CROSS_RAYS_3: [[Ray; 4]; 25] = build_rays(3, CROSS_DIRS);
const PLUS_RAYS_5: [[Ray; 4]; 25] = build_rays(5, PLUS_DIRS);
const CROSS_RAYS_5: [[Ray; 4]; 25] = build_rays(5, CROSS_DIRS);

#[inline]
fn rays(n: u8, plus: bool) -> &'static [[Ray; 4]; 25] {
    match (n, plus) {
        (3, true) => &PLUS_RAYS_3,
        (3, false) => &CROSS_RAYS_3,
        (5, true) => &PLUS_RAYS_5,
        (5, false) => &CROSS_RAYS_5,
        _ => unreachable!("FlipFlop only supports 3x3 and 5x5"),
    }
}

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

/// Draw rules that do not require move generation.
#[inline]
pub fn draw_status(b: &Board, threefold: bool) -> Option<Status> {
    if threefold || b.since_capture >= STALENESS_DRAW {
        Some(Status::Draw)
    } else {
        None
    }
}

fn gen_slides(
    mut pieces: Bitboard,
    ray_table: &[[Ray; 4]; 25],
    occ: Bitboard,
    enemy: Bitboard,
    goal_mask: Bitboard,
    out: &mut MoveList,
) {
    while pieces != 0 {
        let from = pieces.trailing_zeros() as u8;
        pieces &= pieces - 1;
        for ray in &ray_table[from as usize] {
            for &to in &ray.squares[..ray.len as usize] {
                let bit = 1u32 << to;
                if occ & bit != 0 {
                    // A piece blocks the ray. It can only be taken if it is
                    // an enemy standing on a goal square -- the sole capture
                    // rule in this game.
                    if enemy & bit != 0 && goal_mask & bit != 0 {
                        out.push(Move::new(from, to));
                    }
                    break;
                }
                out.push(Move::new(from, to));
            }
        }
    }
}

/// Generate only captures of an enemy occupying `target`. This is the entire
/// legal move set while our own goal is occupied, so avoid generating and
/// subsequently discarding every quiet move on the board.
fn gen_recaptures_to(
    mut pieces: Bitboard,
    ray_table: &[[Ray; 4]; 25],
    occ: Bitboard,
    target: u8,
    out: &mut MoveList,
) {
    while pieces != 0 {
        let from = pieces.trailing_zeros() as u8;
        pieces &= pieces - 1;
        for ray in &ray_table[from as usize] {
            for &to in &ray.squares[..ray.len as usize] {
                if to == target {
                    out.push(Move::new(from, target));
                    break;
                }
                if occ & (1u32 << to) != 0 {
                    break;
                }
            }
        }
    }
}

/// All legal moves for the side to move.
pub fn legal_moves(b: &Board) -> MoveList {
    let us = b.turn;
    let occ = b.occupied();
    let enemy = b.color_bb(us.opponent());
    let mut moves = MoveList::new();

    let (plus, cross) = match us {
        Color::White => (b.wr, b.wb),
        Color::Black => (b.br, b.bb),
    };

    // Forced capture: if an enemy sits on our own goal, no quiet move is
    // legal. Generate only pieces with an unobstructed ray to that square.
    let own_goal = b.own_goal(us);
    if enemy & (1u32 << own_goal) != 0 {
        gen_recaptures_to(plus, rays(b.n, true), occ, own_goal, &mut moves);
        gen_recaptures_to(cross, rays(b.n, false), occ, own_goal, &mut moves);
        return moves;
    }

    let goal_mask = (1u32 << b.own_goal(Color::White)) | (1u32 << b.own_goal(Color::Black));
    gen_slides(plus, rays(b.n, true), occ, enemy, goal_mask, &mut moves);
    gen_slides(cross, rays(b.n, false), occ, enemy, goal_mask, &mut moves);
    moves
}

/// Terminal status using a move list the caller has already generated.
/// Search uses this to generate the current side's list at most once per
/// visited node. Static evaluation separately generates an opponent list.
pub fn terminal_with_moves(b: &Board, threefold: bool, moves: &[Move]) -> Status {
    if let Some(status) = draw_status(b, threefold) {
        return status;
    }
    if moves.is_empty() {
        return Status::Win(b.turn.opponent());
    }
    Status::Ongoing
}

/// Terminal status of `b`. `threefold` is supplied by the caller, which
/// tracks board-key repetition out of band (the wire carries no history).
pub fn terminal(b: &Board, threefold: bool) -> Status {
    if let Some(status) = draw_status(b, threefold) {
        return status;
    }
    let moves = legal_moves(b);
    terminal_with_moves(b, false, &moves)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::board::{str_to_pos, Side, MAX_LEGAL_MOVES};

    fn mv(from: &str, to: &str, n: u8) -> Move {
        Move::new(str_to_pos(from, n).unwrap(), str_to_pos(to, n).unwrap())
    }

    fn ray_labels(table: &[[Ray; 4]; 25], source: &str, n: u8) -> Vec<Vec<String>> {
        table[str_to_pos(source, n).unwrap() as usize]
            .iter()
            .map(|ray| {
                ray.squares[..ray.len as usize]
                    .iter()
                    .map(|&sq| crate::board::pos_to_str(sq, n))
                    .collect()
            })
            .collect()
    }

    /// Coordinate-walking implementation retained only as a test oracle for
    /// the compile-time ray tables used by the production generator.
    fn legacy_moves(b: &Board) -> Vec<Move> {
        fn slides(
            b: &Board,
            mut pieces: Bitboard,
            dirs: &[(i8, i8); 4],
            occ: Bitboard,
            enemy: Bitboard,
            out: &mut Vec<Move>,
        ) {
            while pieces != 0 {
                let from = pieces.trailing_zeros() as u8;
                pieces &= pieces - 1;
                let row = (from / b.n) as i8;
                let col = (from % b.n) as i8;
                for &(dc, dr) in dirs {
                    let mut r = row + dr;
                    let mut c = col + dc;
                    while r >= 0 && r < b.n as i8 && c >= 0 && c < b.n as i8 {
                        let to = r as u8 * b.n + c as u8;
                        let bit = 1u32 << to;
                        if occ & bit != 0 {
                            if enemy & bit != 0 && b.is_goal(to) {
                                out.push(Move::new(from, to));
                            }
                            break;
                        }
                        out.push(Move::new(from, to));
                        r += dr;
                        c += dc;
                    }
                }
            }
        }

        let enemy = b.color_bb(b.turn.opponent());
        let (plus, cross) = match b.turn {
            Color::White => (b.wr, b.wb),
            Color::Black => (b.br, b.bb),
        };
        let occ = b.occupied();
        let mut result = Vec::new();
        slides(b, plus, &PLUS_DIRS, occ, enemy, &mut result);
        slides(b, cross, &CROSS_DIRS, occ, enemy, &mut result);

        let own_goal = b.own_goal(b.turn);
        if enemy & (1u32 << own_goal) != 0 {
            result.retain(|m| m.to == own_goal);
        }
        result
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
    fn stack_capacity_covers_every_valid_position() {
        // Captures only remove pieces, so a player can never exceed the five
        // pieces in its 5x5 initial position. A rook/cross mover has four
        // rays of length at most four, whose total is at most eight from any
        // one square. Therefore 5 * 8 is a conservative absolute bound.
        assert_eq!(MAX_LEGAL_MOVES, 5 * 8);
        for n in [3, 5] {
            let b = Board::initial(n);
            assert!(b.white().count_ones() <= 5);
            assert!(b.black().count_ones() <= 5);
            assert!(legal_moves(&b).len() <= MAX_LEGAL_MOVES);
        }
    }

    #[test]
    fn ray_tables_have_explicit_plus_and_cross_fixtures() {
        assert_eq!(
            ray_labels(&PLUS_RAYS_5, "C3", 5),
            vec![
                vec!["D3", "E3"],
                vec!["B3", "A3"],
                vec!["C2", "C1"],
                vec!["C4", "C5"],
            ]
        );
        assert_eq!(
            ray_labels(&CROSS_RAYS_5, "C3", 5),
            vec![
                vec!["D2", "E1"],
                vec!["D4", "E5"],
                vec!["B2", "A1"],
                vec!["B4", "A5"],
            ]
        );
        assert_eq!(
            ray_labels(&PLUS_RAYS_3, "B2", 3),
            vec![vec!["C2"], vec!["A2"], vec!["B1"], vec!["B3"]]
        );
        assert_eq!(
            ray_labels(&CROSS_RAYS_3, "B2", 3),
            vec![vec!["C1"], vec!["C3"], vec!["A1"], vec!["A3"]]
        );
    }

    #[test]
    fn every_ray_source_face_and_board_size_has_exact_geometric_coverage() {
        for n in [3u8, 5u8] {
            for (plus, table) in [(true, rays(n, true)), (false, rays(n, false))] {
                for from in 0..n * n {
                    let mut covered = 0u32;
                    for ray in &table[from as usize] {
                        for &to in &ray.squares[..ray.len as usize] {
                            let bit = 1u32 << to;
                            assert_eq!(covered & bit, 0, "duplicate n={n} plus={plus} from={from}");
                            covered |= bit;
                        }
                    }
                    for to in 0..n * n {
                        let row_delta = (to / n) as i8 - (from / n) as i8;
                        let col_delta = (to % n) as i8 - (from % n) as i8;
                        let expected = to != from
                            && if plus {
                                row_delta == 0 || col_delta == 0
                            } else {
                                row_delta.abs() == col_delta.abs()
                            };
                        assert_eq!(
                            covered & (1u32 << to) != 0,
                            expected,
                            "coverage n={n} plus={plus} from={from} to={to}"
                        );
                    }
                }
            }
        }
    }

    #[test]
    fn precomputed_rays_and_fast_make_match_legacy_on_reachable_positions() {
        // A deterministic long playout fuzz crosses quiet moves, blockers,
        // captures, both piece modes, forced recaptures, and both board sizes.
        let mut seed = 0x9e37_79b9_7f4a_7c15u64;
        for n in [3, 5] {
            let mut b = Board::initial(n);
            for _ in 0..20_000 {
                let actual = legal_moves(&b);
                let expected = legacy_moves(&b);
                assert_eq!(&*actual, expected.as_slice(), "board={}", b.to_wire());
                assert!(actual.len() <= MAX_LEGAL_MOVES);
                assert!(b.white().count_ones() <= n as u32);
                assert!(b.black().count_ones() <= n as u32);

                if actual.is_empty() {
                    b = Board::initial(n);
                    continue;
                }
                seed ^= seed << 13;
                seed ^= seed >> 7;
                seed ^= seed << 17;
                let m = actual[seed as usize % actual.len()];
                assert_eq!(b.make_generated(m), b.make(m));
                b = b.make_generated(m);
                if b.since_capture >= STALENESS_DRAW {
                    b = Board::initial(n);
                }
            }
        }
    }

    #[test]
    fn moving_flips_plus_to_cross() {
        let b = Board::initial(5);
        let m = mv("A1", "A2", 5);
        let nb = b.make(m);
        assert_eq!(
            nb.piece_at(str_to_pos("A2", 5).unwrap()),
            Some((Color::White, Side::Cross))
        );
        assert_eq!(nb.piece_at(str_to_pos("A1", 5).unwrap()), None);
        assert_eq!(nb.turn, Color::Black);
    }

    #[test]
    fn capture_only_happens_on_goal_square() {
        let b = Board::try_parse("ooaoo/ooxoo/ooooo/ooooo/ooooo", Color::White, 0, 4).unwrap();
        let cap = mv("C4", "C5", 5);
        assert!(legal_moves(&b).contains(&cap), "goal capture must be legal");
        let nb = b.make(cap);
        assert_eq!(
            nb.piece_at(str_to_pos("C5", 5).unwrap()),
            Some((Color::White, Side::Cross))
        );
        // Black has no pieces left -> black (to move) has no moves -> white wins.
        assert_eq!(terminal(&nb, false), Status::Win(Color::White));
    }

    #[test]
    fn enemy_on_own_goal_forces_the_capture() {
        let b = Board::try_parse("ooooo/ooooo/ooooo/ooooo/xoaoo", Color::White, 0, 4).unwrap();
        let moves = legal_moves(&b);
        assert_eq!(&*moves, &[mv("A1", "C1", 5)]);
    }

    #[test]
    fn forced_recapture_generates_every_reaching_piece_and_nothing_else() {
        // White plus pieces on A1/E1 can both reach the enemy on C1. A white
        // cross on A2 also has ordinary moves, but none are legal while the
        // own goal is threatened.
        let b = Board::try_parse("ooooo/ooooo/ooooo/yoooo/xoaox", Color::White, 0, 4).unwrap();
        let mut moves = legal_moves(&b);
        moves.sort_by_key(|m| (m.from, m.to));
        let mut expected = vec![mv("A1", "C1", 5), mv("E1", "C1", 5)];
        expected.sort_by_key(|m| (m.from, m.to));
        assert_eq!(&*moves, expected.as_slice());
    }

    #[test]
    fn terminal_with_reused_moves_matches_public_terminal() {
        let ongoing = Board::initial(5);
        let ongoing_moves = legal_moves(&ongoing);
        assert_eq!(
            terminal_with_moves(&ongoing, false, &ongoing_moves),
            terminal(&ongoing, false)
        );

        let blocked =
            Board::try_parse("ooooo/ooooo/ooooo/ooooo/ooaoo", Color::White, 0, 4).unwrap();
        let blocked_moves = legal_moves(&blocked);
        assert_eq!(
            terminal_with_moves(&blocked, false, &blocked_moves),
            terminal(&blocked, false)
        );
        assert_eq!(
            terminal_with_moves(&ongoing, true, &ongoing_moves),
            terminal(&ongoing, true)
        );
    }

    #[test]
    fn no_capture_off_goal_square() {
        // White plus on A3 with a black plus directly above on A4 (neither a
        // goal square) -- no capture, ray simply blocked.
        let b = Board::try_parse("ooooo/xoooo/aoooo/ooooo/ooooo", Color::Black, 0, 4).unwrap();
        let moves = legal_moves(&b);
        assert!(!moves
            .iter()
            .any(|m| crate::board::pos_to_str(m.to, 5) == "A4"));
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
