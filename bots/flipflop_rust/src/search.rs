//! Time-bounded, repetition-safe negamax search with a transposition table --
//! the same design as `bots/flipflop/search.py`, plus the raw throughput of
//! bitboard move generation. The opponent engine (Latch) has no
//! transposition table at all, so this is a genuine advantage on top of
//! matched speed, not just a port.

use crate::board::{Board, Color, Move, MoveList};
#[cfg(not(feature = "search-stats"))]
use crate::eval::heuristic;
#[cfg(feature = "search-stats")]
use crate::eval::heuristic_with_generation_stats;
use crate::eval::{EvalWeights, GoalDistances};
use crate::fast_hash::FastMap;
use crate::rules::{draw_status, legal_moves};
use std::time::{Duration, Instant};
#[cfg(feature = "parallel-search")]
use std::sync::{atomic::{AtomicBool, Ordering}, Arc};
#[cfg(feature = "parallel-search")]
use std::sync::{mpsc, Mutex};

pub const WIN: i32 = 100_000;
const INF: i32 = WIN + 1;
const MATE_FLOOR: i32 = WIN - 1_000;
const MAX_SEARCH_PLY: usize = 64;
const HISTORY_MAX: i32 = 32_000;
const ASPIRATION_INITIAL: i32 = 4_000;
const DEFAULT_TT_CAPACITY: usize = 1 << 16;

#[derive(Clone, Copy, Debug)]
struct TtEntry {
    depth: u32,
    value: i32,
    flag: Flag,
    best: Option<Move>,
}

#[derive(Clone, Copy)]
struct TtSlot {
    key: TtKey,
    entry: TtEntry,
    generation: u32,
}

/// Bounded, allocation-free after construction transposition table.  A
/// direct-mapped table is deliberately simple and predictable in the search
/// hot path; exact key comparison makes index collisions harmless.
struct TtTable {
    slots: Vec<Option<TtSlot>>,
    mask: usize,
    generation: u32,
}

/// Per-process search cache. The table is bounded and can safely be reused
/// across turns because every entry carries the complete position,
/// repetition-history context, and a generation for replacement aging.
pub struct SearchCache {
    table: TtTable,
}

impl SearchCache {
    pub fn new() -> Self { Self::with_capacity(DEFAULT_TT_CAPACITY) }

    pub fn with_capacity(capacity: usize) -> Self {
        Self { table: TtTable::with_capacity(capacity) }
    }

    pub fn capacity(&self) -> usize { self.table.slots.len() }
}

impl Default for SearchCache {
    fn default() -> Self { Self::new() }
}

impl TtTable {
    fn with_capacity(capacity: usize) -> Self {
        let size = capacity.max(1).next_power_of_two();
        Self { slots: vec![None; size], mask: size - 1, generation: 0 }
    }

    #[inline]
    fn next_generation(&mut self) {
        self.generation = self.generation.wrapping_add(1);
    }

    #[inline]
    fn index(key: &TtKey) -> usize {
        let a = mix64(key.position.repetition.wr as u64
            | ((key.position.repetition.wb as u64) << 32));
        let b = mix64(key.position.repetition.br as u64
            | ((key.position.repetition.bb as u64) << 32)
            ^ key.history_context[0].rotate_left(17)
            ^ key.history_context[1].rotate_left(39)
            ^ (key.position.since_capture as u64).wrapping_mul(0x9e37_79b9));
        (a ^ b
            ^ (key.position.turn as u64)
            ^ ((key.position.n as u64) << 8)
            ^ ((key.position.black_home_row as u64) << 16)
            ^ ((key.position.white_home_row as u64) << 24)) as usize
    }

    #[inline]
    fn get(&self, key: &TtKey) -> Option<TtEntry> {
        self.slots[Self::index(key) & self.mask]
            .filter(|slot| slot.key == *key)
            .map(|slot| slot.entry)
    }

    #[inline]
    fn insert(&mut self, key: TtKey, entry: TtEntry, replacements: &mut u64) {
        let index = Self::index(&key) & self.mask;
        let replace = match self.slots[index] {
            None => true,
            Some(slot) if slot.key == key => true,
            Some(slot) => entry.depth >= slot.entry.depth || slot.generation != self.generation,
        };
        if replace {
            if self.slots[index].is_some() && self.slots[index].as_ref().is_some_and(|s| s.key != key) {
                *replacements += 1;
            }
            self.slots[index] = Some(TtSlot { key, entry, generation: self.generation });
        }
    }
}

/// Exact board tuple used by the official board-only repetition rule. Unlike
/// the former shifted XOR, equality cannot alias distinct bitboards.
#[derive(Clone, Copy, PartialEq, Eq, Debug, Hash)]
pub struct RepetitionKey {
    wr: u32,
    wb: u32,
    br: u32,
    bb: u32,
}

/// Exact state whose search value can differ even when its pieces do not.
#[derive(Clone, Copy, PartialEq, Eq, Debug, Hash)]
pub struct SearchPositionKey {
    repetition: RepetitionKey,
    turn: Color,
    n: u8,
    black_home_row: u8,
    white_home_row: u8,
    since_capture: u16,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug, Hash)]
struct TtKey {
    position: SearchPositionKey,
    /// Order-independent signature of the complete repetition-count map.
    /// Two independently mixed 64-bit lanes reduce accidental-alias risk
    /// compared with one lane, but this remains probabilistic verification,
    /// not mathematical equality. Actual threefold decisions still use exact
    /// RepetitionKeys.
    history_context: [u64; 2],
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Flag {
    Exact,
    Lower,
    Upper,
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct SearchStats {
    pub nodes: u64,
    /// All legal-move lists actually created, including opponent lists made
    /// inside static evaluation. Reuse of a precomputed root list is not a
    /// generation and is therefore counted only once.
    #[cfg(feature = "search-stats")]
    pub generated_move_lists: u64,
    /// Sum of the lengths of every list counted above.
    #[cfg(feature = "search-stats")]
    pub generated_moves: u64,
    /// Subset of `generated_move_lists` created internally by evaluation.
    #[cfg(feature = "search-stats")]
    pub eval_generated_move_lists: u64,
    /// Subset of `generated_moves` created internally by evaluation.
    #[cfg(feature = "search-stats")]
    pub eval_generated_moves: u64,
    #[cfg(feature = "search-stats")]
    pub leaf_evals: u64,
    #[cfg(feature = "search-stats")]
    pub root_evals: u64,
    #[cfg(feature = "search-stats")]
    pub children_searched: u64,
    #[cfg(feature = "search-stats")]
    pub beta_cutoffs: u64,
    #[cfg(feature = "search-stats")]
    pub first_move_beta_cutoffs: u64,
    #[cfg(feature = "search-stats")]
    pub tt_probes: u64,
    pub tt_hits: u64,
    #[cfg(feature = "search-stats")]
    pub tt_cutoffs: u64,
    #[cfg(feature = "search-stats")]
    pub tt_stores: u64,
    #[cfg(feature = "search-stats")]
    pub tt_replacements: u64,
    #[cfg(feature = "search-stats")]
    pub lmr_reductions: u64,
    #[cfg(feature = "search-stats")]
    pub lmr_researches: u64,
    #[cfg(feature = "search-stats")]
    pub legal_move_lists_seen: u64,
    #[cfg(feature = "search-stats")]
    pub legal_moves_seen: u64,
    #[cfg(feature = "search-stats")]
    pub max_legal_moves: u64,
    #[cfg(feature = "search-stats")]
    pub killer_moves_ordered: u64,
    #[cfg(feature = "search-stats")]
    pub history_moves_ordered: u64,
    #[cfg(feature = "search-stats")]
    pub killer_cutoffs: u64,
    #[cfg(feature = "search-stats")]
    pub history_cutoffs: u64,
    #[cfg(feature = "search-stats")]
    pub pvs_null_window_searches: u64,
    #[cfg(feature = "search-stats")]
    pub pvs_researches: u64,
    #[cfg(feature = "search-stats")]
    pub aspiration_researches: u64,
    #[cfg(feature = "search-stats")]
    pub aspiration_fail_low: u64,
    #[cfg(feature = "search-stats")]
    pub aspiration_fail_high: u64,
    #[cfg(feature = "search-stats")]
    pub movegen_ns: u128,
    #[cfg(feature = "search-stats")]
    pub eval_ns: u128,
}

impl SearchStats {
    #[cfg(feature = "parallel-search")]
    fn accumulate(&mut self, other: SearchStats) {
        self.nodes += other.nodes;
        self.tt_hits += other.tt_hits;
        #[cfg(feature = "search-stats")]
        {
            self.generated_move_lists += other.generated_move_lists;
            self.generated_moves += other.generated_moves;
            self.eval_generated_move_lists += other.eval_generated_move_lists;
            self.eval_generated_moves += other.eval_generated_moves;
            self.leaf_evals += other.leaf_evals;
            self.root_evals += other.root_evals;
            self.children_searched += other.children_searched;
            self.beta_cutoffs += other.beta_cutoffs;
            self.first_move_beta_cutoffs += other.first_move_beta_cutoffs;
            self.tt_probes += other.tt_probes;
            self.tt_cutoffs += other.tt_cutoffs;
            self.tt_stores += other.tt_stores;
            self.tt_replacements += other.tt_replacements;
            self.lmr_reductions += other.lmr_reductions;
            self.lmr_researches += other.lmr_researches;
            self.legal_move_lists_seen += other.legal_move_lists_seen;
            self.legal_moves_seen += other.legal_moves_seen;
            self.max_legal_moves = self.max_legal_moves.max(other.max_legal_moves);
            self.killer_moves_ordered += other.killer_moves_ordered;
            self.history_moves_ordered += other.history_moves_ordered;
            self.killer_cutoffs += other.killer_cutoffs;
            self.history_cutoffs += other.history_cutoffs;
            self.pvs_null_window_searches += other.pvs_null_window_searches;
            self.pvs_researches += other.pvs_researches;
            self.aspiration_researches += other.aspiration_researches;
            self.aspiration_fail_low += other.aspiration_fail_low;
            self.aspiration_fail_high += other.aspiration_fail_high;
            self.movegen_ns += other.movegen_ns;
            self.eval_ns += other.eval_ns;
        }
    }

    /// Mean legal-list length at nodes where search consumed a move list.
    /// This is not the effective alpha-beta branching factor; use
    /// `children_searched` with internal-node counts for that analysis.
    #[cfg(feature = "search-stats")]
    pub fn average_legal_moves(&self) -> f64 {
        if self.legal_move_lists_seen == 0 {
            0.0
        } else {
            self.legal_moves_seen as f64 / self.legal_move_lists_seen as f64
        }
    }

    pub fn nps(&self, elapsed: Duration) -> f64 {
        let seconds = elapsed.as_secs_f64();
        if seconds == 0.0 {
            0.0
        } else {
            self.nodes as f64 / seconds
        }
    }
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
    pub stats: SearchStats,
    pub elapsed: Duration,
}

#[cfg(feature = "parallel-search")]
struct RootJob {
    board: Board,
    history: Arc<FastMap<RepetitionKey, u32>>,
    deadline: Instant,
    depth: u32,
    move_: Move,
    alpha: i32,
    beta: i32,
    index: usize,
    stop: Arc<AtomicBool>,
}

#[cfg(feature = "parallel-search")]
struct RootAnswer {
    index: usize,
    score: Option<i32>,
    bound: i32,
    stats: SearchStats,
}

struct Ctx<'a> {
    dist: GoalDistances,
    weights: EvalWeights,
    deadline: Instant,
    aborted: bool,
    stats: SearchStats,
    /// Board-key path: game history (as passed in) followed by the current
    /// search line, mirroring the Python engine's `known_history` contract.
    history: FastMap<RepetitionKey, u32>,
    table: &'a mut TtTable,
    history_context: [u64; 2],
    killers: [[Option<Move>; 2]; MAX_SEARCH_PLY],
    move_history: [[[i32; 25]; 25]; 2],
    options: SearchOptions,
    #[cfg(feature = "parallel-search")]
    stop: Option<&'a AtomicBool>,
}

#[derive(Clone, Copy)]
struct SearchOptions {
    use_move_heuristics: bool,
    use_pvs: bool,
    use_aspiration: bool,
    use_lmr: bool,
}

impl Default for SearchOptions {
    fn default() -> Self {
        Self {
            use_move_heuristics: true,
            use_pvs: true,
            use_aspiration: true,
            use_lmr: true,
        }
    }
}

#[inline]
fn generate_moves(_ctx: &mut Ctx<'_>, b: &Board) -> MoveList {
    #[cfg(feature = "search-stats")]
    let started = Instant::now();
    let moves = legal_moves(b);
    #[cfg(feature = "search-stats")]
    {
        _ctx.stats.movegen_ns += started.elapsed().as_nanos();
        _ctx.stats.generated_move_lists += 1;
        _ctx.stats.generated_moves += moves.len() as u64;
    }
    moves
}

#[cfg(feature = "search-stats")]
#[inline]
fn record_legal_moves(ctx: &mut Ctx<'_>, move_count: usize) {
    let move_count = move_count as u64;
    ctx.stats.legal_move_lists_seen += 1;
    ctx.stats.legal_moves_seen += move_count;
    ctx.stats.max_legal_moves = ctx.stats.max_legal_moves.max(move_count);
}

#[inline]
fn evaluate(ctx: &mut Ctx<'_>, b: &Board, moves: &[Move]) -> i32 {
    #[cfg(feature = "search-stats")]
    let started = Instant::now();
    #[cfg(feature = "search-stats")]
    {
        let (value, generated) =
            heuristic_with_generation_stats(b, b.turn, &ctx.dist, &ctx.weights, Some(moves));
        ctx.stats.generated_move_lists += generated.lists;
        ctx.stats.generated_moves += generated.moves;
        ctx.stats.eval_generated_move_lists += generated.lists;
        ctx.stats.eval_generated_moves += generated.moves;
        ctx.stats.eval_ns += started.elapsed().as_nanos();
        value
    }
    #[cfg(not(feature = "search-stats"))]
    {
        heuristic(b, b.turn, &ctx.dist, &ctx.weights, Some(moves))
    }
}

struct SearchTimeout;

impl Ctx<'_> {
    #[inline]
    fn check_deadline(&mut self) -> Result<(), SearchTimeout> {
        // Poll sparsely: checking the clock every node would dominate the
        // hot path on a board this small.
        if self.stats.nodes & 1023 == 0 && Instant::now() >= self.deadline {
            self.aborted = true;
        }
        #[cfg(feature = "parallel-search")]
        if self.stop.is_some_and(|stop| stop.load(Ordering::Relaxed)) {
            self.aborted = true;
        }
        if self.aborted {
            Err(SearchTimeout)
        } else {
            Ok(())
        }
    }
}

#[inline]
fn mix64(mut value: u64) -> u64 {
    value ^= value >> 30;
    value = value.wrapping_mul(0xbf58_476d_1ce4_e5b9);
    value ^= value >> 27;
    value = value.wrapping_mul(0x94d0_49bb_1331_11eb);
    value ^ (value >> 31)
}

#[inline]
fn repetition_lanes(key: RepetitionKey, count: u32) -> [u64; 2] {
    let low = key.wr as u64 | ((key.wb as u64) << 32);
    let high = key.br as u64 | ((key.bb as u64) << 32);
    let count = count as u64;
    [
        mix64(low ^ high.rotate_left(23) ^ count.wrapping_mul(0x9e37_79b9_7f4a_7c15)),
        mix64(high ^ low.rotate_left(41) ^ count.wrapping_mul(0xd6e8_feb8_6659_fd93)),
    ]
}

#[inline]
fn change_repetition_count(
    context: [u64; 2],
    key: RepetitionKey,
    old_count: u32,
    new_count: u32,
) -> [u64; 2] {
    let old = if old_count == 0 {
        [0, 0]
    } else {
        repetition_lanes(key, old_count)
    };
    let new = if new_count == 0 {
        [0, 0]
    } else {
        repetition_lanes(key, new_count)
    };
    [context[0] ^ old[0] ^ new[0], context[1] ^ old[1] ^ new[1]]
}

fn repetition_context(history: &FastMap<RepetitionKey, u32>) -> [u64; 2] {
    history.iter().fold([0, 0], |context, (&key, &count)| {
        change_repetition_count(context, key, 0, count)
    })
}

/// Exact key for state-dependent search values. Hash collisions are harmless
/// because `HashMap` verifies this complete tuple with `Eq`.
pub fn tt_key(b: &Board) -> SearchPositionKey {
    SearchPositionKey {
        repetition: repetition_key(b),
        turn: b.turn,
        n: b.n,
        black_home_row: b.black_home_row,
        white_home_row: b.white_home_row,
        since_capture: b.since_capture,
    }
}

/// Key for threefold-repetition counting: board-only, turn-independent --
/// matches the official rule ("if the same board position appears three
/// times"), the Python reference engine's `_history` Counter (keyed on the
/// raw board tuple with no turn component), and the opponent engine's own
/// `Key = (wr, wb, br, bb)` type, which likewise omits turn.
pub fn repetition_key(b: &Board) -> RepetitionKey {
    RepetitionKey {
        wr: b.wr,
        wb: b.wb,
        br: b.br,
        bb: b.bb,
    }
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

#[inline]
fn color_index(color: Color) -> usize {
    match color {
        Color::White => 0,
        Color::Black => 1,
    }
}

#[inline]
fn is_capture(b: &Board, m: Move) -> bool {
    let goals = (1u32 << b.own_goal(Color::White)) | (1u32 << b.own_goal(Color::Black));
    goals & (1u32 << m.to) != 0 && b.occupied() & (1u32 << m.to) != 0
}

fn order_moves(
    ctx: &mut Ctx<'_>,
    b: &Board,
    moves: &mut [Move],
    cached: Option<Move>,
    threatened: bool,
    ply: usize,
) {
    let friendly_goal = b.own_goal(b.turn);
    let opponent_goal = b.own_goal(b.turn.opponent());
    let occ = b.occupied();
    let killers = if ctx.options.use_move_heuristics && ply < MAX_SEARCH_PLY {
        ctx.killers[ply]
    } else {
        [None, None]
    };
    let color = color_index(b.turn);
    #[cfg(feature = "search-stats")]
    if ctx.options.use_move_heuristics {
        for &m in moves.iter() {
            let capture = is_capture(b, m);
            if !capture && (Some(m) == killers[0] || Some(m) == killers[1]) {
                ctx.stats.killer_moves_ordered += 1;
            } else if !capture && ctx.move_history[color][m.from as usize][m.to as usize] != 0 {
                ctx.stats.history_moves_ordered += 1;
            }
        }
    }
    moves.sort_unstable_by_key(|m| {
        let is_capture =
            (m.to == friendly_goal || m.to == opponent_goal) && occ & (1u32 << m.to) != 0;
        let is_tactical =
            (threatened && m.to == friendly_goal) || m.to == opponent_goal || is_capture;
        let killer_rank = if is_tactical {
            2
        } else if Some(*m) == killers[0] {
            0
        } else if Some(*m) == killers[1] {
            1
        } else {
            2
        };
        let history_score = if ctx.options.use_move_heuristics && !is_tactical {
            ctx.move_history[color][m.from as usize][m.to as usize]
        } else {
            0
        };
        (
            if threatened && m.to == friendly_goal {
                0
            } else {
                1
            },
            if Some(*m) == cached { 0 } else { 1 },
            if m.to == opponent_goal { 0 } else { 1 },
            if is_capture { 0 } else { 1 },
            killer_rank,
            -history_score,
            m.from,
            m.to,
        )
    });
}

fn record_quiet_cutoff(ctx: &mut Ctx<'_>, color: Color, ply: usize, m: Move, depth: u32) {
    if !ctx.options.use_move_heuristics {
        return;
    }
    // Capture the pre-update heuristic state so telemetry describes the
    // ordering signal that actually preceded this cutoff.  In particular,
    // `history_cutoffs` must not count every quiet cutoff: a move with no
    // history score is not a history-driven cutoff.
    let _was_killer =
        ply < MAX_SEARCH_PLY && (ctx.killers[ply][0] == Some(m) || ctx.killers[ply][1] == Some(m));
    let _was_history = ctx.move_history[color_index(color)][m.from as usize][m.to as usize] > 0;
    #[cfg(feature = "search-stats")]
    {
        if _was_history {
            ctx.stats.history_cutoffs += 1;
        }
        if _was_killer {
            ctx.stats.killer_cutoffs += 1;
        }
    }
    if ply < MAX_SEARCH_PLY && ctx.killers[ply][0] != Some(m) {
        ctx.killers[ply][1] = ctx.killers[ply][0];
        ctx.killers[ply][0] = Some(m);
    }
    let reward = (depth as i32).saturating_mul(depth as i32).max(1);
    let score = &mut ctx.move_history[color_index(color)][m.from as usize][m.to as usize];
    *score = score.saturating_add(reward).min(HISTORY_MAX);
}

fn decay_move_history(ctx: &mut Ctx<'_>) {
    if !ctx.options.use_move_heuristics {
        return;
    }
    for color in &mut ctx.move_history {
        for from in color {
            for score in from {
                *score /= 2;
            }
        }
    }
}

fn negamax(
    ctx: &mut Ctx<'_>,
    b: &Board,
    depth: u32,
    alpha: i32,
    beta: i32,
    precomputed_moves: Option<MoveList>,
    ply: usize,
) -> Result<(i32, Option<Move>), SearchTimeout> {
    ctx.stats.nodes += 1;
    ctx.check_deadline()?;

    let rep_key = repetition_key(b);
    let previous_occurrence = ctx.history.get(&rep_key).copied().unwrap_or(0);
    let occurrence = previous_occurrence + 1;
    ctx.history.insert(rep_key, occurrence);
    ctx.history_context = change_repetition_count(
        ctx.history_context,
        rep_key,
        previous_occurrence,
        occurrence,
    );
    let result = (|| -> Result<(i32, Option<Move>), SearchTimeout> {
        if occurrence >= 3 {
            return Ok((0, None));
        }
        if draw_status(b, false).is_some() {
            return Ok((0, None));
        }

        // TT lookup before move generation: a hit that fully resolves this
        // node (exact value, or a bound that triggers a cutoff) means the
        // move list was never going to be used, so generating it first (as
        // an earlier version of this function did) wasted a full move
        // generation on every internal node regardless of TT outcome.
        let key = TtKey {
            position: tt_key(b),
            history_context: ctx.history_context,
        };
        #[cfg(feature = "search-stats")]
        {
            ctx.stats.tt_probes += 1;
        }
        let tt_cached = ctx.table.get(&key);
        let cached_move = tt_cached.and_then(|e| e.best);
        let alpha_original = alpha;
        let beta_original = beta;
        let mut alpha = alpha;
        let mut beta = beta;
        if let Some(entry) = tt_cached {
            ctx.stats.tt_hits += 1;
            if entry.depth >= depth {
                match entry.flag {
                    Flag::Exact => {
                        #[cfg(feature = "search-stats")]
                        {
                            ctx.stats.tt_cutoffs += 1;
                        }
                        return Ok((entry.value, entry.best));
                    }
                    Flag::Lower => alpha = alpha.max(entry.value),
                    Flag::Upper => beta = beta.min(entry.value),
                }
                if alpha >= beta {
                    #[cfg(feature = "search-stats")]
                    {
                        ctx.stats.tt_cutoffs += 1;
                    }
                    return Ok((entry.value, entry.best));
                }
            }
        }

        let mut moves = match precomputed_moves {
            Some(moves) => moves,
            None => generate_moves(ctx, b),
        };
        #[cfg(feature = "search-stats")]
        record_legal_moves(ctx, moves.len());
        if moves.is_empty() {
            // Side to move cannot move (including an unreachable forced
            // recapture), so it loses. Mate distance is applied by the edge.
            return Ok((-WIN, None));
        }
        if depth == 0 {
            #[cfg(feature = "search-stats")]
            {
                ctx.stats.leaf_evals += 1;
            }
            let value = evaluate(ctx, b, &moves);
            return Ok((value, None));
        }

        let friendly_goal = b.own_goal(b.turn);
        let threatened = b.occupied() & (1u32 << friendly_goal) != 0
            && b.piece_at(friendly_goal).map(|(c, _)| c) != Some(b.turn);
        order_moves(ctx, b, &mut moves, cached_move, threatened, ply);

        let mut best_value = -INF;
        let mut best_move = None;
        for (move_index, m) in moves.into_iter().enumerate() {
            ctx.check_deadline()?;
            #[cfg(feature = "search-stats")]
            {
                ctx.stats.children_searched += 1;
            }
            let is_first_move = move_index == 0;
            let child = b.make_generated(m);
            let is_capture_move = is_capture(b, m);
            let is_goal_move = m.to == b.own_goal(b.turn) || m.to == b.own_goal(b.turn.opponent());
            let is_killer = ply < MAX_SEARCH_PLY
                && (ctx.killers[ply][0] == Some(m) || ctx.killers[ply][1] == Some(m));
            let can_reduce = ctx.options.use_lmr
                && depth >= 5
                && move_index >= 6
                && !is_capture_move
                && !is_goal_move
                && !is_killer
                && Some(m) != cached_move
                && !(threatened && m.to == friendly_goal);
            let mut value;
            if can_reduce {
                #[cfg(feature = "search-stats")]
                { ctx.stats.lmr_reductions += 1; }
                let reduced_depth = depth.saturating_sub(2);
                let (child_value, _) = negamax(
                    ctx, &child, reduced_depth, child_bound(beta), child_bound(alpha), None, ply + 1,
                )?;
                value = negated_child_value(child_value);
                if value > alpha {
                    #[cfg(feature = "search-stats")]
                    { ctx.stats.lmr_researches += 1; }
                    let (child_value, _) = negamax(
                        ctx, &child, depth - 1, child_bound(beta), child_bound(alpha), None, ply + 1,
                    )?;
                    value = negated_child_value(child_value);
                }
            } else if ctx.options.use_pvs && !is_first_move && alpha < beta {
                #[cfg(feature = "search-stats")]
                {
                    ctx.stats.pvs_null_window_searches += 1;
                }
                let null_beta = (alpha + 1).min(INF);
                let (child_value, _) = negamax(
                    ctx,
                    &child,
                    depth - 1,
                    child_bound(null_beta),
                    child_bound(alpha),
                    None,
                    ply + 1,
                )?;
                value = negated_child_value(child_value);
                if value > alpha && value < beta {
                    #[cfg(feature = "search-stats")]
                    {
                        ctx.stats.pvs_researches += 1;
                    }
                    let (child_value, _) = negamax(
                        ctx,
                        &child,
                        depth - 1,
                        child_bound(beta),
                        child_bound(alpha),
                        None,
                        ply + 1,
                    )?;
                    value = negated_child_value(child_value);
                }
            } else {
                let (child_value, _) = negamax(
                    ctx,
                    &child,
                    depth - 1,
                    child_bound(beta),
                    child_bound(alpha),
                    None,
                    ply + 1,
                )?;
                value = negated_child_value(child_value);
            }
            if value > best_value {
                best_value = value;
                best_move = Some(m);
            }
            if value > alpha {
                alpha = value;
            }
            if alpha >= beta {
                #[cfg(feature = "search-stats")]
                {
                    ctx.stats.beta_cutoffs += 1;
                    if is_first_move {
                        ctx.stats.first_move_beta_cutoffs += 1;
                    }
                }
                if !is_capture(b, m) && m.to != b.own_goal(b.turn.opponent()) {
                    record_quiet_cutoff(ctx, b.turn, ply, m, depth);
                }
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
        let entry = TtEntry {
                depth,
                value: best_value,
                flag,
                best: best_move,
            };
        let mut replacements = 0;
        ctx.table.insert(key, entry, &mut replacements);
        #[cfg(feature = "search-stats")]
        {
            ctx.stats.tt_stores += 1;
            ctx.stats.tt_replacements += replacements;
        }
        Ok((best_value, best_move))
    })();

    ctx.history_context = change_repetition_count(
        ctx.history_context,
        rep_key,
        occurrence,
        previous_occurrence,
    );
    if occurrence == 1 {
        ctx.history.remove(&rep_key);
    } else {
        ctx.history.insert(rep_key, occurrence - 1);
    }
    result
}

fn search_iteration(
    ctx: &mut Ctx<'_>,
    b: &Board,
    root_moves: &MoveList,
    depth: u32,
    previous_value: Option<i32>,
) -> Result<(i32, Option<Move>), SearchTimeout> {
    if !ctx.options.use_aspiration
        || previous_value.is_none()
        || previous_value.is_some_and(|value| value.abs() >= MATE_FLOOR)
    {
        return negamax(ctx, b, depth, -INF, INF, Some(root_moves.clone()), 0);
    }

    let center = previous_value.unwrap();
    let mut delta = ASPIRATION_INITIAL;
    loop {
        let alpha = center.saturating_sub(delta).max(-INF);
        let beta = center.saturating_add(delta).min(INF);
        let result = negamax(ctx, b, depth, alpha, beta, Some(root_moves.clone()), 0)?;
        if result.0 <= alpha && alpha > -INF {
            #[cfg(feature = "search-stats")]
            {
                ctx.stats.aspiration_fail_low += 1;
                ctx.stats.aspiration_researches += 1;
            }
        } else if result.0 >= beta && beta < INF {
            #[cfg(feature = "search-stats")]
            {
                ctx.stats.aspiration_fail_high += 1;
                ctx.stats.aspiration_researches += 1;
            }
        } else {
            return Ok(result);
        }
        delta = delta.saturating_mul(2).min(INF * 2);
    }
}

fn best_move_with_options(
    b: &Board,
    history: FastMap<RepetitionKey, u32>,
    limits: &Limits,
    options: SearchOptions,
) -> SearchResult {
    let mut cache = SearchCache::new();
    search_with_cache(b, history, limits, options, &mut cache)
}

fn search_with_cache(
    b: &Board,
    history: FastMap<RepetitionKey, u32>,
    limits: &Limits,
    options: SearchOptions,
    cache: &mut SearchCache,
) -> SearchResult {
    let started = Instant::now();
    // Advance once per root search so entries from older turns age even when
    // the new search times out before completing its first iteration.
    cache.table.next_generation();
    let weights = EvalWeights::default();
    let dist = GoalDistances::new(b);
    let history_context = repetition_context(&history);
    let mut ctx = Ctx {
        dist,
        weights,
        deadline: started + limits.time_budget,
        aborted: false,
        stats: SearchStats::default(),
        history,
        table: &mut cache.table,
        history_context,
        killers: [[None; 2]; MAX_SEARCH_PLY],
        move_history: [[[0; 25]; 25]; 2],
        options,
        #[cfg(feature = "parallel-search")]
        stop: None,
    };

    let root_moves = generate_moves(&mut ctx, b);
    if root_moves.is_empty() {
        let is_repetition_draw = ctx.history.get(&repetition_key(b)).copied().unwrap_or(0) + 1 >= 3;
        let value = if is_repetition_draw || draw_status(b, false).is_some() {
            0
        } else {
            -WIN
        };
        return SearchResult {
            best: None,
            value,
            depth: 0,
            nodes: ctx.stats.nodes,
            tt_hits: ctx.stats.tt_hits,
            stats: ctx.stats,
            elapsed: started.elapsed(),
        };
    }
    // A single legal move is still searched to full depth/time, matching the
    // Python reference: the move itself can't change, but searching through
    // a forced line can surface a mate a few plies later that a placeholder
    // value would hide, and it's diagnostically honest either way.

    let mut result_move = root_moves[0];
    #[cfg(feature = "search-stats")]
    {
        ctx.stats.root_evals += 1;
    }
    let mut result_value = evaluate(&mut ctx, b, &root_moves);
    let mut completed_depth = 0;

    for depth in 1..=limits.max_depth {
        ctx.table.next_generation();
        if depth > 1 {
            decay_move_history(&mut ctx);
        }
        let previous_value = (completed_depth > 0).then_some(result_value);
        match search_iteration(&mut ctx, b, &root_moves, depth, previous_value) {
            Ok((value, Some(m))) => {
                result_move = m;
                result_value = value;
                completed_depth = depth;
                if value.abs() >= MATE_FLOOR {
                    break;
                }
            }
            Ok((value, None)) => {
                // The line protocol requires a legal move response even when
                // the root is already drawn. Keep the fallback move but
                // publish the correct draw score.
                result_value = value;
                completed_depth = depth;
                break;
            }
            Err(SearchTimeout) => break,
        }
    }

    SearchResult {
        best: Some(result_move),
        value: result_value,
        depth: completed_depth,
        nodes: ctx.stats.nodes,
        tt_hits: ctx.stats.tt_hits,
        stats: ctx.stats,
        elapsed: started.elapsed(),
    }
}

/// Search `b` for the best move. `history` is prior board keys in the game
/// (for threefold repetition); pass an empty map if unknown, matching the
/// Python engine's `known_history` contract (root board occurrence included).
pub fn best_move(b: &Board, history: FastMap<RepetitionKey, u32>, limits: &Limits) -> SearchResult {
    best_move_with_options(b, history, limits, SearchOptions::default())
}

/// Search using a caller-owned bounded cache. The normal engine process keeps
/// one instance for the whole game, allowing useful transpositions to survive
/// turns while exact keys prevent incompatible history contexts from matching.
pub fn best_move_with_cache(
    b: &Board,
    history: FastMap<RepetitionKey, u32>,
    limits: &Limits,
    cache: &mut SearchCache,
) -> SearchResult {
    search_with_cache(b, history, limits, SearchOptions::default(), cache)
}

/// Search with optional root parallelism. `workers == 1` is exactly the
/// existing deterministic single-threaded search. Workers own independent
/// contexts and transposition tables; only completed root iterations are
/// published, so a timeout can never replace the last legal PV.
pub fn best_move_with_cache_threads(
    b: &Board,
    history: FastMap<RepetitionKey, u32>,
    limits: &Limits,
    cache: &mut SearchCache,
    workers: usize,
) -> SearchResult {
    #[cfg(not(feature = "parallel-search"))]
    {
        let _ = workers;
        return best_move_with_cache(b, history, limits, cache);
    }
    #[cfg(feature = "parallel-search")]
    {
    // Root splitting only amortizes its thread/clone overhead on genuinely
    // branching, non-trivial searches. Keep shallow or forced positions on
    // the deterministic path.
    // Two workers do not amortize context/thread startup on the measured
    // 5x5 branching factors and can lose a completed iteration under a tight
    // clock; reserve root splitting for at least four workers.
    if workers < 4 || limits.max_depth < 4 || legal_moves(b).len() <= 2 {
        return best_move_with_cache(b, history, limits, cache);
    }
    parallel_search_with_cache(b, history, limits, cache, workers)
    }
}

#[cfg(feature = "parallel-search")]
fn parallel_search_with_cache(
    b: &Board,
    history: FastMap<RepetitionKey, u32>,
    limits: &Limits,
    cache: &mut SearchCache,
    workers: usize,
) -> SearchResult {
    let started = Instant::now();
    let deadline = started + limits.time_budget;
    cache.table.next_generation();
    let mut ordering_ctx = make_ctx(b, history.clone(), deadline, cache, None);
    let mut root_moves = generate_moves(&mut ordering_ctx, b);
    if root_moves.is_empty() {
        let repetition_draw = ordering_ctx.history.get(&repetition_key(b)).copied().unwrap_or(0) + 1 >= 3;
        let value = if repetition_draw || draw_status(b, false).is_some() { 0 } else { -WIN };
        return SearchResult { best: None, value, depth: 0, nodes: 0, tt_hits: 0,
            stats: ordering_ctx.stats, elapsed: started.elapsed() };
    }
    let repetition_draw = ordering_ctx.history.get(&repetition_key(b)).copied().unwrap_or(0) + 1 >= 3;
    if repetition_draw || draw_status(b, false).is_some() {
        return SearchResult {
            best: Some(root_moves[0]), value: 0,
            depth: u32::from(limits.max_depth > 0), nodes: 0, tt_hits: 0,
            stats: ordering_ctx.stats, elapsed: started.elapsed(),
        };
    }
    let threatened = b.occupied() & (1u32 << b.own_goal(b.turn)) != 0
        && b.piece_at(b.own_goal(b.turn)).map(|(c, _)| c) != Some(b.turn);
    order_moves(&mut ordering_ctx, b, &mut root_moves, None, threatened, 0);
    let mut result_move = root_moves[0];
    let mut result_value = evaluate(&mut ordering_ctx, b, &root_moves);
    let mut completed_depth = 0;
    let mut total_stats = ordering_ctx.stats;
    let shared_history = Arc::new(history.clone());
    let worker_count = workers.min(root_moves.len().saturating_sub(1));
    let (jobs_tx, answers_rx, worker_handles) = spawn_root_workers(worker_count);
    for depth in 1..=limits.max_depth {
        cache.table.next_generation();
        let stop = Arc::new(AtomicBool::new(false));
        let pv = root_moves[0];
        let pv_result = search_root_move(b, &history, deadline, depth, pv, -INF, INF, cache, Some(&stop));
        let (pv_score, pv_stats) = match pv_result {
            Ok(x) => x,
            Err(stats) => { total_stats.accumulate(*stats); stop.store(true, Ordering::Relaxed); break; }
        };
        total_stats.accumulate(pv_stats);
        let mut scored: Vec<(usize, Move, i32, i32, SearchStats)> = Vec::new();
        for (index, &move_) in root_moves.iter().enumerate().skip(1) {
            let bound = pv_score;
            if jobs_tx.send(Some(RootJob {
                board: *b,
                history: Arc::clone(&shared_history),
                deadline,
                depth,
                move_,
                alpha: bound,
                beta: bound.saturating_add(1),
                index,
                stop: Arc::clone(&stop),
            })).is_err() {
                stop.store(true, Ordering::Relaxed);
                break;
            }
        }
        for _ in 1..root_moves.len() {
            match answers_rx.recv() {
                Ok(answer) => {
                    total_stats.accumulate(answer.stats);
                    if let Some(score) = answer.score {
                        scored.push((answer.index, root_moves[answer.index], score, answer.bound, answer.stats));
                    } else {
                        stop.store(true, Ordering::Relaxed);
                    }
                }
                Err(_) => { stop.store(true, Ordering::Relaxed); break; }
            }
        }
        if stop.load(Ordering::Relaxed) {
            break;
        }
        scored.push((0, pv, pv_score, -INF, pv_stats));
        // Null-window fail-highs are lower bounds. Re-search those candidates
        // against the exact PV alpha to establish exact scores and stable
        // root tie-breaking before publishing this iteration.
        let mut best = (pv_score, pv);
        for &(index, move_, score, bound, _) in &scored {
            if index == 0 { continue; }
            if score > bound {
                let (exact, exact_stats) = match search_root_move(b, &history, deadline, depth, move_, best.0, INF, cache, Some(&stop)) {
                    Ok(x) => x,
                    Err(stats) => { total_stats.accumulate(*stats); stop.store(true, Ordering::Relaxed); break; }
                };
                total_stats.accumulate(exact_stats);
                if exact > best.0 || (exact == best.0 && index < root_index(&root_moves, best.1)) {
                    best = (exact, move_);
                }
            }
        }
        if stop.load(Ordering::Relaxed) { break; }
        result_value = best.0;
        result_move = best.1;
        if let Some(index) = root_moves.iter().position(|&m| m == result_move) {
            root_moves.swap(0, index);
        }
        completed_depth = depth;
        if result_value.abs() >= MATE_FLOOR { break; }
    }
    for _ in 0..worker_count { let _ = jobs_tx.send(None); }
    drop(jobs_tx);
    for handle in worker_handles { let _ = handle.join(); }
    SearchResult { best: Some(result_move), value: result_value,
        depth: completed_depth, nodes: total_stats.nodes, tt_hits: total_stats.tt_hits,
        stats: total_stats, elapsed: started.elapsed() }
}

#[cfg(feature = "parallel-search")]
fn root_index(roots: &MoveList, wanted: Move) -> usize {
    roots.iter().position(|&m| m == wanted).unwrap_or(usize::MAX)
}

#[cfg(feature = "parallel-search")]
fn make_ctx<'a>(
    b: &Board,
    history: FastMap<RepetitionKey, u32>,
    deadline: Instant,
    cache: &'a mut SearchCache,
    stop: Option<&'a AtomicBool>,
) -> Ctx<'a> {
    Ctx {
        dist: GoalDistances::new(b),
        weights: EvalWeights::default(),
        deadline,
        aborted: false,
        stats: SearchStats::default(),
        history_context: repetition_context(&history),
        history,
        table: &mut cache.table,
        killers: [[None; 2]; MAX_SEARCH_PLY],
        move_history: [[[0; 25]; 25]; 2],
        options: SearchOptions::default(),
        stop,
    }
}

#[cfg(feature = "parallel-search")]
#[allow(clippy::too_many_arguments)]
fn search_root_move(
    b: &Board,
    history: &FastMap<RepetitionKey, u32>,
    deadline: Instant,
    depth: u32,
    move_: Move,
    alpha: i32,
    beta: i32,
    cache: &mut SearchCache,
    stop: Option<&AtomicBool>,
) -> Result<(i32, SearchStats), Box<SearchStats>> {
    let mut ctx = make_ctx(b, history.clone(), deadline, cache, stop);
    // Root workers must honor an already-expired budget before entering the
    // sparse per-node polling loop (the first node increments the counter).
    if ctx.check_deadline().is_err() { return Err(Box::new(ctx.stats)); }
    let child = b.make_generated(move_);
    let result = negamax(
        &mut ctx,
        &child,
        depth.saturating_sub(1),
        child_bound(beta),
        child_bound(alpha),
        None,
        1,
    );
    match result {
        Ok((child_value, _)) => Ok((negated_child_value(child_value), ctx.stats)),
        Err(_) => Err(Box::new(ctx.stats)),
    }
}

#[cfg(feature = "parallel-search")]
fn spawn_root_workers(
    count: usize,
) -> (mpsc::Sender<Option<RootJob>>, mpsc::Receiver<RootAnswer>, Vec<std::thread::JoinHandle<()>>) {
    let (jobs_tx, jobs_rx) = mpsc::channel::<Option<RootJob>>();
    let shared_rx = Arc::new(Mutex::new(jobs_rx));
    let (answers_tx, answers_rx) = mpsc::channel::<RootAnswer>();
    let mut handles = Vec::with_capacity(count);
    for _ in 0..count {
        let rx = Arc::clone(&shared_rx);
        let tx = answers_tx.clone();
        handles.push(std::thread::spawn(move || {
            let mut cache = SearchCache::new();
            loop {
                let job = match rx.lock().expect("root worker queue poisoned").recv() {
                    Ok(Some(job)) => job,
                    Ok(None) | Err(_) => break,
                };
                cache.table.next_generation();
                let answer = match search_root_move(
                    &job.board,
                    &job.history,
                    job.deadline,
                    job.depth,
                    job.move_,
                    job.alpha,
                    job.beta,
                    &mut cache,
                    Some(&job.stop),
                ) {
                    Ok((score, stats)) => RootAnswer {
                        index: job.index,
                        score: Some(score),
                        bound: job.alpha,
                        stats,
                    },
                    Err(stats) => RootAnswer {
                        index: job.index,
                        score: None,
                        bound: job.alpha,
                        stats: *stats,
                    },
                };
                if tx.send(answer).is_err() {
                    break;
                }
            }
        }));
    }
    drop(answers_tx);
    (jobs_tx, answers_rx, handles)
}


#[cfg(test)]
mod tests {
    use super::*;
    use crate::board::str_to_pos;

    fn mv(from: &str, to: &str, n: u8) -> Move {
        Move::new(str_to_pos(from, n).unwrap(), str_to_pos(to, n).unwrap())
    }

    fn test_ctx<'a>(b: &Board, options: SearchOptions, cache: &'a mut SearchCache) -> Ctx<'a> {
        Ctx {
            dist: GoalDistances::new(b),
            weights: EvalWeights::default(),
            deadline: Instant::now() + Duration::from_secs(30),
            aborted: false,
            stats: SearchStats::default(),
            history: FastMap::default(),
            table: &mut cache.table,
            history_context: [0, 0],
            killers: [[None; 2]; MAX_SEARCH_PLY],
            move_history: [[[0; 25]; 25]; 2],
            options,
            #[cfg(feature = "parallel-search")]
            stop: None,
        }
    }

    #[test]
    fn exact_keys_distinguish_former_xor_aliases_and_search_metadata() {
        let mut a = Board::initial(5);
        a.wr = 1 << 8;
        a.wb = 0;
        a.br = 0;
        a.bb = 0;
        let mut b = a;
        b.wr = 0;
        b.wb = 1;

        // The old `wr ^ (wb << 8)` encoding mapped both of these distinct
        // boards to bit 8. Exact tuple equality must keep them separate.
        assert_ne!(repetition_key(&a), repetition_key(&b));

        let mut changed = a;
        changed.turn = a.turn.opponent();
        assert_ne!(tt_key(&a), tt_key(&changed));
        changed = a;
        changed.since_capture = 1;
        assert_ne!(tt_key(&a), tt_key(&changed));
        changed = a;
        changed.black_home_row = 1;
        assert_ne!(tt_key(&a), tt_key(&changed));
    }

    #[test]
    fn bounded_tt_verifies_exact_keys_and_keeps_deeper_entries() {
        let board = Board::initial(3);
        let key_a = TtKey { position: tt_key(&board), history_context: [1, 2] };
        let mut other = board;
        other.turn = other.turn.opponent();
        let key_b = TtKey { position: tt_key(&other), history_context: [3, 4] };
        let shallow = TtEntry { depth: 2, value: 11, flag: Flag::Exact, best: None };
        let deep = TtEntry { depth: 6, value: 22, flag: Flag::Exact, best: None };
        let mut table = TtTable::with_capacity(1);
        let mut replacements = 0;
        table.insert(key_a, deep, &mut replacements);
        table.insert(key_b, shallow, &mut replacements);
        assert!(table.get(&key_a).is_some() || table.get(&key_b).is_some());
        // An exact key collision never returns the other position's value.
        if let Some(entry) = table.get(&key_a) { assert_eq!(entry.value, 22); }
        table.insert(key_b, deep, &mut replacements);
        assert_eq!(table.get(&key_b).unwrap().value, 22);
        assert!(replacements <= 2);
    }

    #[test]
    fn repetition_context_is_order_independent_but_distinguishes_counts() {
        let b = Board::initial(5);
        let root = repetition_key(&b);
        let other = repetition_key(&b.make(legal_moves(&b)[0]));
        let root_then_other =
            change_repetition_count(change_repetition_count([0, 0], root, 0, 1), other, 0, 1);
        let other_then_root =
            change_repetition_count(change_repetition_count([0, 0], other, 0, 1), root, 0, 1);
        assert_eq!(root_then_other, other_then_root);
        assert_ne!(root_then_other, change_repetition_count([0, 0], root, 0, 2));

        let restored = change_repetition_count(root_then_other, other, 1, 0);
        assert_eq!(restored, change_repetition_count([0, 0], root, 0, 1));
    }

    #[test]
    fn finds_a_legal_move_from_the_start() {
        let b = Board::initial(5);
        let r = best_move(
            &b,
            FastMap::default(),
            &Limits {
                time_budget: Duration::from_millis(300),
                max_depth: 32,
            },
        );
        assert!(r.best.is_some());
        assert!(legal_moves(&b).contains(&r.best.unwrap()));
    }

    #[test]
    fn persistent_cache_reuses_entries_between_search_calls() {
        let board = Board::initial(5);
        let limits = Limits { time_budget: Duration::from_secs(2), max_depth: 3 };
        let mut cache = SearchCache::with_capacity(32);
        let first = search_with_cache(&board, FastMap::default(), &limits, SearchOptions::default(), &mut cache);
        let second = search_with_cache(&board, FastMap::default(), &limits, SearchOptions::default(), &mut cache);
        assert_eq!(cache.capacity(), 32);
        assert!(first.best.is_some() && second.best.is_some());
        assert!(second.tt_hits > 0, "persistent cache was not consulted on second search");
        assert!(second.nodes < first.nodes, "cache reuse should reduce work: first={}, second={}", first.nodes, second.nodes);
    }

    #[cfg(feature = "search-stats")]
    #[test]
    fn search_statistics_are_internally_consistent() {
        let b = Board::initial(5);
        let r = best_move(
            &b,
            FastMap::default(),
            &Limits {
                time_budget: Duration::from_secs(5),
                max_depth: 3,
            },
        );
        let s = r.stats;
        assert_eq!(r.depth, 3);
        assert_eq!(r.nodes, s.nodes);
        assert_eq!(r.tt_hits, s.tt_hits);
        assert!(s.nodes > 0);
        assert!(s.generated_move_lists > 0);
        assert!(s.generated_moves >= s.generated_move_lists);
        assert_eq!(s.eval_generated_move_lists, s.leaf_evals + s.root_evals);
        assert!(s.eval_generated_moves >= s.eval_generated_move_lists);
        assert!(s.generated_move_lists >= s.eval_generated_move_lists);
        assert!(s.generated_moves >= s.eval_generated_moves);
        assert!(s.legal_move_lists_seen >= s.leaf_evals);
        assert!(s.legal_moves_seen >= s.max_legal_moves);
        assert!(s.tt_probes <= s.nodes);
        assert!(s.tt_hits <= s.tt_probes);
        assert!(s.tt_cutoffs <= s.tt_hits);
        assert!(s.tt_stores <= s.tt_probes);
        assert!(s.first_move_beta_cutoffs <= s.beta_cutoffs);
        assert_eq!(s.root_evals, 1);
        assert!(s.children_searched > 0);
        assert!(s.average_legal_moves() > 0.0);
        assert!(s.pvs_null_window_searches > 0);
        assert!(s.pvs_researches <= s.pvs_null_window_searches);
        assert_eq!(
            s.aspiration_researches,
            s.aspiration_fail_low + s.aspiration_fail_high
        );
    }

    #[test]
    fn enhanced_search_matches_full_window_non_pvs_reference() {
        let mut corpus = Vec::new();
        let mut board = Board::initial(3);
        for step in 0..8 {
            corpus.push(board);
            let moves = legal_moves(&board);
            if moves.is_empty() {
                break;
            }
            board = board.make_generated(moves[(step * 5 + 1) % moves.len()]);
        }

        let enhanced = SearchOptions::default();
        let reference = SearchOptions {
            use_move_heuristics: false,
            use_pvs: false,
            use_aspiration: false,
            use_lmr: false,
        };
        for (position_index, board) in corpus.iter().enumerate() {
            for depth in 1..=4 {
                let limits = Limits {
                    time_budget: Duration::from_secs(10),
                    max_depth: depth,
                };
                let fast = best_move_with_options(board, FastMap::default(), &limits, enhanced);
                let full = best_move_with_options(board, FastMap::default(), &limits, reference);
                assert_eq!(
                    (fast.depth, fast.value, fast.best),
                    (full.depth, full.value, full.best),
                    "position {position_index} at depth {depth}"
                );
            }
        }
    }

    #[test]
    fn conservative_lmr_matches_full_search_on_tactical_corpus() {
        let mut board = Board::initial(3);
        let mut corpus = Vec::new();
        for step in 0..4 {
            corpus.push(board);
            let moves = legal_moves(&board);
            if moves.is_empty() { break; }
            board = board.make_generated(moves[(step * 3 + 1) % moves.len()]);
        }
        let limits = Limits { time_budget: Duration::from_secs(10), max_depth: 5 };
        for board in corpus {
            let lmr = best_move_with_options(&board, FastMap::default(), &limits, SearchOptions::default());
            let full = best_move_with_options(&board, FastMap::default(), &limits, SearchOptions { use_lmr: false, ..SearchOptions::default() });
            assert_eq!((lmr.depth, lmr.value, lmr.best), (full.depth, full.value, full.best));
        }
    }

    #[test]
    fn aspiration_matches_full_window_with_identical_pvs_ordering() {
        let board = Board::try_parse("aooaa/booyo/oyooo/ooooo/xooox", Color::White, 0, 4).unwrap();
        let limits = Limits {
            time_budget: Duration::from_secs(20),
            max_depth: 5,
        };
        let aspiration = best_move_with_options(
            &board,
            FastMap::default(),
            &limits,
            SearchOptions::default(),
        );
        let full = best_move_with_options(
            &board,
            FastMap::default(),
            &limits,
            SearchOptions {
                use_aspiration: false,
                ..SearchOptions::default()
            },
        );
        assert_eq!(
            (aspiration.depth, aspiration.value, aspiration.best),
            (full.depth, full.value, full.best)
        );
    }

    #[test]
    fn tactical_and_cached_moves_stay_ahead_of_killer_and_history() {
        let board = Board::initial(5);
        let mut cache = SearchCache::new();
        let mut ctx = test_ctx(&board, SearchOptions::default(), &mut cache);
        let cached = Move::new(20, 15);
        let goal = Move::new(20, board.own_goal(Color::Black));
        let killer = Move::new(20, 10);
        let historical = Move::new(20, 5);
        ctx.killers[0][0] = Some(killer);
        ctx.move_history[color_index(board.turn)][historical.from as usize]
            [historical.to as usize] = 10_000;
        let mut moves = [historical, killer, goal, cached];
        order_moves(&mut ctx, &board, &mut moves, Some(cached), false, 0);
        assert_eq!(moves, [cached, goal, killer, historical]);

        let forced = Move::new(20, board.own_goal(Color::White));
        let mut threatened_moves = [cached, forced];
        order_moves(
            &mut ctx,
            &board,
            &mut threatened_moves,
            Some(cached),
            true,
            0,
        );
        assert_eq!(threatened_moves[0], forced);
    }

    #[test]
    fn history_rewards_saturate_and_decay() {
        let board = Board::initial(5);
        let mut cache = SearchCache::new();
        let mut ctx = test_ctx(&board, SearchOptions::default(), &mut cache);
        let quiet = Move::new(20, 15);
        for _ in 0..1_000 {
            record_quiet_cutoff(&mut ctx, board.turn, 0, quiet, 60);
        }
        let score =
            ctx.move_history[color_index(board.turn)][quiet.from as usize][quiet.to as usize];
        assert_eq!(score, HISTORY_MAX);
        decay_move_history(&mut ctx);
        assert_eq!(
            ctx.move_history[color_index(board.turn)][quiet.from as usize][quiet.to as usize],
            HISTORY_MAX / 2
        );
        assert_eq!(ctx.killers[0][0], Some(quiet));
    }

    #[test]
    fn expired_deadline_keeps_a_legal_completed_fallback() {
        let board = Board::initial(5);
        let result = best_move(
            &board,
            FastMap::default(),
            &Limits {
                time_budget: Duration::ZERO,
                max_depth: 60,
            },
        );
        assert!(result.best.is_some());
        assert!(legal_moves(&board).contains(&result.best.unwrap()));
        assert!(result.depth < 60);
    }

    #[cfg(feature = "parallel-search")]
    #[test]
    fn parallel_iterative_root_matches_serial_at_fixed_depth() {
        let board = Board::initial(5);
        let limits = Limits { time_budget: Duration::from_secs(10), max_depth: 4 };
        let mut serial_cache = SearchCache::new();
        let mut parallel_cache = SearchCache::new();
        let serial = best_move_with_cache(&board, FastMap::default(), &limits, &mut serial_cache);
        let parallel = best_move_with_cache_threads(
            &board, FastMap::default(), &limits, &mut parallel_cache, 4,
        );
        assert_eq!((parallel.depth, parallel.value), (serial.depth, serial.value));
        assert_eq!(parallel.best, serial.best);
    }

    #[cfg(feature = "parallel-search")]
    #[test]
    fn parallel_root_never_publishes_null_window_fail_low_as_exact() {
        let board = Board::try_parse("aooaa/booyo/oyooo/ooooo/xooox", Color::White, 0, 4).unwrap();
        let limits = Limits { time_budget: Duration::from_secs(5), max_depth: 5 };
        let serial = best_move(&board, FastMap::default(), &limits);
        for _ in 0..8 {
            let mut cache = SearchCache::new();
            let parallel = best_move_with_cache_threads(
                &board, FastMap::default(), &limits, &mut cache, 4,
            );
            assert_eq!((parallel.depth, parallel.value, parallel.best),
                (serial.depth, serial.value, serial.best));
        }
    }

    #[cfg(feature = "parallel-search")]
    #[test]
    fn parallel_matches_serial_on_five_position_corpus() {
        let mut stale = Board::initial(5);
        stale.since_capture = 48;
        let fixtures = [
            Board::initial(5),
            Board::try_parse("aooaa/booyo/oyooo/ooooo/xooox", Color::White, 0, 4).unwrap(),
            Board::try_parse("aooaa/booyo/oyooo/ooooo/xooox", Color::Black, 0, 4).unwrap(),
            Board::try_parse("oooaa/oyxyo/ooaoy/ooooo/ooaoo", Color::White, 0, 4).unwrap(),
            stale,
        ];
        let limits = Limits { time_budget: Duration::from_secs(5), max_depth: 5 };
        for (index, board) in fixtures.iter().enumerate() {
            let serial = best_move(board, FastMap::default(), &limits);
            let mut cache = SearchCache::new();
            let parallel = best_move_with_cache_threads(
                board, FastMap::default(), &limits, &mut cache, 4,
            );
            assert_eq!(
                (parallel.depth, parallel.value, parallel.best),
                (serial.depth, serial.value, serial.best),
                "fixture {index}"
            );
        }
    }

    #[cfg(feature = "parallel-search")]
    #[test]
    fn parallel_deadline_returns_legal_move_without_partial_depth() {
        let board = Board::initial(5);
        let limits = Limits { time_budget: Duration::ZERO, max_depth: 20 };
        let mut cache = SearchCache::new();
        let result = best_move_with_cache_threads(
            &board, FastMap::default(), &limits, &mut cache, 8,
        );
        assert!(result.best.is_some());
        assert!(legal_moves(&board).contains(&result.best.unwrap()));
        assert_eq!(result.depth, 0);
    }

    #[cfg(feature = "parallel-search")]
    #[test]
    fn parallel_active_workers_respect_deadline_overshoot_bound() {
        let board = Board::initial(5);
        let limits = Limits { time_budget: Duration::from_millis(10), max_depth: 60 };
        let mut cache = SearchCache::new();
        let result = best_move_with_cache_threads(
            &board, FastMap::default(), &limits, &mut cache, 4,
        );
        assert!(result.best.is_some());
        assert!(legal_moves(&board).contains(&result.best.unwrap()));
        assert!(result.elapsed < Duration::from_millis(250), "overshoot: {:?}", result.elapsed);
    }

    #[test]
    fn takes_the_immediate_winning_capture() {
        // White plus on C4 can capture the black piece sitting on black's own
        // goal (C5), leaving black with no pieces -> instant win.
        let b = Board::try_parse("ooaoo/ooxoo/ooooo/ooooo/ooooo", Color::White, 0, 4).unwrap();
        let r = best_move(
            &b,
            FastMap::default(),
            &Limits {
                time_budget: Duration::from_millis(200),
                max_depth: 8,
            },
        );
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
        let r = best_move(
            &b,
            FastMap::default(),
            &Limits {
                time_budget: Duration::from_millis(100),
                max_depth: 6,
            },
        );
        assert_eq!(r.best, Some(mv("A1", "C1", 5)));
    }

    #[test]
    fn repetition_history_forces_a_draw_score() {
        // A position already seen twice before: one more repeat should score
        // as a draw (0), not run away searching for a phantom advantage.
        let b = Board::initial(5);
        let mut history = FastMap::default();
        history.insert(repetition_key(&b), 2);
        let r = best_move(
            &b,
            history,
            &Limits {
                time_budget: Duration::from_millis(200),
                max_depth: 6,
            },
        );
        // The search still must return a legal move even though the root
        // itself is one repeat away from a draw.
        assert!(r.best.is_some());
        assert_eq!(r.value, 0);
    }

    #[test]
    fn stale_root_keeps_a_legal_fallback_with_draw_score() {
        let mut b = Board::initial(5);
        b.since_capture = crate::rules::STALENESS_DRAW;
        let r = best_move(
            &b,
            FastMap::default(),
            &Limits {
                time_budget: Duration::from_millis(50),
                max_depth: 4,
            },
        );
        assert!(r.best.is_some());
        assert!(legal_moves(&b).contains(&r.best.unwrap()));
        assert_eq!(r.value, 0);
    }

    #[test]
    fn stale_immobile_root_is_draw_not_loss() {
        let mut b = Board::try_parse("ooooo/ooooo/ooooo/ooooo/ooaoo", Color::White, 0, 4).unwrap();
        b.since_capture = crate::rules::STALENESS_DRAW;
        let r = best_move(
            &b,
            FastMap::default(),
            &Limits {
                time_budget: Duration::from_millis(50),
                max_depth: 4,
            },
        );
        assert!(r.best.is_none());
        assert_eq!(r.value, 0);
    }
}
