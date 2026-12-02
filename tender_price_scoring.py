from decimal import Decimal, ROUND_HALF_UP
from typing import TypedDict


TENDERED_PRICE_WEIGHT = Decimal("30")
SOR_PRICE_WEIGHT = Decimal("10")
_SCORE_QUANTUM = Decimal("0.01")


class TendererPriceInput(TypedDict):
    serial_number: int
    tenderer_name: str
    tendered_amount: Decimal
    sor_amount: Decimal


class TendererPriceScore(TypedDict):
    serial_number: int
    tenderer_name: str
    tendered_amount: Decimal
    tendered_price_score: Decimal
    sor_amount: Decimal
    sor_score: Decimal
    total_score: Decimal
    rank: int


class TendererCombinedScore(TendererPriceScore):
    quality_score: Decimal
    final_score: Decimal


def _weighted_price_score(
    price: Decimal,
    lowest_price: Decimal,
    weight: Decimal,
) -> Decimal:
    if lowest_price == 0:
        score = weight if price == 0 else Decimal("0")
    else:
        score = lowest_price / price * weight
    return score.quantize(_SCORE_QUANTUM, rounding=ROUND_HALF_UP)


def calculate_price_component_scores(
    amounts: dict[int, Decimal],
    weight: Decimal,
) -> dict[int, Decimal]:
    if not amounts:
        raise ValueError("At least one tenderer price is required to score.")
    if not isinstance(weight, Decimal) or not weight.is_finite() or weight <= 0:
        raise ValueError("The price component weight must be a positive amount.")
    for serial_number, amount in amounts.items():
        if (
            isinstance(serial_number, bool)
            or not isinstance(serial_number, int)
            or serial_number < 1
        ):
            raise ValueError("Tenderer S/N values must be positive whole numbers.")
        if not isinstance(amount, Decimal) or not amount.is_finite() or amount < 0:
            raise ValueError(
                "Price component amounts must be finite, non-negative amounts."
            )

    lowest_amount = min(amounts.values())
    return {
        serial_number: _weighted_price_score(
            amount,
            lowest_amount,
            weight,
        )
        for serial_number, amount in amounts.items()
    }


def calculate_tender_price_scores(
    tenderers: list[TendererPriceInput],
) -> list[TendererPriceScore]:
    if not tenderers:
        raise ValueError("At least one tenderer is required to calculate scores.")

    serial_numbers = []
    for tenderer in tenderers:
        serial_number = tenderer["serial_number"]
        if (
            isinstance(serial_number, bool)
            or not isinstance(serial_number, int)
            or serial_number < 1
        ):
            raise ValueError("Tenderer S/N values must be positive whole numbers.")
        serial_numbers.append(serial_number)
        for field in ("tendered_amount", "sor_amount"):
            amount = tenderer[field]
            if not isinstance(amount, Decimal) or not amount.is_finite() or amount < 0:
                raise ValueError(
                    f"{field.replace('_', ' ').capitalize()} values must be "
                    "finite, non-negative amounts."
                )
    if len(serial_numbers) != len(set(serial_numbers)):
        raise ValueError("Tenderer S/N values must be unique.")

    tendered_scores = calculate_price_component_scores(
        {
            tenderer["serial_number"]: tenderer["tendered_amount"]
            for tenderer in tenderers
        },
        TENDERED_PRICE_WEIGHT,
    )
    sor_scores = calculate_price_component_scores(
        {
            tenderer["serial_number"]: tenderer["sor_amount"]
            for tenderer in tenderers
        },
        SOR_PRICE_WEIGHT,
    )

    scored_tenderers: list[TendererPriceScore] = []
    for tenderer in tenderers:
        tendered_price_score = tendered_scores[tenderer["serial_number"]]
        sor_score = sor_scores[tenderer["serial_number"]]
        scored_tenderers.append(
            {
                "serial_number": tenderer["serial_number"],
                "tenderer_name": tenderer["tenderer_name"],
                "tendered_amount": tenderer["tendered_amount"],
                "tendered_price_score": tendered_price_score,
                "sor_amount": tenderer["sor_amount"],
                "sor_score": sor_score,
                "total_score": tendered_price_score + sor_score,
                "rank": 0,
            }
        )

    ranked_tenderers = sorted(
        scored_tenderers,
        key=lambda tenderer: (
            -tenderer["total_score"],
            tenderer["serial_number"],
        ),
    )
    previous_score = None
    current_rank = 0
    for position, tenderer in enumerate(ranked_tenderers, start=1):
        if tenderer["total_score"] != previous_score:
            current_rank = position
            previous_score = tenderer["total_score"]
        tenderer["rank"] = current_rank
    return ranked_tenderers


def calculate_combined_tender_scores(
    tenderers: list[TendererPriceInput],
    quality_scores: dict[int, Decimal],
) -> list[TendererCombinedScore]:
    price_scores = calculate_tender_price_scores(tenderers)
    combined_scores = []
    for score in price_scores:
        quality_score = quality_scores.get(score["serial_number"])
        if (
            not isinstance(quality_score, Decimal)
            or not quality_score.is_finite()
            or quality_score < Decimal("30")
            or quality_score > Decimal("60")
        ):
            raise ValueError(
                f"A quality score meeting the 30/60 threshold is required for "
                f"{score['tenderer_name']}."
            )
        combined_scores.append(
            {
                **score,
                "quality_score": quality_score,
                "final_score": quality_score + score["total_score"],
                "rank": 0,
            }
        )

    combined_scores.sort(
        key=lambda tenderer: (
            -tenderer["final_score"],
            tenderer["serial_number"],
        )
    )
    previous_score = None
    current_rank = 0
    for position, tenderer in enumerate(combined_scores, start=1):
        if tenderer["final_score"] != previous_score:
            current_rank = position
            previous_score = tenderer["final_score"]
        tenderer["rank"] = current_rank
    return combined_scores
