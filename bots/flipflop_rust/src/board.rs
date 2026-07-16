//! Board representation for FlipFlop (3x3 and 5x5), mirroring the Python
//! reference engine's rules and wire format exactly.
//!
//! Wire format: N rows of N cells, joined by '/', row-major, row 0 = top.
//! Cell chars: 'o' empty, 'a' black plus, 'b' black cross, 'x' white plus,
//! 'y' white cross. "Plus" mode slides orthogonally (like a rook); "cross"
//! mode slides diagonally (like a bishop). Every move flips the mover's mode.

pub type Bitboard = u32;

#[derive(Clone, Copy, PartialEq, Eq, Debug, Hash)]
pub enum Color {
    White,
    Black,
}

impl Color {
    #[inline]
    pub fn opponent(self) -> Color {
        match self {
            Color::White => Color::Black,
            Color::Black => Color::White,
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Debug, Hash)]
pub enum Side {
    Plus,
    Cross,
}

impl Side {
    #[inline]
    pub fn flipped(self) -> Side {
        match self {
            Side::Plus => Side::Cross,
            Side::Cross => Side::Plus,
        }
    }
}

#[derive(Clone, Copy, Default, PartialEq, Eq, Debug, Hash)]
pub struct Move {
    pub from: u8,
    pub to: u8,
}

/// Maximum legal moves in a valid FlipFlop position. Each player starts with
/// at most five pieces and never gains one; on 5x5 a piece has at most eight
/// ray destinations (four directions, at most four squares each). 3x3 is
/// smaller, so `5 * 8` is a conservative bound for both supported boards.
pub const MAX_LEGAL_MOVES: usize = 40;

/// Allocation-free move buffer used at every search node.
///
/// The initialized array keeps this type entirely safe: no `unsafe` or
/// `MaybeUninit` is needed, while only the `len` prefix is observable.
#[derive(Clone, Debug)]
pub struct MoveList {
    moves: [Move; MAX_LEGAL_MOVES],
    len: usize,
}

impl MoveList {
    #[inline]
    pub fn new() -> Self {
        Self {
            moves: [Move::default(); MAX_LEGAL_MOVES],
            len: 0,
        }
    }

    #[inline]
    pub fn push(&mut self, m: Move) {
        debug_assert!(
            self.len < MAX_LEGAL_MOVES,
            "legal move capacity exceeded; board violates the five-piece invariant"
        );
        self.moves[self.len] = m;
        self.len += 1;
    }
}

impl Default for MoveList {
    fn default() -> Self {
        Self::new()
    }
}

impl std::ops::Deref for MoveList {
    type Target = [Move];

    #[inline]
    fn deref(&self) -> &Self::Target {
        &self.moves[..self.len]
    }
}

impl std::ops::DerefMut for MoveList {
    #[inline]
    fn deref_mut(&mut self) -> &mut Self::Target {
        &mut self.moves[..self.len]
    }
}

impl IntoIterator for MoveList {
    type Item = Move;
    type IntoIter = std::iter::Take<std::array::IntoIter<Move, MAX_LEGAL_MOVES>>;

    #[inline]
    fn into_iter(self) -> Self::IntoIter {
        self.moves.into_iter().take(self.len)
    }
}

impl Move {
    pub fn new(from: u8, to: u8) -> Move {
        Move { from, to }
    }
}

/// A board position. `n` is 3 or 5. Squares are indexed `row * n + col`
/// with row 0 the top row, matching the server's wire row order.
#[derive(Clone, Copy, PartialEq, Eq, Debug, Hash)]
pub struct Board {
    pub n: u8,
    pub wr: Bitboard,
    pub wb: Bitboard,
    pub br: Bitboard,
    pub bb: Bitboard,
    pub turn: Color,
    /// Row (0-indexed, top-down) holding black's own back rank -- the square
    /// black defends and white attacks sits at the centre column of this row.
    pub black_home_row: u8,
    /// Row (0-indexed, top-down) holding white's own back rank.
    pub white_home_row: u8,
    /// Plies since the last capture (staleness draw at 50, matching the
    /// server's `GAME_STALENESS_FLIPFLOP_5X5` rule).
    pub since_capture: u16,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum WireError {
    BadRowCount,
    BadLength,
    BadCell,
    /// A player starts with exactly `n` pieces and captures can only reduce
    /// that count. Rejecting impossible material at the protocol boundary
    /// preserves the fixed-capacity move-list invariant.
    TooManyPieces(Color),
}

impl Board {
    #[inline]
    pub fn sq_count(&self) -> usize {
        self.n as usize * self.n as usize
    }

    #[inline]
    pub fn occupied(&self) -> Bitboard {
        self.wr | self.wb | self.br | self.bb
    }

    #[inline]
    pub fn white(&self) -> Bitboard {
        self.wr | self.wb
    }

    #[inline]
    pub fn black(&self) -> Bitboard {
        self.br | self.bb
    }

    #[inline]
    pub fn color_bb(&self, c: Color) -> Bitboard {
        match c {
            Color::White => self.white(),
            Color::Black => self.black(),
        }
    }

    #[inline]
    pub fn piece_at(&self, sq: u8) -> Option<(Color, Side)> {
        let bit = 1u32 << sq;
        if self.wr & bit != 0 {
            Some((Color::White, Side::Plus))
        } else if self.wb & bit != 0 {
            Some((Color::White, Side::Cross))
        } else if self.br & bit != 0 {
            Some((Color::Black, Side::Plus))
        } else if self.bb & bit != 0 {
            Some((Color::Black, Side::Cross))
        } else {
            None
        }
    }

    /// The square this colour defends (its own back rank's centre column).
    /// The opponent wins by landing a surviving piece here.
    #[inline]
    pub fn own_goal(&self, color: Color) -> u8 {
        let n = self.n;
        let row = match color {
            Color::Black => self.black_home_row,
            Color::White => self.white_home_row,
        };
        row * n + (n - 1) / 2
    }

    #[inline]
    pub fn is_goal(&self, sq: u8) -> bool {
        sq == self.own_goal(Color::White) || sq == self.own_goal(Color::Black)
    }

    /// Starting position: each side's back rank is fully occupied by plus
    /// (rook-mode) pieces; black on row 0 (top), white on row `n - 1`.
    pub fn initial(n: u8) -> Board {
        let sq = n as u32 * n as u32;
        let row_mask = (1u32 << n) - 1; // low n bits set
        let black_row: Bitboard = row_mask; // row 0 occupies the low n bits
        let white_row: Bitboard = row_mask << (sq - n as u32);
        Board {
            n,
            wr: white_row,
            wb: 0,
            br: black_row,
            bb: 0,
            turn: Color::White,
            black_home_row: 0,
            white_home_row: n - 1,
            since_capture: 0,
        }
    }

    /// Parse the server's slash-separated board string (row-major, top row
    /// first). Turn and home rows are supplied separately by the caller,
    /// matching the SDK, which reports them out of band from the board.
    pub fn try_parse(
        wire: &str,
        turn: Color,
        black_home_row: u8,
        white_home_row: u8,
    ) -> Result<Board, WireError> {
        let rows: Vec<&str> = wire.split('/').collect();
        let n = rows.len();
        if !(n == 3 || n == 5) {
            return Err(WireError::BadRowCount);
        }
        let mut b = Board {
            n: n as u8,
            wr: 0,
            wb: 0,
            br: 0,
            bb: 0,
            turn,
            black_home_row,
            white_home_row,
            since_capture: 0,
        };
        for (r, row) in rows.iter().enumerate() {
            let chars: Vec<char> = row.chars().collect();
            if chars.len() != n {
                return Err(WireError::BadLength);
            }
            for (c, ch) in chars.iter().enumerate() {
                let sq = (r * n + c) as u8;
                let bit = 1u32 << sq;
                match ch {
                    'o' => {}
                    'a' => b.br |= bit,
                    'b' => b.bb |= bit,
                    'x' => b.wr |= bit,
                    'y' => b.wb |= bit,
                    _ => return Err(WireError::BadCell),
                }
            }
        }
        if b.white().count_ones() > b.n as u32 {
            return Err(WireError::TooManyPieces(Color::White));
        }
        if b.black().count_ones() > b.n as u32 {
            return Err(WireError::TooManyPieces(Color::Black));
        }
        Ok(b)
    }

    /// Encode back to the server wire format (board only; turn is reported
    /// separately, matching how the SDK exposes it).
    pub fn to_wire(&self) -> String {
        let n = self.n as usize;
        let mut s = String::with_capacity(n * n + n);
        for r in 0..n {
            for c in 0..n {
                let sq = (r * n + c) as u8;
                let ch = match self.piece_at(sq) {
                    None => 'o',
                    Some((Color::Black, Side::Plus)) => 'a',
                    Some((Color::Black, Side::Cross)) => 'b',
                    Some((Color::White, Side::Plus)) => 'x',
                    Some((Color::White, Side::Cross)) => 'y',
                };
                s.push(ch);
            }
            if r < n - 1 {
                s.push('/');
            }
        }
        s
    }

    /// Apply a pseudo-legal move: the mover flips mode, and any occupant of
    /// the destination (only ever an enemy on a goal square, if the move came
    /// from `legal_moves`) is captured. Panics if `from` is empty -- callers
    /// only ever apply moves drawn from `legal_moves`.
    pub fn make(&self, m: Move) -> Board {
        let from_bit = 1u32 << m.from;
        let to_bit = 1u32 << m.to;
        let mut nb = *self;

        if self.occupied() & to_bit != 0 {
            nb.wr &= !to_bit;
            nb.wb &= !to_bit;
            nb.br &= !to_bit;
            nb.bb &= !to_bit;
            nb.since_capture = 0;
        } else {
            nb.since_capture = self.since_capture.saturating_add(1);
        }

        if self.wr & from_bit != 0 {
            nb.wr &= !from_bit;
            nb.wb |= to_bit;
        } else if self.wb & from_bit != 0 {
            nb.wb &= !from_bit;
            nb.wr |= to_bit;
        } else if self.br & from_bit != 0 {
            nb.br &= !from_bit;
            nb.bb |= to_bit;
        } else if self.bb & from_bit != 0 {
            nb.bb &= !from_bit;
            nb.br |= to_bit;
        } else {
            panic!("make: no piece at `from` square");
        }
        nb.turn = self.turn.opponent();
        nb
    }

    /// Fast path for a move emitted by `legal_moves`. Such a move always
    /// belongs to `turn`, so the other colour's two bitboards need not be
    /// tested to discover the mover and only enemy destination bits can be
    /// captured.
    #[inline]
    pub(crate) fn make_generated(&self, m: Move) -> Board {
        let from_bit = 1u32 << m.from;
        let to_bit = 1u32 << m.to;
        let mut nb = *self;

        match self.turn {
            Color::White if self.wr & from_bit != 0 => {
                nb.wr &= !from_bit;
                nb.wb |= to_bit;
            }
            Color::White => {
                debug_assert!(self.wb & from_bit != 0);
                nb.wb &= !from_bit;
                nb.wr |= to_bit;
            }
            Color::Black if self.br & from_bit != 0 => {
                nb.br &= !from_bit;
                nb.bb |= to_bit;
            }
            Color::Black => {
                debug_assert!(self.bb & from_bit != 0);
                nb.bb &= !from_bit;
                nb.br |= to_bit;
            }
        }

        if self.occupied() & to_bit != 0 {
            match self.turn {
                Color::White => {
                    nb.br &= !to_bit;
                    nb.bb &= !to_bit;
                }
                Color::Black => {
                    nb.wr &= !to_bit;
                    nb.wb &= !to_bit;
                }
            }
            nb.since_capture = 0;
        } else {
            nb.since_capture = self.since_capture.saturating_add(1);
        }
        nb.turn = self.turn.opponent();
        nb
    }
}

/// Square index -> wire-style label (e.g. "C5"), for logging/diagnostics.
pub fn pos_to_str(sq: u8, n: u8) -> String {
    let row = sq / n;
    let col = sq % n;
    let col_char = (b'A' + col) as char;
    let rank = n - row;
    format!("{col_char}{rank}")
}

/// Label string -> square index, for logging/diagnostics and tests.
pub fn str_to_pos(s: &str, n: u8) -> Option<u8> {
    let bytes = s.as_bytes();
    if bytes.len() != 2 {
        return None;
    }
    let col = (bytes[0].to_ascii_uppercase() as i32) - (b'A' as i32);
    let rank = (bytes[1] as i32) - (b'0' as i32);
    if !(1..=n as i32).contains(&rank) || !(0..n as i32).contains(&col) {
        return None;
    }
    let row = n as i32 - rank;
    Some((row * n as i32 + col) as u8)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn initial_position_wire_roundtrip_5x5() {
        let b = Board::initial(5);
        assert_eq!(b.to_wire(), "aaaaa/ooooo/ooooo/ooooo/xxxxx");
        let reparsed = Board::try_parse(&b.to_wire(), Color::White, 0, 4).unwrap();
        assert_eq!(reparsed, b);
    }

    #[test]
    fn initial_position_wire_roundtrip_3x3() {
        let b = Board::initial(3);
        assert_eq!(b.to_wire(), "aaa/ooo/xxx");
        let reparsed = Board::try_parse(&b.to_wire(), Color::White, 0, 2).unwrap();
        assert_eq!(reparsed, b);
    }

    #[test]
    fn parser_rejects_impossible_material_before_move_generation() {
        // This formerly reached MoveList::push with more pieces than a real
        // game can contain and could panic instead of returning a protocol
        // error.
        assert_eq!(
            Board::try_parse("xxxxx/xxxxx/ooooo/ooooo/ooooo", Color::White, 0, 4),
            Err(WireError::TooManyPieces(Color::White))
        );
        assert_eq!(
            Board::try_parse("aaaaa/aoooo/ooooo/ooooo/xxxxx", Color::Black, 0, 4),
            Err(WireError::TooManyPieces(Color::Black))
        );
    }

    #[test]
    fn parser_accepts_material_at_the_board_size_boundary() {
        assert!(Board::try_parse("aaaaa/ooooo/ooooo/ooooo/xxxxx", Color::White, 0, 4).is_ok());
        assert!(Board::try_parse("aaa/ooo/xxx", Color::Black, 0, 2).is_ok());
    }

    #[test]
    fn goal_squares_are_back_rank_centres() {
        let b = Board::initial(5);
        assert_eq!(pos_to_str(b.own_goal(Color::Black), 5), "C5");
        assert_eq!(pos_to_str(b.own_goal(Color::White), 5), "C1");
    }

    #[test]
    fn pos_str_roundtrip() {
        for n in [3u8, 5u8] {
            for row in 0..n {
                for col in 0..n {
                    let sq = row * n + col;
                    let label = pos_to_str(sq, n);
                    assert_eq!(str_to_pos(&label, n), Some(sq));
                }
            }
        }
    }

    #[test]
    fn corner_labels_5x5() {
        assert_eq!(pos_to_str(0, 5), "A5"); // top-left
        assert_eq!(pos_to_str(4, 5), "E5"); // top-right
        assert_eq!(pos_to_str(20, 5), "A1"); // bottom-left
        assert_eq!(pos_to_str(24, 5), "E1"); // bottom-right
    }

    #[test]
    fn making_a_move_flips_the_piece_and_turn() {
        let b = Board::initial(5);
        let from = str_to_pos("A1", 5).unwrap();
        let to = str_to_pos("A2", 5).unwrap();
        let nb = b.make(Move::new(from, to));
        assert_eq!(nb.piece_at(to), Some((Color::White, Side::Cross)));
        assert_eq!(nb.piece_at(from), None);
        assert_eq!(nb.turn, Color::Black);
        assert_eq!(nb.since_capture, 1);
    }

    #[test]
    fn capture_resets_staleness_counter() {
        // White plus on C4 (idx 17) about to capture on C5 (black's goal).
        let b = Board::try_parse("ooaoo/ooxoo/ooooo/ooooo/ooooo", Color::White, 0, 4).unwrap();
        let from = str_to_pos("C4", 5).unwrap();
        let to = str_to_pos("C5", 5).unwrap();
        let nb = b.make(Move::new(from, to));
        assert_eq!(nb.since_capture, 0);
        assert_eq!(nb.piece_at(to), Some((Color::White, Side::Cross)));
    }
}
