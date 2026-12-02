from decimal import Decimal
from unittest import TestCase

from tender_price_scoring import (
    TendererPriceInput,
    calculate_combined_tender_scores,
    calculate_price_component_scores,
    calculate_tender_price_scores,
)


def _tenderer(
    serial_number: int,
    name: str,
    tendered_amount: str,
    sor_amount: str,
) -> TendererPriceInput:
    return {
        "serial_number": serial_number,
        "tenderer_name": name,
        "tendered_amount": Decimal(tendered_amount),
        "sor_amount": Decimal(sor_amount),
    }


class TenderPriceScoringTests(TestCase):
    def test_bct_lowest_price_gets_full_weight_and_others_score_proportionally(
        self,
    ) -> None:
        scores = calculate_price_component_scores(
            {
                1: Decimal("250000"),
                2: Decimal("300000"),
                3: Decimal("400000"),
            },
            Decimal("30"),
        )

        self.assertEqual(
            scores,
            {
                1: Decimal("30.00"),
                2: Decimal("25.00"),
                3: Decimal("18.75"),
            },
        )

    def test_bct_scores_for_h3_invigilo_and_vebits_prices(self) -> None:
        scores = calculate_price_component_scores(
            {
                1: Decimal("250000"),
                2: Decimal("300000"),
                3: Decimal("402000"),
            },
            Decimal("30"),
        )

        self.assertEqual(
            scores,
            {
                1: Decimal("30.00"),
                2: Decimal("25.00"),
                3: Decimal("18.66"),
            },
        )

    def test_scores_each_price_component_proportionally(self) -> None:
        scores = calculate_tender_price_scores(
            [
                _tenderer(1, "Tenderer A", "100", "50"),
                _tenderer(2, "Tenderer B", "200", "25"),
            ]
        )

        self.assertEqual(
            [
                (
                    score["tenderer_name"],
                    score["tendered_price_score"],
                    score["sor_score"],
                    score["total_score"],
                    score["rank"],
                )
                for score in scores
            ],
            [
                ("Tenderer A", Decimal("30.00"), Decimal("5.00"), Decimal("35.00"), 1),
                ("Tenderer B", Decimal("15.00"), Decimal("10.00"), Decimal("25.00"), 2),
            ],
        )

    def test_sor_scores_use_verified_option_term_component_total(self) -> None:
        scores = calculate_price_component_scores(
            {
                1: Decimal("263000"),
                2: Decimal("300000"),
            },
            Decimal("10"),
        )

        self.assertEqual(
            scores,
            {
                1: Decimal("10.00"),
                2: Decimal("8.77"),
            },
        )

    def test_equal_total_scores_share_competition_rank(self) -> None:
        scores = calculate_tender_price_scores(
            [
                _tenderer(1, "Tenderer A", "100", "40"),
                _tenderer(2, "Tenderer B", "120", "20"),
                _tenderer(3, "Tenderer C", "200", "80"),
            ]
        )

        self.assertEqual(
            [(score["tenderer_name"], score["rank"]) for score in scores],
            [("Tenderer A", 1), ("Tenderer B", 1), ("Tenderer C", 3)],
        )
        self.assertEqual(scores[0]["total_score"], scores[1]["total_score"])

    def test_zero_prices_are_scored_without_dividing_by_zero(self) -> None:
        scores = calculate_tender_price_scores(
            [
                _tenderer(1, "Tenderer A", "0", "0"),
                _tenderer(2, "Tenderer B", "0", "0"),
                _tenderer(3, "Tenderer C", "100", "10"),
            ]
        )

        self.assertEqual(
            [(score["total_score"], score["rank"]) for score in scores],
            [
                (Decimal("40.00"), 1),
                (Decimal("40.00"), 1),
                (Decimal("0.00"), 3),
            ],
        )

    def test_rejects_negative_amounts(self) -> None:
        with self.assertRaisesRegex(ValueError, "non-negative"):
            calculate_tender_price_scores(
                [_tenderer(1, "Tenderer A", "100", "-1")]
            )

    def test_combined_ranking_adds_quality_to_price_and_reranks(self) -> None:
        scores = calculate_combined_tender_scores(
            [
                _tenderer(1, "Quality leader", "200", "100"),
                _tenderer(2, "Price leader", "100", "50"),
            ],
            {
                1: Decimal("60"),
                2: Decimal("30"),
            },
        )

        self.assertEqual(
            [
                (
                    score["tenderer_name"],
                    score["quality_score"],
                    score["total_score"],
                    score["final_score"],
                    score["rank"],
                )
                for score in scores
            ],
            [
                (
                    "Quality leader",
                    Decimal("60"),
                    Decimal("20.00"),
                    Decimal("80.00"),
                    1,
                ),
                (
                    "Price leader",
                    Decimal("30"),
                    Decimal("40.00"),
                    Decimal("70.00"),
                    2,
                ),
            ],
        )

    def test_combined_scoring_rejects_quality_below_gate(self) -> None:
        with self.assertRaisesRegex(ValueError, "30/60"):
            calculate_combined_tender_scores(
                [_tenderer(1, "Tenderer A", "100", "50")],
                {1: Decimal("29.99")},
            )
