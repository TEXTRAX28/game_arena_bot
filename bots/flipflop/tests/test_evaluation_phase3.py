from dataclasses import FrozenInstanceError, replace
import sys
import unittest
from pathlib import Path


MODULE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE_DIR))

from engine import (  # noqa: E402
    DEFAULT_HOME_ROW,
    EMPTY,
    Move,
    SETUP,
    apply_generated_move,
    idx,
    legal_moves,
    parse_board,
    parse_label,
)
from search import (  # noqa: E402
    EVAL_WEIGHTS,
    HEURISTIC_LIMIT,
    WIN,
    EvalFeatures,
    best_move,
    evaluate_features,
    heuristic,
    is_useful_post_flip_ready,
    ordered_moves,
    score_feature_difference,
)


def position(*placements, n=5):
    board = [EMPTY] * (n * n)
    for square, piece in placements:
        board[idx(*parse_label(square, n), n)] = piece
    return tuple(board)


class EvaluationFeatureTests(unittest.TestCase):
    def readiness_pair(self, face):
        return position(
            ("D3", face),
            ("C1", "x"),
            ("A1", "x"),
            ("C2", "x"),
            ("A2", "x"),
        )

    def test_features_are_immutable_and_useful_face_readiness_scores(self):
        ready_board = self.readiness_pair("a")
        wrong_face_board = self.readiness_pair("b")
        ready = evaluate_features(ready_board, 5, "black", DEFAULT_HOME_ROW)
        wrong = evaluate_features(
            wrong_face_board, 5, "black", DEFAULT_HOME_ROW
        )

        self.assertIsInstance(ready, EvalFeatures)
        self.assertEqual(1, ready.post_flip_ready_pieces)
        self.assertEqual(0, wrong.post_flip_ready_pieces)
        for field in (
            "goal_attacks",
            "goal_defenses",
            "movable_pieces",
            "capped_destinations",
            "material",
        ):
            self.assertEqual(getattr(ready, field), getattr(wrong, field))
        self.assertEqual(
            EVAL_WEIGHTS.post_flip_ready_pieces,
            heuristic(ready_board, 5, "black", DEFAULT_HOME_ROW)
            - heuristic(wrong_face_board, 5, "black", DEFAULT_HOME_ROW),
        )
        with self.assertRaises(FrozenInstanceError):
            ready.material = 99

    def test_post_flip_readiness_respects_goal_occupancy_after_move(self):
        move = Move("D3", "E3")
        empty_goal = position(("D3", "a"))
        enemy_goal = position(("D3", "a"), ("C1", "x"))
        friendly_goal = position(("D3", "a"), ("C1", "a"))
        for board in (empty_goal, enemy_goal, friendly_goal):
            self.assertIn(move, legal_moves(board, 5, "black"))

        self.assertTrue(
            is_useful_post_flip_ready(
                empty_goal, 5, move, "black", DEFAULT_HOME_ROW
            )
        )
        self.assertTrue(
            is_useful_post_flip_ready(
                enemy_goal, 5, move, "black", DEFAULT_HOME_ROW
            )
        )
        self.assertFalse(
            is_useful_post_flip_ready(
                friendly_goal, 5, move, "black", DEFAULT_HOME_ROW
            )
        )

        immediate_goal = position(("C3", "a"))
        self.assertFalse(
            is_useful_post_flip_ready(
                immediate_goal,
                5,
                Move("C3", "C1"),
                "black",
                DEFAULT_HOME_ROW,
            ),
            "an immediate goal entry belongs to goal_attacks, not readiness",
        )

    def test_redundant_raw_destinations_do_not_beat_forcing_goal_access(self):
        forcing = position(
            ("C2", "a"),
            ("C1", "x"),
            ("B2", "x"),
            ("D2", "x"),
            ("C3", "x"),
        )
        redundant = position(
            ("A3", "a"),
            ("C1", "x"),
            ("D5", "x"),
            ("E5", "x"),
            ("D4", "x"),
        )
        forcing_moves = legal_moves(forcing, 5, "black")
        redundant_moves = legal_moves(redundant, 5, "black")
        forcing_features = evaluate_features(
            forcing, 5, "black", DEFAULT_HOME_ROW, moves=forcing_moves
        )
        redundant_features = evaluate_features(
            redundant, 5, "black", DEFAULT_HOME_ROW, moves=redundant_moves
        )

        self.assertLess(len(forcing_moves), len(redundant_moves))
        self.assertEqual(1, forcing_features.goal_attacks)
        self.assertEqual(0, redundant_features.goal_attacks)
        self.assertGreater(
            score_feature_difference(forcing_features, redundant_features), 0
        )

    def test_same_root_depth_one_prefers_meaningful_over_more_raw_mobility(self):
        board, n = parse_board("xaooo/aoooo/oayoo/ooooo/oooyo")
        meaningful = Move("B3", "A3")
        redundant = Move("B3", "B1")
        root_moves = legal_moves(board, n, "black")
        self.assertIn(meaningful, root_moves)
        self.assertIn(redundant, root_moves)

        meaningful_child = apply_generated_move(board, n, meaningful)
        redundant_child = apply_generated_move(board, n, redundant)
        meaningful_raw = len(legal_moves(meaningful_child, n, "black"))
        redundant_raw = len(legal_moves(redundant_child, n, "black"))
        meaningful_features = evaluate_features(
            meaningful_child, n, "black", DEFAULT_HOME_ROW
        )
        redundant_features = evaluate_features(
            redundant_child, n, "black", DEFAULT_HOME_ROW
        )
        meaningful_score = -heuristic(
            meaningful_child, n, "white", DEFAULT_HOME_ROW
        )
        redundant_score = -heuristic(
            redundant_child, n, "white", DEFAULT_HOME_ROW
        )

        self.assertGreater(redundant_raw, meaningful_raw)
        self.assertGreater(
            meaningful_features.goal_attacks,
            redundant_features.goal_attacks,
        )
        self.assertGreater(meaningful_score, redundant_score)

        without_goal_attack = replace(EVAL_WEIGHTS, goal_attacks=0)
        meaningful_without_attack = -heuristic(
            meaningful_child,
            n,
            "white",
            DEFAULT_HOME_ROW,
            weights=without_goal_attack,
        )
        redundant_without_attack = -heuristic(
            redundant_child,
            n,
            "white",
            DEFAULT_HOME_ROW,
            weights=without_goal_attack,
        )
        self.assertLess(
            meaningful_without_attack,
            redundant_without_attack,
            "removing goal attack flips this same-root candidate ranking",
        )
        chosen, _, depth = best_move(
            board,
            n,
            "black",
            None,
            DEFAULT_HOME_ROW,
            time_budget=1,
            max_depth=1,
        )
        self.assertEqual(1, depth)
        self.assertEqual(meaningful, chosen)

    def test_terminal_band_strictly_dominates_every_heuristic(self):
        samples = [
            parse_board(SETUP[5])[0],
            self.readiness_pair("a"),
            position(("C1", "a"), ("B1", "x"), ("D1", "x"), ("C2", "x")),
        ]
        for board in samples:
            for color in ("black", "white"):
                with self.subTest(color=color, board=board):
                    value = heuristic(board, 5, color, DEFAULT_HOME_ROW)
                    self.assertLessEqual(abs(value), HEURISTIC_LIMIT)
                    self.assertLess(abs(value), WIN)

        terminal = samples[-1]
        _, value, _ = best_move(
            terminal, 5, "black", None, DEFAULT_HOME_ROW, time_budget=0
        )
        self.assertEqual(WIN, value)

    def test_colour_swap_and_perspective_are_antisymmetric(self):
        board = position(
            ("D3", "a"),
            ("E5", "b"),
            ("C1", "x"),
            ("A1", "x"),
            ("C2", "x"),
            ("A2", "x"),
        )
        swap = {"a": "x", "b": "y", "x": "a", "y": "b", "o": "o"}
        colour_swapped_and_rotated = tuple(swap[piece] for piece in reversed(board))
        black_value = heuristic(board, 5, "black", DEFAULT_HOME_ROW)
        self.assertEqual(
            -black_value, heuristic(board, 5, "white", DEFAULT_HOME_ROW)
        )
        self.assertEqual(
            -black_value,
            heuristic(
                colour_swapped_and_rotated,
                5,
                "black",
                DEFAULT_HOME_ROW,
            ),
        )

    def test_goal_attack_ablation_has_fixed_position_effect(self):
        board = position(("C3", "a"), ("A1", "x"))
        full = heuristic(board, 5, "black", DEFAULT_HOME_ROW)
        without_goal_attacks = heuristic(
            board,
            5,
            "black",
            DEFAULT_HOME_ROW,
            weights=replace(EVAL_WEIGHTS, goal_attacks=0),
        )
        self.assertEqual(
            EVAL_WEIGHTS.goal_attacks, full - without_goal_attacks
        )
        self.assertLess(EVAL_WEIGHTS.material, EVAL_WEIGHTS.goal_attacks)

    def test_every_eval_weight_has_exact_score_level_ablation(self):
        mine = EvalFeatures(
            goal_attacks=3,
            goal_defenses=1,
            movable_pieces=4,
            capped_destinations=8,
            post_flip_ready_pieces=2,
            material=5,
        )
        theirs = EvalFeatures(
            goal_attacks=1,
            goal_defenses=2,
            movable_pieces=2,
            capped_destinations=3,
            post_flip_ready_pieces=0,
            material=4,
        )
        full = score_feature_difference(mine, theirs, EVAL_WEIGHTS)
        for field in type(EVAL_WEIGHTS).__dataclass_fields__:
            with self.subTest(field=field):
                weight = getattr(EVAL_WEIGHTS, field)
                feature_delta = getattr(mine, field) - getattr(theirs, field)
                ablated = score_feature_difference(
                    mine,
                    theirs,
                    replace(EVAL_WEIGHTS, **{field: 0}),
                )
                self.assertEqual(weight * feature_delta, full - ablated)

    def test_meaningful_mobility_ablation_changes_candidate_score_decision(self):
        board, n = parse_board("ooooa/ooboo/axoyx/ooooo/ooooo")
        lower_mobility = Move("E5", "D5")
        higher_mobility = Move("E5", "C5")
        without_mobility = replace(
            EVAL_WEIGHTS, movable_pieces=0, capped_destinations=0
        )

        def score(move, weights):
            child = apply_generated_move(board, n, move)
            return -heuristic(
                child, n, "white", DEFAULT_HOME_ROW, weights=weights
            )

        self.assertGreater(
            score(higher_mobility, EVAL_WEIGHTS),
            score(lower_mobility, EVAL_WEIGHTS),
        )
        self.assertEqual(
            score(higher_mobility, without_mobility),
            score(lower_mobility, without_mobility),
        )

    def test_post_flip_readiness_ablation_changes_candidate_score_decision(self):
        board, n = parse_board("yoabo/oxooo/ooooo/ooboo/oxooo")
        not_ready = Move("C5", "B5")
        ready = Move("C5", "C3")
        without_readiness = replace(
            EVAL_WEIGHTS, post_flip_ready_pieces=0
        )

        def score(move, weights):
            child = apply_generated_move(board, n, move)
            return -heuristic(
                child, n, "white", DEFAULT_HOME_ROW, weights=weights
            )

        self.assertEqual(
            EVAL_WEIGHTS.post_flip_ready_pieces,
            score(ready, EVAL_WEIGHTS) - score(not_ready, EVAL_WEIGHTS),
        )
        self.assertEqual(
            score(ready, without_readiness),
            score(not_ready, without_readiness),
        )


class MoveOrderingTests(unittest.TestCase):
    def test_priority_order_and_stable_remainder_are_deterministic(self):
        setup, n = parse_board(SETUP[5])
        setup_moves = legal_moves(setup, n, "white")
        cached = Move("A1", "A2")
        with_cached = ordered_moves(
            setup,
            list(reversed(setup_moves)),
            cached,
            n,
            "white",
            DEFAULT_HOME_ROW,
            False,
        )
        without_cached = ordered_moves(
            setup,
            list(reversed(setup_moves)),
            None,
            n,
            "white",
            DEFAULT_HOME_ROW,
            False,
        )
        self.assertEqual(cached, with_cached[0])
        self.assertEqual(Move("C1", "C5"), without_cached[0])
        self.assertEqual(
            without_cached,
            ordered_moves(
                setup,
                setup_moves,
                None,
                n,
                "white",
                DEFAULT_HOME_ROW,
                False,
            ),
        )

        threatened = position(
            ("C1", "b"),
            ("A1", "x"),
            ("E3", "a"),
            ("E5", "x"),
        )
        threatened_moves = legal_moves(threatened, 5, "white")
        ordered = ordered_moves(
            threatened,
            threatened_moves,
            Move("E5", "E4"),
            5,
            "white",
            DEFAULT_HOME_ROW,
            True,
        )
        self.assertEqual(Move("A1", "C1"), ordered[0])

    def test_post_flip_ready_moves_precede_stable_remainder(self):
        board = position(
            ("D3", "a"),
            ("C1", "x"),
            ("A1", "x"),
            ("C2", "x"),
            ("A2", "x"),
        )
        moves = legal_moves(board, 5, "black")
        ordered = ordered_moves(
            board,
            list(reversed(moves)),
            None,
            5,
            "black",
            DEFAULT_HOME_ROW,
            False,
        )
        readiness = [
            is_useful_post_flip_ready(
                board, 5, move, "black", DEFAULT_HOME_ROW
            )
            for move in ordered
        ]
        first_not_ready = readiness.index(False)
        self.assertTrue(all(readiness[:first_not_ready]))
        self.assertFalse(any(readiness[first_not_ready:]))


if __name__ == "__main__":
    unittest.main()
