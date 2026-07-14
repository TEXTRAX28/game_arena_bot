"""Immutable rules engine for GameArena FlipFour.

The engine uses three 25-bit bitboards. ``white`` and ``black`` identify piece
ownership; an occupied bit in ``plus`` is plus-side-up and an occupied bit not
in ``plus`` is cross-side-up. Hand counts are derived from occupancy, so hand
and board state cannot drift apart.

Server boundary
---------------
GameArena coordinates are preserved as uppercase ``A1`` through ``E5``, with
``A1`` at the top-left. The slash-separated board alphabet is interpreted as
``o`` empty, ``p`` white plus, ``c`` white cross, ``P`` black plus, and ``C``
black cross. The public docs explicitly show the first four encodings; ``C`` is
the case-consistent black-cross counterpart and is intentionally isolated in
``SERVER_CELLS`` pending confirmation from a live replay.

This module contains no FlipFlop goal, capture, or repetition rules.
"""

from __future__ import annotations

from dataclasses import dataclass


BOARD_SIZE = 5
CELL_COUNT = BOARD_SIZE * BOARD_SIZE
BOARD_MASK = (1 << CELL_COUNT) - 1
HAND = "HAND"
WHITE = "white"
BLACK = "black"
COLORS = frozenset((WHITE, BLACK))
PLUS = "+"
CROSS = "x"
FACES = (PLUS, CROSS)

# This is the only place where wire symbols are assigned semantic meaning.
SERVER_CELLS = {
    "o": None,
    "p": (WHITE, PLUS),
    "c": (WHITE, CROSS),
    "P": (BLACK, PLUS),
    "C": (BLACK, CROSS),
}
STATE_TO_SERVER_CELL = {
    None: "o",
    (WHITE, PLUS): "p",
    (WHITE, CROSS): "c",
    (BLACK, PLUS): "P",
    (BLACK, CROSS): "C",
}


def validate_color(color: str) -> str:
    """Validate an external colour value and return it unchanged."""
    if color not in COLORS:
        raise ValueError(f"unknown colour: {color!r}")
    return color


def other(color: str) -> str:
    """Return the opposing colour."""
    validate_color(color)
    return BLACK if color == WHITE else WHITE


def bit(index: int) -> int:
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < CELL_COUNT:
        raise ValueError(f"cell index must be in 0..{CELL_COUNT - 1}, got {index!r}")
    return 1 << index


def coordinate(index: int) -> str:
    """Convert a bit index to the server coordinate, with top-left ``A1``."""
    bit(index)  # boundary validation
    row, col = divmod(index, BOARD_SIZE)
    return f"{chr(ord('A') + col)}{row + 1}"


def parse_coordinate(value: str) -> int:
    """Parse one exact GameArena coordinate (uppercase ``A1`` .. ``E5``)."""
    if (
        not isinstance(value, str)
        or len(value) != 2
        or value[0] not in "ABCDE"
        or value[1] not in "12345"
    ):
        raise ValueError(f"invalid FlipFour coordinate: {value!r}")
    return (int(value[1]) - 1) * BOARD_SIZE + (ord(value[0]) - ord("A"))


@dataclass(frozen=True, slots=True)
class Action:
    """A server-shaped placement or board movement.

    Placements are ``Action("HAND", destination, "+" | "x")``. Movements
    preserve their original server coordinates and have ``side=None``.
    """

    from_pos: str
    to_pos: str
    side: str | None = None

    @property
    def is_placement(self) -> bool:
        return self.from_pos == HAND


@dataclass(frozen=True, slots=True)
class State:
    """Validated immutable FlipFour position."""

    white: int = 0
    black: int = 0
    plus: int = 0
    turn: str = WHITE

    def __post_init__(self) -> None:
        for name, value in (("white", self.white), ("black", self.black), ("plus", self.plus)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} bitboard must be a non-negative integer")
            if value & ~BOARD_MASK:
                raise ValueError(f"{name} bitboard contains bits outside the 5x5 board")
        validate_color(self.turn)
        if self.white & self.black:
            raise ValueError("white and black occupancy overlap")
        if self.plus & ~self.occupied:
            raise ValueError("plus contains an unoccupied square")
        if self.white.bit_count() > 4 or self.black.bit_count() > 4:
            raise ValueError("each player owns at most four board pieces")

    @property
    def occupied(self) -> int:
        return self.white | self.black

    @property
    def empty(self) -> int:
        return BOARD_MASK ^ self.occupied

    def pieces(self, color: str) -> int:
        validate_color(color)
        return self.white if color == WHITE else self.black

    def in_hand(self, color: str) -> int:
        """Return the derived number of undeployed pieces for ``color``."""
        return 4 - self.pieces(color).bit_count()


EMPTY_STATE = State()


def _mask_for_cells(cells) -> int:
    result = 0
    for col, row in cells:
        result |= 1 << (row * BOARD_SIZE + col)
    return result


def _winning_masks() -> tuple[int, ...]:
    masks = []
    for row in range(BOARD_SIZE):
        for start_col in range(BOARD_SIZE - 3):
            masks.append(_mask_for_cells((start_col + step, row) for step in range(4)))
    for col in range(BOARD_SIZE):
        for start_row in range(BOARD_SIZE - 3):
            masks.append(_mask_for_cells((col, start_row + step) for step in range(4)))
    for start_row in range(BOARD_SIZE - 3):
        for start_col in range(BOARD_SIZE - 3):
            masks.append(_mask_for_cells((start_col + step, start_row + step) for step in range(4)))
        for start_col in range(3, BOARD_SIZE):
            masks.append(_mask_for_cells((start_col - step, start_row + step) for step in range(4)))
    return tuple(masks)


WIN_MASKS = _winning_masks()


def _destination_masks(diagonal: bool) -> tuple[int, ...]:
    masks = []
    for source in range(CELL_COUNT):
        row, col = divmod(source, BOARD_SIZE)
        cells = []
        for target in range(CELL_COUNT):
            target_row, target_col = divmod(target, BOARD_SIZE)
            if source == target:
                continue
            row_distance = abs(target_row - row)
            col_distance = abs(target_col - col)
            aligned = row_distance == col_distance if diagonal else (row_distance == 0 or col_distance == 0)
            if aligned:
                cells.append((target_col, target_row))
        masks.append(_mask_for_cells(cells))
    return tuple(masks)


ORTHOGONAL_DESTINATIONS = _destination_masks(diagonal=False)
DIAGONAL_DESTINATIONS = _destination_masks(diagonal=True)


def _transform_mapping(kind: int) -> tuple[int, ...]:
    """Return old-index -> new-index mapping for one of the eight D4 maps."""
    if not 0 <= kind < 8:
        raise ValueError(f"transform index must be in 0..7, got {kind!r}")
    mapping = []
    for old in range(CELL_COUNT):
        row, col = divmod(old, BOARD_SIZE)
        if kind >= 4:  # reflect left/right, then rotate
            col = BOARD_SIZE - 1 - col
        for _ in range(kind % 4):
            row, col = col, BOARD_SIZE - 1 - row
        mapping.append(row * BOARD_SIZE + col)
    return tuple(mapping)


D4_TRANSFORMS = tuple(_transform_mapping(kind) for kind in range(8))


def transform_bits(mask: int, transform: int) -> int:
    """Apply one precomputed D4 transform to a validated 25-bit mask."""
    if isinstance(mask, bool) or not isinstance(mask, int) or mask < 0 or mask & ~BOARD_MASK:
        raise ValueError("mask must be a non-negative 25-bit bitboard")
    if isinstance(transform, bool) or not isinstance(transform, int) or not 0 <= transform < 8:
        raise ValueError(f"transform index must be in 0..7, got {transform!r}")
    mapping = D4_TRANSFORMS[transform]
    result = 0
    remaining = mask
    while remaining:
        least = remaining & -remaining
        old = least.bit_length() - 1
        result |= 1 << mapping[old]
        remaining ^= least
    return result


def transform_state(state: State, transform: int) -> State:
    return State(
        transform_bits(state.white, transform),
        transform_bits(state.black, transform),
        transform_bits(state.plus, transform),
        state.turn,
    )


def transform_action(action: Action, transform: int) -> Action:
    """Transform board coordinates while retaining placement face and ``HAND``."""
    if isinstance(transform, bool) or not isinstance(transform, int) or not 0 <= transform < 8:
        raise ValueError(f"transform index must be in 0..7, got {transform!r}")
    destination = coordinate(D4_TRANSFORMS[transform][parse_coordinate(action.to_pos)])
    if action.is_placement:
        return Action(HAND, destination, action.side)
    source = coordinate(D4_TRANSFORMS[transform][parse_coordinate(action.from_pos)])
    return Action(source, destination, action.side)


def canonical_key(state: State) -> tuple[int, int, int, str]:
    """Return the lexicographically smallest symmetry-equivalent state key."""
    return min(
        (
            transform_bits(state.white, transform),
            transform_bits(state.black, transform),
            transform_bits(state.plus, transform),
            state.turn,
        )
        for transform in range(8)
    )


def parse_server_board(board: str, turn: str) -> State:
    """Parse and validate the exact GameArena 5x5 board boundary."""
    if not isinstance(board, str) or not board:
        raise ValueError("board must be a non-empty slash-separated string")
    rows = board.split("/")
    if len(rows) != BOARD_SIZE or any(len(row) != BOARD_SIZE for row in rows):
        raise ValueError("FlipFour board must contain exactly five rows of five cells")
    unknown = set("".join(rows)) - SERVER_CELLS.keys()
    if unknown:
        raise ValueError(f"board contains unknown server symbols: {sorted(unknown)!r}")

    white = black = plus = 0
    for index, symbol in enumerate("".join(rows)):
        cell = SERVER_CELLS[symbol]
        if cell is None:
            continue
        color, face = cell
        cell_bit = 1 << index
        if color == WHITE:
            white |= cell_bit
        else:
            black |= cell_bit
        if face == PLUS:
            plus |= cell_bit
    return State(white, black, plus, turn)


def state_to_server_board(state: State) -> str:
    """Serialize a validated state using the GameArena board alphabet."""
    cells = []
    for index in range(CELL_COUNT):
        cell_bit = 1 << index
        if not state.occupied & cell_bit:
            cells.append(STATE_TO_SERVER_CELL[None])
            continue
        color = WHITE if state.white & cell_bit else BLACK
        face = PLUS if state.plus & cell_bit else CROSS
        cells.append(STATE_TO_SERVER_CELL[(color, face)])
    return "/".join(
        "".join(cells[start : start + BOARD_SIZE])
        for start in range(0, CELL_COUNT, BOARD_SIZE)
    )


def winners(state: State) -> frozenset[str]:
    """Return colours whose four pieces occupy a consecutive winning segment."""
    result = set()
    for color in (WHITE, BLACK):
        pieces = state.pieces(color)
        if pieces.bit_count() == 4 and any(pieces & mask == mask for mask in WIN_MASKS):
            result.add(color)
    return frozenset(result)


def winner(state: State) -> str | None:
    """Return the unique winner, rejecting an unreachable double-win state."""
    found = winners(state)
    if len(found) > 1:
        raise ValueError("position contains simultaneous white and black wins")
    return next(iter(found), None)


def _indices(mask: int):
    while mask:
        least = mask & -mask
        yield least.bit_length() - 1
        mask ^= least


def legal_actions(state: State) -> tuple[Action, ...]:
    """Generate all local rule-legal placements and jumping movements."""
    if winners(state):
        return ()

    actions = []
    if state.in_hand(state.turn):
        for target in _indices(state.empty):
            target_coordinate = coordinate(target)
            for face in FACES:
                actions.append(Action(HAND, target_coordinate, face))

    own = state.pieces(state.turn)
    for source in _indices(own):
        destinations = (
            ORTHOGONAL_DESTINATIONS[source]
            if state.plus & (1 << source)
            else DIAGONAL_DESTINATIONS[source]
        ) & state.empty
        for target in _indices(destinations):
            actions.append(Action(coordinate(source), coordinate(target)))
    return tuple(actions)


def apply_action(state: State, action: Action) -> State:
    """Validate and immutably apply one action, flipping only moved pieces."""
    if not isinstance(action, Action):
        raise ValueError("action must be an Action")
    if winners(state):
        raise ValueError("cannot act after the game has been won")

    target = parse_coordinate(action.to_pos)
    target_bit = 1 << target
    if state.occupied & target_bit:
        raise ValueError(f"destination {action.to_pos} is occupied; FlipFour has no captures")

    mover = state.turn
    white, black, plus = state.white, state.black, state.plus
    if action.is_placement:
        if action.side not in FACES:
            raise ValueError("HAND placement requires side '+' or 'x'")
        if not state.in_hand(mover):
            raise ValueError(f"{mover} has no pieces left in hand")
        if mover == WHITE:
            white |= target_bit
        else:
            black |= target_bit
        if action.side == PLUS:
            plus |= target_bit
        return State(white, black, plus, other(mover))

    if action.side is not None:
        raise ValueError("board movement must not include a placement side")
    source = parse_coordinate(action.from_pos)
    source_bit = 1 << source
    if not state.pieces(mover) & source_bit:
        raise ValueError(f"{action.from_pos} does not contain a {mover} piece")
    destinations = (
        ORTHOGONAL_DESTINATIONS[source]
        if state.plus & source_bit
        else DIAGONAL_DESTINATIONS[source]
    )
    if not destinations & target_bit:
        face = "plus" if state.plus & source_bit else "cross"
        raise ValueError(f"{face} piece cannot move {action.from_pos}->{action.to_pos}")

    if mover == WHITE:
        white = (white ^ source_bit) | target_bit
    else:
        black = (black ^ source_bit) | target_bit
    plus &= ~source_bit
    if not state.plus & source_bit:  # cross moves and becomes plus
        plus |= target_bit
    # A plus mover becomes cross, so target remains clear in plus.
    return State(white, black, plus, other(mover))


def self_check() -> None:
    """Cheap import-independent sanity checks for precomputed rule tables."""
    assert len(WIN_MASKS) == 28
    assert len(set(WIN_MASKS)) == 28
    assert all(mask.bit_count() == 4 for mask in WIN_MASKS)
    assert len(D4_TRANSFORMS) == 8
    assert len(set(D4_TRANSFORMS)) == 8
    assert all(set(mapping) == set(range(CELL_COUNT)) for mapping in D4_TRANSFORMS)
    assert len(legal_actions(EMPTY_STATE)) == 50
    assert parse_server_board(state_to_server_board(EMPTY_STATE), WHITE) == EMPTY_STATE


if __name__ == "__main__":
    self_check()
    print("engine.py self-check: all assertions passed")
