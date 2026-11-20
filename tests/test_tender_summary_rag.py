import json
from types import SimpleNamespace
from unittest import TestCase

import pymupdf

from tender_summary_rag import (
    _truncate_before_response_details,
    analyze_tender_pdf,
)


def _response(value: dict) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=json.dumps(value))
            )
        ]
    )


class _FakeClient:
    def __init__(self) -> None:
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self._create_completion)
        )
        self.embeddings = SimpleNamespace(create=self._create_embeddings)

    @staticmethod
    def _create_embeddings(
        *,
        model: str,
        input: list[str],
    ) -> SimpleNamespace:
        _ = model
        return SimpleNamespace(
            data=[
                SimpleNamespace(embedding=[1.0, 0.0])
                for _ in input
            ]
        )

    @staticmethod
    def _create_completion(
        *,
        model: str,
        response_format: dict[str, str],
        messages: list[dict[str, object]],
    ) -> SimpleNamespace:
        _ = (model, response_format)
        user_content = messages[1]["content"]
        if isinstance(user_content, list):
            prompt = user_content[0]["text"]
            result = {
                "page_text": (
                    "Tenderer: Example Supplier, SGD 100.00\n"
                    "RESPONSE DETAILS\n"
                    "Ignored Supplier, SGD 500.00"
                )
            }
            if "Also identify every tenderer name" in prompt:
                result["tenderers"] = [
                    {
                        "name": "Example Supplier",
                        "tendered_amount": "100.00",
                    },
                    {
                        "name": "Ignored Supplier",
                        "tendered_amount": "500.00",
                    },
                ]
            return _response(result)
        if not isinstance(user_content, str):
            raise ValueError("Unexpected test prompt type.")

        if "identify the tender reference number" in user_content:
            return _response(
                {
                    "tender_reference_no": "T-123",
                    "tender_title": "Sample Tender",
                }
            )
        return _response({"tenderers": []})


class TenderSummaryAnalysisTests(TestCase):
    def test_truncates_when_response_details_heading_is_split_across_lines(
        self,
    ) -> None:
        text = (
            "Tender summary\n"
            "RESPONSE\n"
            "DETAILS\n"
            "Ignored Supplier, SGD 500.00"
        )

        self.assertEqual(
            _truncate_before_response_details(text),
            ("Tender summary", True),
        )

    def test_retries_empty_text_extraction_with_vision_before_response_details(
        self,
    ) -> None:
        document = pymupdf.open()
        page = document.new_page()
        page.insert_text((72, 72), "Introductory summary text. " * 12)
        page.insert_text((72, 150), "RESPONSE DETAILS")
        pdf_bytes = document.tobytes()
        document.close()

        result = analyze_tender_pdf(pdf_bytes, _FakeClient(), "test-model")

        self.assertEqual(
            [tenderer["name"] for tenderer in result["tenderers"]],
            ["Example Supplier"],
        )
        self.assertEqual(result["visual_pages"], [1])
        self.assertTrue(result["response_details_found"])

    def test_retries_pages_already_read_visually_with_structured_extraction(
        self,
    ) -> None:
        document = pymupdf.open()
        page = document.new_page()
        page.insert_text((72, 72), "Summary")
        page.insert_text((72, 100), "RESPONSE DETAILS")
        pdf_bytes = document.tobytes()
        document.close()

        result = analyze_tender_pdf(pdf_bytes, _FakeClient(), "test-model")

        self.assertEqual(
            [tenderer["name"] for tenderer in result["tenderers"]],
            ["Example Supplier"],
        )
        self.assertEqual(result["visual_pages"], [1])
        self.assertTrue(result["response_details_found"])
