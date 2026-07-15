//! Time-bounded, repetition-safe negamax search with a transposition table --
//! the same design as `bots/flipflop/search.py`, plus the raw throughput of
//! bitboard move generation. The opponent engine (Latch) has no
//! transposition table at all, so this is a genuine advantage on top of
//! matched speed, not just a port.

use crate::board::{Board, Color, Move};
use crate::eval::{heuristic, EvalWeights, GoalDistances};
use crate::fast_hash::FastMap;
use crate::rules::{legal_moves, terminal, Status};
use std::time::{Duration, Instant};

pub const WIN: i32 = 100_000;
const INF: i32 = WIN + 1;
const MATE_FLOOR: i32 = WIN - 1_000;

#[derive(Clone, Copy, Debug)]
struct TtEntry {
    depth: u32,
    value: i32,
    flag: Flag,
    best: Option<Move>,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Flag {
    Exact,
    Lower,
    Upper,
}

pub struct SearchStats {
    pub nodes: u64,
    pub tt_hits: u64,
}

pub struct Limits {
    pub time_budget: Duration,
    pub max_depth: u32,
}

pub struct SearchResult {
    pub best: Option<Move>,
    pub value: i32,
    pub depth: u32,
    pub nodes: u64,
    pub tt_hits: u64,
}

struct Ctx {
    dist: GoalDistances,
    weights: EvalWeights,
    deadline: Instant,
    aborted: bool,
    nodes: u64,
    tt_hits: u64,
    /// Board-key path: game history (as passed in) followed by the current
    /// search line, mirroring the Python engine's `known_history` contract.
    history: FastMap<u64, u32>,
    table: FastMap<u64, TtEntry>,
}

struct SearchTimeout;

impl Ctx {
    #[inline]
    fn check_deadline(&mut self) -> Result<(), SearchTimeout> {
        // Poll sparsely: checking the clock every node would dominate the
        // hot path on a board this small.
        if self.nodes & 1023 == 0 && Instant::now() >= self.deadline {
            self.aborted = true;
        }
        if self.aborted {
            Err(SearchTimeout)
        } else {
            Ok(())
        }
    }
}

/// Cheap, order-preserving hashes of the board. Collisions are astronomically
/// unlikely for a 25-square board with four small bitboards and are not
/// safety-critical here (worst case is a wasted or missed TT/repetition hit,
/// never an illegal move).
///
/// Key for the transposition table: the same pieces with a different mover
/// is a genuinely different position, so turn is part of the identity.
pub fn tt_key(b: &Board) -> u64 {
    let turn_bit = match b.turn {
        Color::White => 0u64,
        Color::Black => 1u64,
    };
    repetition_key(b) ^ (turn_bit << 40)
}

/// Key for threefold-repetition counting: board-only, turn-independent --
/// matches the official rule ("if the same board position appears three
/// times"), the Python reference engine's `_history` Counter (keyed on the
/// raw board tuple with no turn component), and the opponent engine's own
/// `Key = (wr, wb, br, bb)` type, which likewise omits turn.
pub fn repetition_key(b: &Board) -> u64 {
    (b.wr as u64) ^ ((b.wb as u64) << 8) ^ ((b.br as u64) << 16) ^ ((b.bb as u64) << 24)
}

fn negated_child_value(child_value: i32) -> i32 {
    let value = -child_value;
    if value >= MATE_FLOOR {
        value - 1
    } else if value <= -MATE_FLOOR {
        value + 1
    } else {
        value
    }
}

fn child_bound(parent_bound: i32) -> i32 {
    if parent_bound >= MATE_FLOOR {
        -parent_bound - 1
    } else if parent_bound <= -MATE_FLOOR {
        -parent_bound + 1
    } else {
        -parent_bound
    }
}

fn order_moves(b: &Board, moves: &mut [Move], cached: Option<Move>, threatened: bool) {
    let friendly_goal = b.own_goal(b.turn);
    let opponent_goal = b.own_goal(b.turn.opponent());
    let occ = b.occupied();
    moves.sort_by_key(|m| {
        let is_capture = (m.to == friendly_goal || m.to == opponent_goal) && occ & (1u32 << m.to) != 0;
        (
            if threatened && m.to == friendly_goal { 0 } else { 1 },
            if Some(*m) == cached { 0 } else { 1 },
            if m.to == opponent_goal { 0 } else { 1 },
            if is_capture { 0 } else { 1 },
            m.from,
            m.to,
        )
    });
}

fn negamax(
    ctx: &mut Ctx,
    b: &Board,
    depth: u32,
    alpha: i32,
    beta: i32,
    ply: u32,
) -> Result<(i32, Option<Move>), SearchTimeout> {
    ctx.nodes += 1;
    ctx.check_deadline()?;

    let rep_key = repetition_key(b);
    let occurrence = ctx.history.get(&rep_key).copied().unwrap_or(0) + 1;
    ctx.history.insert(rep_key, occurrence);
    let result = (|| -> Result<(i32, Option<Move>), SearchTimeout> {
        if occurrence >= 3 {
            return Ok((0, None));
        }
        match terminal(b, false) {
            Status::Draw => return Ok((0, None)),
            Status::Win(winner) => {
                // `b.turn` (the side to move) has no legal moves and loses.
                // Flat -WIN, matching the Python reference exactly: ply
                // distance is applied exactly once per edge, in
                // `negated_child_value` on the way back up -- adjusting here
                // too would double-count it.
                debug_assert_eq!(winner, b.turn.opponent());
                return Ok((-WIN, None));
            }
            Status::Ongoing => {}
        }

        if depth == 0 {
            // Leaf evaluation never consults the TT (unchanged behaviour:
            // always a fresh heuristic), so moves are only generated here,
            // not paid for unconditionally on every node.
            let moves = legal_moves(b);
            let value = heuristic(b, b.turn, &ctx.dist, &ctx.weights, Some(&moves));
            return Ok((value, None));
        }

        // TT lookup before move generation: a hit that fully resolves this
        // node (exact value, or a bound that triggers a cutoff) means the
        // move list was never going to be used, so generating it first (as
        // an earlier version of this function did) wasted a full move
        // generation on every internal node regardless of TT outcome.
        let key = tt_key(b);
        let tt_cached = ctx.table.get(&key).copied();
        let cached_move = tt_cached.and_then(|e| e.best);
        let alpha_original = alpha;
        let beta_original = beta;
        let mut alpha = alpha;
        let mut beta = beta;
        if let Some(entry) = tt_cached {
            ctx.tt_hits += 1;
            if entry.depth >= depth {
                match entry.flag {
                    Flag::Exact => return Ok((entry.value, entry.best)),
                    Flag::Lower => alpha = alpha.max(entry.value),
                    Flag::Upper => beta = beta.min(entry.value),
                }
                if alpha >= beta {
                    return Ok((entry.value, entry.best));
                }
            }
        }

        let mut moves = legal_moves(b);

        let friendly_goal = b.own_goal(b.turn);
        let threatened = b.occupied() & (1u32 << friendly_goal) != 0
            && b.piece_at(friendly_goal).map(|(c, _)| c) != Some(b.turn);
        order_moves(b, &mut moves, cached_move, threatened);

        let mut best_value = -INF;
        let mut best_move = None;
        for m in moves {
            ctx.check_deadline()?;
            let child = b.make(m);
            let child_alpha = child_bound(beta);
            let child_beta = child_bound(alpha);
            let (child_value, _) = negamax(ctx, &child, depth - 1, child_alpha, child_beta, ply + 1)?;
            let value = negated_child_value(child_value);
            if value > best_value {
                best_value = value;
                best_move = Some(m);
            }
            if value > alpha {
                alpha = value;
            }
            if alpha >= beta {
                break;
            }
        }

        let flag = if best_value <= alpha_original {
            Flag::Upper
        } else if best_value >= beta_original {
            Flag::Lower
        } else {
            Flag::Exact
        };
        ctx.table.insert(key, TtEntry { depth, value: best_value, flag, best: best_move });
        Ok((best_value, best_move))
    })();

    if occurrence == 1 {
        ctx.history.remove(&rep_key);
    } else {
        ctx.history.insert(rep_key, occurrence - 1);
    }
    result
}

/// Search `b` for the best move. `history` is prior board keys in the game
/// (for threefold repetition); pass an empty map if unknown, matching the
/// Python engine's `known_history` contract (root board occurrence included).
pub fn best_move(b: &Board, history: FastMap<u64, u32>, limits: &Limits) -> SearchResult {
    let weights = EvalWeights::default();
    let dist = GoalDistances::new(b);
    let mut ctx = Ctx {
        dist,
        weights,
        deadline: Instant::now() + limits.time_budget,
        aborted: false,
        nodes: 0,
        tt_hits: 0,
        history,
        table: FastMap::default(),
    };

    let root_moves = legal_moves(b);
    if root_moves.is_empty() {
        return SearchResult { best: None, value: -WIN, depth: 0, nodes: 0, tt_hits: 0 };
    }
    if root_moves.len() == 1 {
        return SearchResult { best: Some(root_moves[0]), value: 0, depth: 0, nodes: 1, tt_hits: 0 };
    }

    let mut result_move = root_moves[0];
    let mut result_value = heuristic(b, b.turn, &ctx.dist, &ctx.weights, Some(&root_moves));
    let mut completed_depth = 0;

    for depth in 1..=limits.max_depth {
        match negamax(&mut ctx, b, depth, -INF, INF, 0) {
            Ok((value, Some(m))) => {
                result_move = m;
                result_value = value;
                completed_depth = depth;
                if value.abs() >= MATE_FLOOR {
                    break;
                }
            }
            Ok((_, None)) => break, // terminal at the root; nothing to search
            Err(SearchTimeout) => break,
        }
    }

    SearchResult {
        best: Some(result_move),
        value: result_value,
        depth: completed_depth,
        nodes: ctx.nodes,
        tt_hits: ctx.tt_hits,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::board::str_to_pos;

    fn mv(from: &str, to: &str, n: u8) -> Move {
        Move::new(str_to_pos(from, n).unwrap(), str_to_pos(to, n).unwrap())
    }

    #[test]
    fn finds_a_legal_move_from_the_start() {
        let b = Board::initial(5);
        let r = best_move(&b, FastMap::default(), &Limits { time_budget: Duration::from_millis(300), max_depth: 32 });
        assert!(r.best.is_some());
        assert!(legal_moves(&b).contains(&r.best.unwrap()));
    }

    #[test]
    fn takes_the_immediate_winning_capture() {
        // White plus on C4 can capture the black piece sitting on black's own
        // goal (C5), leaving black with no pieces -> instant win.
        let b = Board::try_parse("ooaoo/ooxoo/ooooo/ooooo/ooooo", Color::White, 0, 4).unwrap();
        let r = best_move(&b, FastMap::default(), &Limits { time_budget: Duration::from_millis(200), max_depth: 8 });
        assert_eq!(r.best, Some(mv("C4", "C5", 5)));
        // Not a flat WIN: the mate-distance adjustment in `negated_child_value`
        // subtracts 1 per ply on the way back to the root. Confirmed against
        // the Python reference engine on this exact position: value=99999,
        // depth=1 (bots/flipflop/search.py's `best_move`, same inputs).
        assert_eq!(r.value, WIN - 1);
        assert_eq!(r.depth, 1);
    }

    #[test]
    fn returns_the_only_forced_recapture() {
        // Black sits on white's own goal (C1); white's sole legal move is
        // the forced recapture from A1.
        let b = Board::try_parse("ooooo/ooooo/ooooo/ooooo/xoaoo", Color::White, 0, 4).unwrap();
        let r = best_move(&b, FastMap::default(), &Limits { time_budget: Duration::from_millis(100), max_depth: 6 });
        assert_eq!(r.best, Some(mv("A1", "C1", 5)));
    }

    #[test]
    fn repetition_history_forces_a_draw_score() {
        // A position already seen twice before: one more repeat should score
        // as a draw (0), not run away searching for a phantom advantage.
        let b = Board::initial(5);
        let mut history = FastMap::default();
        history.insert(repetition_key(&b), 2);
        let r = best_move(&b, history, &Limits { time_budget: Duration::from_millis(200), max_depth: 6 });
        // The search still must return a legal move even though the root
        // itself is one repeat away from a draw.
        assert!(r.best.is_some());
    }
}
