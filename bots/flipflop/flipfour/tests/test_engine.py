import sys
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path


MODULE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE_DIR))

from engine import (  # noqa: E402
    BLACK,
    BOARD_MASK,
    CROSS,
    D4_TRANSFORMS,
    DIAGONAL_DESTINATIONS,
    EMPTY_STATE,
    HAND,
    ORTHOGONAL_DESTINATIONS,
    PLUS,
    WHITE,
    WIN_MASKS,
    Action,
    State,
    apply_action,
    canonical_key,
    coordinate,
    legal_actions,
    parse_coordinate,
    parse_server_board,
    self_check,
    state_to_server_board,
    transform_action,
    transform_bits,
    transform_state,
    winner,
    winners,
)


def mask(*squares):
    result = 0
    for square in squares:
        result |= 1 << parse_coordinate(square)
    return result


def state_from(white=(), black=(), plus=(), turn=WHITE):
    return State(mask(*white), mask(*black), mask(*plus), turn)


class StateAndServerBoundaryTests(unittest.TestCase):
    def test_state_is_immutable_and_hand_counts_are_derived(self):
        state = state_from(white=("A1", "B1"), black=("E5",), plus=("A1", "E5"))
        self.assertEqual(2, state.in_hand(WHITE))
        self.assertEqual(3, state.in_hand(BLACK))
        with self.assertRaises(FrozenInstanceError):
            state.turn = BLACK

    def test_state_rejects_invalid_bitboards_and_piece_counts(self):
        invalid = (
            dict(white=-1),
            dict(black=1 << 25),
            dict(white=1, black=1),
            dict(plus=1),
            dict(white=mask("A1", "B1", "C1", "D1", "E1")),
            dict(turn="red"),
        )
        for kwargs in invalid:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                State(**kwargs)

    def test_all_coordinates_round_trip_with_a1_top_left(self):
        expected = [f"{file}{rank}" for rank in range(1, 6) for file in "ABCDE"]
        self.assertEqual(expected, [coordinate(index) for index in range(25)])
        for index, square in enumerate(expected):
            self.assertEqual(index, parse_coordinate(square))
        self.assertEqual(0, parse_coordinate("A1"))
        self.assertEqual(24, parse_coordinate("E5"))

    def test_coordinate_parser_rejects_non_server_forms(self):
        for value in ("", "a1", "A0", "A6", "F1", "AA1", "HAND", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_coordinate(value)

    def test_server_alphabet_parses_and_round_trips_every_piece_face(self):
        raw = "pcPCo/ooooo/ooooo/ooooo/ooooo"
        state = parse_server_board(raw, BLACK)
        self.assertEqual(mask("A1", "B1"), state.white)
        self.assertEqual(mask("C1", "D1"), state.black)
        self.assertEqual(mask("A1", "C1"), state.plus)
        self.assertEqual(BLACK, state.turn)
        self.assertEqual(raw, state_to_server_board(state))

    def test_documented_server_example_parses_exactly(self):
        raw = "ooooo/ooPoo/oocoo/oopoo/ooooo"
        state = parse_server_board(raw, WHITE)
        self.assertEqual(mask("C3", "C4"), state.white)
        self.assertEqual(mask("C2"), state.black)
        self.assertEqual(mask("C2", "C4"), state.plus)
        self.assertEqual(raw, state_to_server_board(state))

    def test_server_parser_rejects_shape_symbols_turn_and_too_many_pieces(self):
        cases = (
            ("oooo/ooooo/ooooo/ooooo/ooooo", WHITE),
            ("ooooo/ooooo/ooaoo/ooooo/ooooo", WHITE),
            ("ppppp/ooooo/ooooo/ooooo/ooooo", WHITE),
            ("ooooo/ooooo/ooooo/ooooo/ooooo", "red"),
        )
        for raw, turn in cases:
            with self.subTest(raw=raw, turn=turn), self.assertRaises(ValueError):
                parse_server_board(raw, turn)


class PlacementTests(unittest.TestCase):
    def test_empty_board_has_both_faces_on_every_square(self):
        actions = legal_actions(EMPTY_STATE)
        self.assertEqual(50, len(actions))
        self.assertEqual(50, len(set(actions)))
        for index in range(25):
            square = coordinate(index)
            self.assertIn(Action(HAND, square, PLUS), actions)
            self.assertIn(Action(HAND, square, CROSS), actions)

    def test_placement_retains_selected_face_and_does_not_flip(self):
        plus_state = apply_action(EMPTY_STATE, Action(HAND, "C3", PLUS))
        cross_state = apply_action(EMPTY_STATE, Action(HAND, "C3", CROSS))
        cell = mask("C3")
        self.assertEqual(cell, plus_state.white)
        self.assertEqual(cell, plus_state.plus)
        self.assertEqual(cell, cross_state.white)
        self.assertEqual(0, cross_state.plus)
        self.assertEqual(BLACK, plus_state.turn)

    def test_placement_requires_face_empty_destination_and_a_hand_piece(self):
        occupied = state_from(black=("C3",), turn=WHITE)
        with self.assertRaisesRegex(ValueError, "no captures"):
            apply_action(occupied, Action(HAND, "C3", PLUS))
        with self.assertRaisesRegex(ValueError, "requires side"):
            apply_action(EMPTY_STATE, Action(HAND, "A1"))

        all_deployed = state_from(white=("A1", "B2", "C4", "E5"))
        self.assertFalse(any(action.is_placement for action in legal_actions(all_deployed)))
        with self.assertRaisesRegex(ValueError, "no pieces left in hand"):
            apply_action(all_deployed, Action(HAND, "D3", PLUS))


class MovementTests(unittest.TestCase):
    def test_precomputed_plus_and_cross_destinations_are_exhaustive(self):
        for source in range(25):
            source_row, source_col = divmod(source, 5)
            expected_orthogonal = expected_diagonal = 0
            for target in range(25):
                if source == target:
                    continue
                target_row, target_col = divmod(target, 5)
                if source_row == target_row or source_col == target_col:
                    expected_orthogonal |= 1 << target
                if abs(source_row - target_row) == abs(source_col - target_col):
                    expected_diagonal |= 1 << target
            self.assertEqual(expected_orthogonal, ORTHOGONAL_DESTINATIONS[source])
            self.assertEqual(expected_diagonal, DIAGONAL_DESTINATIONS[source])

    def test_plus_moves_only_orthogonally_and_cross_only_diagonally(self):
        plus_state = state_from(white=("C3",), plus=("C3",))
        plus_moves = set(legal_actions(plus_state))
        self.assertIn(Action("C3", "C1"), plus_moves)
        self.assertIn(Action("C3", "E3"), plus_moves)
        self.assertNotIn(Action("C3", "D4"), plus_moves)

        cross_state = state_from(white=("C3",))
        cross_moves = set(legal_actions(cross_state))
        self.assertIn(Action("C3", "A1"), cross_moves)
        self.assertIn(Action("C3", "E5"), cross_moves)
        self.assertNotIn(Action("C3", "C1"), cross_moves)

    def test_pieces_jump_but_may_only_land_on_empty_cells(self):
        state = state_from(
            white=("A3",), black=("B3", "C3", "E3"), plus=("A3", "B3", "C3", "E3")
        )
        moves = set(legal_actions(state))
        self.assertIn(Action("A3", "D3"), moves)
        self.assertNotIn(Action("A3", "B3"), moves)
        self.assertNotIn(Action("A3", "C3"), moves)
        self.assertNotIn(Action("A3", "E3"), moves)
        with self.assertRaisesRegex(ValueError, "no captures"):
            apply_action(state, Action("A3", "E3"))

    def test_movement_flips_once_without_changing_other_pieces(self):
        plus_state = state_from(white=("A1", "E5"), plus=("A1", "E5"))
        moved_plus = apply_action(plus_state, Action("A1", "A5"))
        self.assertEqual(mask("A5", "E5"), moved_plus.white)
        self.assertEqual(mask("E5"), moved_plus.plus)

        cross_state = state_from(white=("A1", "E5"), plus=("E5",))
        moved_cross = apply_action(cross_state, Action("A1", "C3"))
        self.assertEqual(mask("C3", "E5"), moved_cross.white)
        self.assertEqual(mask("C3", "E5"), moved_cross.plus)

    def test_moving_before_all_pieces_are_deployed_is_legal(self):
        state = state_from(white=("C3",), black=("A1",), plus=("C3",), turn=WHITE)
        actions = set(legal_actions(state))
        self.assertIn(Action(HAND, "B2", PLUS), actions)
        self.assertIn(Action("C3", "C1"), actions)

    def test_movement_validates_owner_alignment_and_absent_side(self):
        state = state_from(white=("C3",), black=("A1",), plus=("C3",), turn=WHITE)
        invalid = (
            Action("A1", "A2"),
            Action("B2", "B3"),
            Action("C3", "D4"),
            Action("C3", "C4", PLUS),
        )
        for action in invalid:
            with self.subTest(action=action), self.assertRaises(ValueError):
                apply_action(state, action)

    def test_every_generated_action_applies_and_preserves_material(self):
        state = state_from(
            white=("A1", "C3"), black=("B2", "E5"), plus=("A1", "B2"), turn=WHITE
        )
        for action in legal_actions(state):
            with self.subTest(action=action):
                result = apply_action(state, action)
                expected_white = state.white.bit_count() + int(action.is_placement)
                self.assertEqual(expected_white, result.white.bit_count())
                self.assertEqual(state.black.bit_count(), result.black.bit_count())
                self.assertFalse(result.white & result.black)
                self.assertEqual(BLACK, result.turn)


class WinnerTests(unittest.TestCase):
    def test_there_are_exactly_28_unique_consecutive_four_cell_masks(self):
        self.assertEqual(28, len(WIN_MASKS))
        self.assertEqual(28, len(set(WIN_MASKS)))
        self.assertTrue(all(mask_value.bit_count() == 4 for mask_value in WIN_MASKS))

    def test_every_horizontal_vertical_and_diagonal_mask_wins(self):
        for winning_mask in WIN_MASKS:
            with self.subTest(mask=winning_mask):
                state = State(white=winning_mask, plus=winning_mask & 0b0101010101010101010101010)
                self.assertEqual(WHITE, winner(state))
                self.assertEqual(frozenset((WHITE,)), winners(state))
                self.assertEqual((), legal_actions(state))

    def test_faces_do_not_affect_win_and_three_pieces_do_not_win(self):
        four = state_from(white=("A1", "B1", "C1", "D1"), plus=("A1", "C1"))
        three = state_from(white=("A1", "B1", "C1"), plus=("A1", "C1"))
        self.assertEqual(WHITE, winner(four))
        self.assertIsNone(winner(three))

    def test_nonconsecutive_collinear_four_does_not_win(self):
        state = state_from(white=("A1", "B1", "D1", "E1"))
        self.assertIsNone(winner(state))

    def test_simultaneous_wins_are_reported_but_not_resolved_arbitrarily(self):
        state = state_from(
            white=("A1", "B1", "C1", "D1"), black=("A5", "B5", "C5", "D5")
        )
        self.assertEqual(frozenset((WHITE, BLACK)), winners(state))
        with self.assertRaisesRegex(ValueError, "simultaneous"):
            winner(state)


class SymmetryTests(unittest.TestCase):
    def test_d4_contains_eight_bijections_and_preserves_board_mask(self):
        self.assertEqual(8, len(D4_TRANSFORMS))
        self.assertEqual(8, len(set(D4_TRANSFORMS)))
        for transform, mapping in enumerate(D4_TRANSFORMS):
            with self.subTest(transform=transform):
                self.assertEqual(set(range(25)), set(mapping))
                self.assertEqual(BOARD_MASK, transform_bits(BOARD_MASK, transform))

    def test_symmetry_preserves_wins_faces_counts_and_canonical_key(self):
        state = state_from(
            white=("A1", "B1", "C1", "D1"), black=("A3", "C4"), plus=("A1", "C1", "A3")
        )
        expected_key = canonical_key(state)
        for transform in range(8):
            with self.subTest(transform=transform):
                transformed = transform_state(state, transform)
                self.assertEqual(WHITE, winner(transformed))
                self.assertEqual(state.white.bit_count(), transformed.white.bit_count())
                self.assertEqual(state.black.bit_count(), transformed.black.bit_count())
                self.assertEqual(state.plus.bit_count(), transformed.plus.bit_count())
                self.assertEqual(expected_key, canonical_key(transformed))

    def test_symmetry_maps_legal_actions_exactly(self):
        state = state_from(
            white=("A1", "C3"), black=("B2", "E5"), plus=("A1", "B2"), turn=WHITE
        )
        actions = set(legal_actions(state))
        for transform in range(8):
            with self.subTest(transform=transform):
                transformed_actions = set(legal_actions(transform_state(state, transform)))
                expected = {transform_action(action, transform) for action in actions}
                self.assertEqual(expected, transformed_actions)

    def test_all_winning_masks_remain_winning_masks_under_every_symmetry(self):
        win_set = set(WIN_MASKS)
        for transform in range(8):
            for winning_mask in WIN_MASKS:
                with self.subTest(transform=transform, mask=winning_mask):
                    self.assertIn(transform_bits(winning_mask, transform), win_set)

    def test_invalid_transform_indices_are_rejected(self):
        for transform in (-1, 8, True, 1.5):
            with self.subTest(transform=transform), self.assertRaises(ValueError):
                transform_bits(1, transform)
            with self.subTest(transform=transform), self.assertRaises(ValueError):
                transform_action(Action(HAND, "A1", PLUS), transform)


class SelfCheckTests(unittest.TestCase):
    def test_self_check(self):
        self.assertIsNone(self_check())


if __name__ == "__main__":
    unittest.main()
