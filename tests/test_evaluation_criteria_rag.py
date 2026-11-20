import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from evaluation_criteria_rag import (
    CRITERIA_EXTRACTION_SCHEMA_VERSION,
    extract_evaluation_criteria,
    is_current_criteria_extraction,
)


def _response(value: dict) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=json.dumps(value))
            )
        ]
    )


def _criteria_document() -> dict:
    return {
        "file_name": "criteria.csv",
        "content_type": "text/csv",
        "content": b"Criterion,Weight\nSecurity,20\nCost,80",
    }


class EvaluationCriteriaRagTests(TestCase):
    def test_rejects_extraction_from_previous_schema_version(self) -> None:
        extraction = {
            "source_hash": "same-upload",
            "schema_version": CRITERIA_EXTRACTION_SCHEMA_VERSION - 1,
            "columns": ["Criterion"],
            "critical_criteria": [],
            "other_criteria": [],
        }

        self.assertFalse(is_current_criteria_extraction(extraction, "same-upload"))

    def test_extracts_criteria_and_table_rows_from_one_document(self) -> None:
        client = Mock()
        client.chat.completions.create.side_effect = [
            _response(
                {
                    "critical_criteria": [
                        {
                            "criterion": "Security",
                            "details": "Protect confidential tender data.",
                        },
                        {
                            "criterion": "Data Privacy",
                            "details": "Safeguard personal data.",
                        },
                    ],
                    "other_criteria": ["Cost"],
                }
            ),
            _response(
                {
                    "columns": ["S/N", "Criterion", "Critical", "Weighting"],
                    "rows": [
                        {
                            "criterion": "Security",
                            "critical": False,
                            "values": {
                                "S/N": 1,
                                "Criterion": "Security",
                                "Critical": True,
                                "Weighting": 20,
                            },
                        },
                        {
                            "criterion": "Cost",
                            "critical": False,
                            "values": {
                                "S/N": 2,
                                "Criterion": "Cost",
                                "Critical": False,
                                "Weighting": 80,
                            },
                        },
                        {
                            "criterion": "Data Privacy",
                            "critical": True,
                            "values": {
                                "S/N": 3,
                                "Criterion": "Data Privacy",
                                "Critical": True,
                                "Weighting": 10,
                            },
                        },
                    ],
                }
            ),
        ]

        result = extract_evaluation_criteria(
            _criteria_document(),
            client,
            "test-model",
        )

        self.assertEqual(
            result["columns"],
            ["S/N", "Criterion", "Critical", "Weighting"],
        )
        self.assertEqual(
            result["critical_criteria"],
            [
                {
                    "S/N": 1,
                    "Criterion": "Security",
                    "Details": "Protect confidential tender data.",
                },
                {
                    "S/N": 2,
                    "Criterion": "Data Privacy",
                    "Details": "Safeguard personal data.",
                },
            ],
        )
        self.assertEqual(
            result["other_criteria"],
            [{"S/N": 1, "Criterion": "Cost", "Weighting": "80"}],
        )
        criteria_prompt = client.chat.completions.create.call_args_list[0].kwargs[
            "messages"
        ][1]["content"]
        table_prompt = client.chat.completions.create.call_args_list[1].kwargs[
            "messages"
        ][1]["content"]
        self.assertIn("Do not infer critical status", criteria_prompt)
        self.assertIn("extract its explanation", criteria_prompt)
        self.assertIn("Preserve the table's column headers", table_prompt)

    def test_includes_criteria_without_table_rows(self) -> None:
        client = Mock()
        client.chat.completions.create.side_effect = [
            _response(
                {
                    "critical_criteria": [
                        {
                            "criterion": "Security",
                            "details": "Apply the required security controls.",
                        }
                    ],
                    "other_criteria": ["Cost"],
                }
            ),
            _response(
                {
                    "columns": ["Criterion", "Critical", "Weighting"],
                    "rows": [
                        {
                            "criterion": "Security",
                            "critical": True,
                            "values": {
                                "Criterion": "Security",
                                "Critical": True,
                                "Weighting": 20,
                            },
                        }
                    ],
                }
            ),
        ]

        result = extract_evaluation_criteria(
            _criteria_document(),
            client,
            "test-model",
        )

        self.assertEqual(
            result["other_criteria"],
            [{"S/N": 1, "Criterion": "Cost", "Weighting": ""}],
        )

    def test_uses_criterion_rows_when_document_has_no_table(self) -> None:
        client = Mock()
        client.chat.completions.create.side_effect = [
            _response(
                {
                    "critical_criteria": [
                        {
                            "criterion": "Security",
                            "details": "Protect tender information.",
                        }
                    ],
                    "other_criteria": ["Cost"],
                }
            ),
            _response({"columns": [], "rows": []}),
        ]

        result = extract_evaluation_criteria(
            _criteria_document(),
            client,
            "test-model",
        )

        self.assertEqual(result["columns"], ["Criterion"])
        self.assertEqual(
            result["critical_criteria"],
            [
                {
                    "S/N": 1,
                    "Criterion": "Security",
                    "Details": "Protect tender information.",
                }
            ],
        )
        self.assertEqual(
            result["other_criteria"],
            [{"S/N": 1, "Criterion": "Cost"}],
        )

    def test_rejects_malformed_criteria_response(self) -> None:
        client = Mock()
        client.chat.completions.create.return_value = SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content='{"critical_criteria": "Security"}')
                )
            ]
        )

        with self.assertRaisesRegex(ValueError, "invalid critical_criteria list"):
            extract_evaluation_criteria(
                _criteria_document(),
                client,
                "test-model",
            )
