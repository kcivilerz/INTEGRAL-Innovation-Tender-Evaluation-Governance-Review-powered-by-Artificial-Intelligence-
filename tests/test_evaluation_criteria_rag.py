import json
import zipfile
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import pymupdf
from openai import OpenAIError
from openpyxl import Workbook

from evaluation_criteria_rag import (
    CRITICAL_CRITERIA_BUNDLE_SCHEMA_VERSION,
    CRITERIA_EXTRACTION_SCHEMA_VERSION,
    DEVELOPMENT_INNOVATION_ANNEXES,
    FULL_COMPLIANCE_SUBMISSIONS,
    OPTION_TERM_WORKSHEET_NAME,
    QUALITY_CRITERIA_RUBRIC,
    QUALITY_SCORE_THRESHOLD,
    REQUIRED_TENDER_SUBMISSIONS,
    SOR_OPTION_TERM_WORKSHEET_NAME,
    UploadedDocument,
    _parse_tender_quality_assessment,
    _quality_summary_conflicts,
    assess_development_and_innovation,
    assess_full_compliance,
    assess_option_term_worksheet,
    assess_required_tender_submissions,
    assess_tender_quality,
    critical_criteria_bundle_hash,
    extract_bct_submission_values,
    extract_commercial_submission_values,
    extract_option_term_sor_values,
    extract_critical_criteria_from_documents,
    extract_evaluation_criteria,
    extract_technical_requirement_reference_text,
    is_current_critical_criteria_extraction,
    is_current_criteria_extraction,
    unpack_tenderer_package,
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


def _tender_document(content: bytes) -> UploadedDocument:
    return {
        "file_name": "published-tender.csv",
        "content_type": "text/csv",
        "content": content,
    }


def _quality_matrix_text() -> str:
    return "\n".join(
        f"{item['criterion']} {item['maximum_score']}%\n"
        + "\n".join(
            f"{score:g} Points: {description}"
            for score, description in item["score_bands"]
        )
        for item in QUALITY_CRITERIA_RUBRIC
    )


class EvaluationCriteriaRagTests(TestCase):
    def test_unpacks_named_tenderer_zip_without_writing_files(self) -> None:
        archive_bytes = BytesIO()
        with zipfile.ZipFile(archive_bytes, "w") as archive:
            archive.writestr("price/BCT.csv", "Total,1000")

        documents = unpack_tenderer_package(
            "Example Tenderer.zip",
            archive_bytes.getvalue(),
        )

        self.assertEqual(len(documents), 1)
        self.assertEqual(
            documents[0]["file_name"],
            "Example Tenderer.zip/price/BCT.csv",
        )
        self.assertEqual(documents[0]["content"], b"Total,1000")

    def test_rejects_unsafe_tenderer_zip_paths(self) -> None:
        archive_bytes = BytesIO()
        with zipfile.ZipFile(archive_bytes, "w") as archive:
            archive.writestr("../outside.csv", "not extracted")

        with self.assertRaisesRegex(ValueError, "unsafe path"):
            unpack_tenderer_package("Example.zip", archive_bytes.getvalue())

    def test_full_compliance_reports_format_and_content_separately(self) -> None:
        client = Mock()
        evidence = "Submission evidence for all required items."
        client.chat.completions.create.return_value = _response(
            {
                "summary": "The package meets the required checks.",
                "checks": [
                    {
                        "submission": item["name"],
                        "submission_status": "Submitted",
                        "submission_evidence_quote": evidence,
                        "submission_source_document": "proposal.csv",
                        "format_status": "Pass",
                        "format_finding": (
                            "The item follows the supplied template. "
                            "The required sections are present."
                        ),
                        "format_evidence_quote": evidence,
                        "format_source_document": "proposal.csv",
                        "substantive_status": "Pass",
                        "substantive_finding": "The item responds to the tender.",
                        "substantive_evidence_quote": evidence,
                        "substantive_source_document": "proposal.csv",
                    }
                    for item in FULL_COMPLIANCE_SUBMISSIONS
                ],
            }
        )
        tender_document: UploadedDocument = {
            "file_name": "published-tender.csv",
            "content_type": "text/csv",
            "content": b"tender requirements",
        }
        proposal: UploadedDocument = {
            "file_name": "proposal.csv",
            "content_type": "text/csv",
            "content": evidence.encode("utf-8"),
        }

        with patch(
            "evaluation_criteria_rag._extract_document_text",
            side_effect=["Published templates and requirements.", evidence],
        ):
            result = assess_full_compliance(
                [tender_document],
                [proposal],
                client,
                "test-model",
            )

        self.assertEqual(result["status"], "Pass")
        self.assertEqual(len(result["checks"]), len(FULL_COMPLIANCE_SUBMISSIONS))
        self.assertEqual(result["checks"][0]["submission_status"], "Submitted")
        self.assertEqual(result["checks"][0]["format_status"], "Pass")
        self.assertEqual(result["checks"][0]["substantive_status"], "Pass")
        prompt = client.chat.completions.create.call_args.kwargs["messages"][1][
            "content"
        ]
        self.assertIn("format/template conformity", prompt)
        self.assertIn("submission_status", prompt)
        self.assertIn("exactly two sentences", prompt)
        self.assertIn("substantive compliance", prompt)

    def test_full_compliance_derives_missing_summary_without_bypassing_evidence(self) -> None:
        client = Mock()
        client.chat.completions.create.return_value = _response({
            "checks": [
                {
                    "submission": item["name"],
                    "submission_status": "Submitted",
                    "submission_evidence_quote": "Invented evidence",
                    "submission_source_document": "proposal.csv",
                    "format_status": "Pass",
                    "format_finding": "Template matches.",
                    "format_evidence_quote": "Actual proposal evidence",
                    "format_source_document": "proposal.csv",
                    "substantive_status": "Pass",
                    "substantive_finding": "Requirement addressed.",
                    "substantive_evidence_quote": "Actual proposal evidence",
                    "substantive_source_document": "proposal.csv",
                }
                for item in FULL_COMPLIANCE_SUBMISSIONS
            ],
        })
        proposal = {
            "file_name": "proposal.csv",
            "content_type": "text/csv",
            "content": b"Actual proposal evidence",
        }
        with patch(
            "evaluation_criteria_rag._extract_document_text",
            return_value="Actual proposal evidence",
        ):
            result = assess_full_compliance(
                [_tender_document(b"reference")],
                [proposal],
                client,
                "test-model",
                [("reference.csv", "Requirements")],
            )
        self.assertEqual(result["status"], "Unable to determine")
        self.assertEqual(
            result["summary"],
            "Overall Full Compliance assessment: Unable to determine.",
        )
        self.assertEqual(result["checks"][0]["submission_status"], "Unable to determine")
        self.assertTrue(any("no Full Compliance summary" in issue for issue in result["issues"]))
        client.chat.completions.create.assert_called_once()

    def test_full_compliance_retries_invalid_json_and_reports_repeated_failure(self) -> None:
        client = Mock()
        invalid = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="{invalid"))]
        )
        client.chat.completions.create.side_effect = [
            invalid,
            _response({"summary": "Reviewed.", "checks": []}),
            invalid,
            invalid,
        ]
        with patch("evaluation_criteria_rag._extract_document_text", return_value="Proposal"):
            result = assess_full_compliance(
                [_tender_document(b"reference")],
                [_tender_document(b"proposal")],
                client,
                "test-model",
                [("reference.csv", "Requirements")],
            )
            retry_messages = client.chat.completions.create.call_args.kwargs["messages"]
            self.assertIn("invalid Full Compliance data", retry_messages[-1]["content"])
            with self.assertRaisesRegex(ValueError, "invalid after retry"):
                assess_full_compliance(
                    [_tender_document(b"reference")],
                    [_tender_document(b"proposal")],
                    client,
                    "test-model",
                    [("reference.csv", "Requirements")],
                )
        self.assertEqual(result["status"], "Unable to determine")
        self.assertEqual(client.chat.completions.create.call_count, 4)

    def test_full_compliance_does_not_confirm_missing_item_with_unreadable_file(
        self,
    ) -> None:
        client = Mock()
        evidence = "Evidence for readable requirements."
        checks = [
            {
                "submission": item["name"],
                "submission_status": "Submitted",
                "submission_evidence_quote": evidence,
                "submission_source_document": "proposal.csv",
                "format_status": "Pass",
                "format_finding": "Template matches.",
                "format_evidence_quote": evidence,
                "format_source_document": "proposal.csv",
                "substantive_status": "Pass",
                "substantive_finding": "Requirement addressed.",
                "substantive_evidence_quote": evidence,
                "substantive_source_document": "proposal.csv",
            }
            for item in FULL_COMPLIANCE_SUBMISSIONS
        ]
        checks[0]["format_status"] = "Fail"
        checks[0]["format_finding"] = "No BCT was located."
        checks[0]["format_evidence_quote"] = ""
        checks[0]["format_source_document"] = ""
        client.chat.completions.create.return_value = _response(
            {
                "summary": "One item needs further review.",
                "checks": checks,
            }
        )
        tender_document: UploadedDocument = {
            "file_name": "published-tender.csv",
            "content_type": "text/csv",
            "content": b"tender requirements",
        }
        readable_proposal: UploadedDocument = {
            "file_name": "proposal.csv",
            "content_type": "text/csv",
            "content": evidence.encode("utf-8"),
        }
        unreadable_proposal: UploadedDocument = {
            "file_name": "appendix.doc",
            "content_type": "application/msword",
            "content": b"unreadable",
        }

        with patch(
            "evaluation_criteria_rag._extract_document_text",
            side_effect=[
                "Published templates and requirements.",
                evidence,
                ValueError("Unsupported document format"),
            ],
        ):
            result = assess_full_compliance(
                [tender_document],
                [readable_proposal, unreadable_proposal],
                client,
                "test-model",
            )

        self.assertEqual(result["status"], "Unable to determine")
        self.assertEqual(result["checks"][0]["format_status"], "Unable to determine")

    def test_full_compliance_continues_when_proposal_ocr_fails(self) -> None:
        client = Mock()
        evidence = "Evidence from the readable proposal."
        client.chat.completions.create.return_value = _response(
            {
                "summary": "The package needs reviewer verification.",
                "checks": [
                    {
                        "submission": item["name"],
                        "submission_status": "Unable to determine",
                        "submission_evidence_quote": "",
                        "submission_source_document": "",
                        "format_status": "Unable to determine",
                        "format_finding": "The unreadable file needs review.",
                        "format_evidence_quote": "",
                        "format_source_document": "",
                        "substantive_status": "Unable to determine",
                        "substantive_finding": "The unreadable file needs review.",
                        "substantive_evidence_quote": "",
                        "substantive_source_document": "",
                    }
                    for item in FULL_COMPLIANCE_SUBMISSIONS
                ],
            }
        )
        tender_document: UploadedDocument = {
            "file_name": "published-tender.csv",
            "content_type": "text/csv",
            "content": b"tender requirements",
        }
        readable_proposal: UploadedDocument = {
            "file_name": "proposal.csv",
            "content_type": "text/csv",
            "content": evidence.encode("utf-8"),
        }
        proposal_with_ocr_error: UploadedDocument = {
            "file_name": "risk-assessment.pdf",
            "content_type": "application/pdf",
            "content": b"pdf",
        }

        with patch(
            "evaluation_criteria_rag._extract_document_text",
            side_effect=[
                "Published templates and requirements.",
                evidence,
                OpenAIError("vision OCR unavailable"),
            ],
        ):
            result = assess_full_compliance(
                [tender_document],
                [readable_proposal, proposal_with_ocr_error],
                client,
                "test-model",
            )

        client.chat.completions.create.assert_called_once()
        self.assertIn(
            "risk-assessment.pdf: vision OCR unavailable",
            result["issues"],
        )
        self.assertEqual(result["status"], "Unable to determine")

    def test_full_compliance_requires_evidence_for_submitted_status(self) -> None:
        client = Mock()
        evidence = "Proposal evidence for all required items."
        client.chat.completions.create.return_value = _response(
            {
                "summary": "The package needs reviewer verification.",
                "checks": [
                    {
                        "submission": item["name"],
                        "submission_status": "Submitted",
                        "submission_evidence_quote": "Quote not in the proposal.",
                        "submission_source_document": "proposal.csv",
                        "format_status": "Pass",
                        "format_finding": (
                            "The format matches. "
                            "The required sections are present."
                        ),
                        "format_evidence_quote": evidence,
                        "format_source_document": "proposal.csv",
                        "substantive_status": "Pass",
                        "substantive_finding": (
                            "The requirement is addressed. "
                            "The proposal includes the requested details."
                        ),
                        "substantive_evidence_quote": evidence,
                        "substantive_source_document": "proposal.csv",
                    }
                    for item in FULL_COMPLIANCE_SUBMISSIONS
                ],
            }
        )
        tender_document: UploadedDocument = {
            "file_name": "published-tender.csv",
            "content_type": "text/csv",
            "content": b"tender requirements",
        }
        proposal: UploadedDocument = {
            "file_name": "proposal.csv",
            "content_type": "text/csv",
            "content": evidence.encode("utf-8"),
        }

        with patch(
            "evaluation_criteria_rag._extract_document_text",
            side_effect=["Published templates and requirements.", evidence],
        ):
            result = assess_full_compliance(
                [tender_document],
                [proposal],
                client,
                "test-model",
            )

        self.assertEqual(
            result["checks"][0]["submission_status"],
            "Unable to determine",
        )
        self.assertEqual(result["status"], "Unable to determine")

    def test_option_term_worksheet_pass_requires_exact_workbook_sheet(self) -> None:
        client = Mock()
        evidence = f"[Sheet: {OPTION_TERM_WORKSHEET_NAME}]"
        client.chat.completions.create.return_value = _response(
            {
                "status": "Pass",
                "finding": "The required worksheet is present.",
                "evidence_quote": evidence,
                "source_document": "schedule.xlsx",
            }
        )
        workbook: UploadedDocument = {
            "file_name": "schedule.xlsx",
            "content_type": "application/vnd.openxmlformats-officedocument."
            "spreadsheetml.sheet",
            "content": b"workbook",
        }

        with patch(
            "evaluation_criteria_rag._extract_document_text",
            return_value=evidence,
        ):
            result = assess_option_term_worksheet(
                [workbook],
                client,
                "test-model",
            )

        self.assertEqual(result["status"], "Pass")
        self.assertEqual(result["source_document"], "schedule.xlsx")

    def test_option_term_pdf_schedule_is_verified_from_extracted_content(
        self,
    ) -> None:
        proposal: UploadedDocument = {
            "file_name": "H3_Schedule of Rates.pdf",
            "content_type": "application/pdf",
            "content": b"SOR PDF",
        }
        proposal_text = (
            "[Page 4]\n"
            "Schedule of Rates - OPTION TERM (One-Time Deployment)\n"
            "Item Description Unit Rate Quantity Cost\n"
            "Mobilisation SGD 150000\n"
            "Subscription of Developed Solution SGD 90000\n"
            "De-Mobilisation SGD 23000"
        )
        client = Mock()

        with patch(
            "evaluation_criteria_rag._extract_document_text",
            return_value=proposal_text,
        ):
            result = assess_option_term_worksheet(
                [proposal],
                client,
                "test-model",
            )

        self.assertEqual(result["status"], "Pass")
        self.assertEqual(result["source_document"], "H3_Schedule of Rates.pdf")
        self.assertEqual(
            result["evidence_quote"],
            "Schedule of Rates - OPTION TERM (One-Time Deployment)",
        )
        client.chat.completions.create.assert_not_called()

    def test_option_term_finds_excel_sheet_even_if_ai_misses_it(self) -> None:
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.title = "Option Term One-Time Deployment"
        worksheet.append(["Schedule of Rates", "Amount"])
        worksheet.append(["One-Time Deployment", 123.45])
        workbook_buffer = BytesIO()
        workbook.save(workbook_buffer)
        workbook.close()
        client = Mock()
        client.chat.completions.create.return_value = _response(
            {
                "status": "Fail",
                "finding": "The worksheet was not identified.",
                "evidence_quote": "",
                "source_document": "",
            }
        )

        result = assess_option_term_worksheet(
            [
                {
                    "file_name": "schedule.xlsx",
                    "content_type": (
                        "application/vnd.openxmlformats-officedocument."
                        "spreadsheetml.sheet"
                    ),
                    "content": workbook_buffer.getvalue(),
                }
            ],
            client,
            "test-model",
        )

        self.assertEqual(result["status"], "Pass")
        self.assertEqual(result["source_document"], "schedule.xlsx")
        self.assertEqual(
            result["evidence_quote"],
            "[Sheet: Option Term One-Time Deployment]",
        )
        prompt = client.chat.completions.create.call_args.kwargs["messages"][1][
            "content"
        ]
        self.assertIn("[Sheet: Option Term One-Time Deployment]", prompt)
        self.assertIn("One-Time Deployment | 123.45", prompt)

    def test_option_term_returns_verified_sheet_when_ai_has_no_result(self) -> None:
        workbook = Workbook()
        workbook.active.title = "Option Term One-Time Deployment"
        workbook_buffer = BytesIO()
        workbook.save(workbook_buffer)
        workbook.close()
        client = Mock()
        client.chat.completions.create.return_value = SimpleNamespace(choices=[])

        result = assess_option_term_worksheet(
            [
                {
                    "file_name": "schedule.xlsx",
                    "content_type": (
                        "application/vnd.openxmlformats-officedocument."
                        "spreadsheetml.sheet"
                    ),
                    "content": workbook_buffer.getvalue(),
                }
            ],
            client,
            "test-model",
        )

        self.assertEqual(result["status"], "Pass")
        self.assertEqual(result["source_document"], "schedule.xlsx")
        self.assertTrue(
            any("AI returned no result" in issue for issue in result["issues"])
        )

    def test_option_term_tab_can_be_identified_from_its_cells(self) -> None:
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.title = "Option Term"
        worksheet.append(["Schedule of Rates"])
        worksheet.append(["One-Time Deployment", "Total"])
        workbook_buffer = BytesIO()
        workbook.save(workbook_buffer)
        workbook.close()
        client = Mock()
        client.chat.completions.create.return_value = _response(
            {
                "status": "Unable to determine",
                "finding": "The worksheet name is abbreviated.",
                "evidence_quote": "",
                "source_document": "",
            }
        )

        result = assess_option_term_worksheet(
            [
                {
                    "file_name": "schedule-of-rates.xlsx",
                    "content_type": (
                        "application/vnd.openxmlformats-officedocument."
                        "spreadsheetml.sheet"
                    ),
                    "content": workbook_buffer.getvalue(),
                }
            ],
            client,
            "test-model",
        )

        self.assertEqual(result["status"], "Pass")
        self.assertEqual(
            result["evidence_quote"],
            "[Sheet: Option Term]",
        )
        self.assertEqual(
            result["worksheets_found"],
            [
                {
                    "source_document": "schedule-of-rates.xlsx",
                    "worksheet": "Option Term",
                }
            ],
        )

    def test_commercial_extraction_requires_verified_amount_quotes(self) -> None:
        client = Mock()
        client.chat.completions.create.return_value = _response(
            {
                "tendered_amount": "1,200.00",
                "tendered_evidence_quote": "BCT tender total: SGD 1,200.00",
                "tendered_source_document": "price.csv",
                "sor_components": {
                    "mobilisation": {
                        "amount": "150,000.00",
                        "evidence_quote": (
                            "Description | Cost\n"
                            "Mobilisation | SGD 150,000.00"
                        ),
                        "source_document": "price.xlsx",
                    },
                    "subscription": {
                        "amount": "90,000.00",
                        "evidence_quote": (
                            "Description | Cost\n"
                            "Mobilisation | SGD 150,000.00\n"
                            "Subscription of Developed Solution | SGD 90,000.00"
                        ),
                        "source_document": "price.xlsx",
                    },
                    "demobilisation": {
                        "amount": "23,000.00",
                        "evidence_quote": (
                            "Description | Cost\n"
                            "Mobilisation | SGD 150,000.00\n"
                            "Subscription of Developed Solution | SGD 90,000.00\n"
                            "De-Mobilisation | SGD 23,000.00"
                        ),
                        "source_document": "price.xlsx",
                    },
                },
            }
        )
        proposal: UploadedDocument = {
            "file_name": "price.csv",
            "content_type": "text/csv",
            "content": b"price submission",
        }
        sor_proposal: UploadedDocument = {
            "file_name": "price.xlsx",
            "content_type": (
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
            "content": b"SOR workbook",
        }
        proposal_texts = {
            "price.csv": "BCT tender total: SGD 1,200.00",
            "price.xlsx": (
                f"[Sheet: {SOR_OPTION_TERM_WORKSHEET_NAME}]\n"
                "Description | Cost\n"
                "Mobilisation | SGD 150,000.00\n"
                "Subscription of Developed Solution | SGD 90,000.00\n"
                "De-Mobilisation | SGD 23,000.00"
            ),
        }

        with patch(
            "evaluation_criteria_rag._extract_document_text",
            side_effect=lambda document, _client, _model: proposal_texts[
                document["file_name"]
            ],
        ):
            result = extract_commercial_submission_values(
                [proposal, sor_proposal],
                client,
                "test-model",
            )

        self.assertEqual(result["tendered_amount"], Decimal("1200.00"))
        self.assertEqual(result["sor_amount"], Decimal("263000.00"))
        self.assertEqual(
            result["sor_mobilisation_amount"],
            Decimal("150000.00"),
        )
        self.assertEqual(
            result["sor_subscription_amount"],
            Decimal("90000.00"),
        )
        self.assertEqual(
            result["sor_demobilisation_amount"],
            Decimal("23000.00"),
        )
        self.assertEqual(result["sor_source_document"], "price.xlsx")
        self.assertEqual(result["issues"], [])

    def test_invalid_sor_component_does_not_discard_verified_bct_amount(self) -> None:
        client = Mock()
        client.chat.completions.create.return_value = _response(
            {
                "tendered_amount": "250,000",
                "tendered_evidence_quote": "BCT total | SGD 250,000",
                "tendered_source_document": "proposal.csv",
                "sor_components": {
                    "mobilisation": {
                        "amount": "150,000",
                        "evidence_quote": (
                            "Description | Cost\n"
                            "Mobilisation | SGD 150,000"
                        ),
                        "source_document": "sor.xlsx",
                    },
                    "subscription": {
                        "amount": "not readable",
                        "evidence_quote": (
                            "Subscription of Developed Solution | unavailable"
                        ),
                        "source_document": "sor.xlsx",
                    },
                    "demobilisation": {
                        "amount": "23,000",
                        "evidence_quote": (
                            "Description | Cost\n"
                            "Mobilisation | SGD 150,000\n"
                            "Subscription of Developed Solution | unavailable\n"
                            "De-Mobilisation | SGD 23,000"
                        ),
                        "source_document": "sor.xlsx",
                    },
                },
            }
        )
        documents: list[UploadedDocument] = [
            {
                "file_name": "proposal.csv",
                "content_type": "text/csv",
                "content": b"BCT",
            },
            {
                "file_name": "sor.xlsx",
                "content_type": (
                    "application/vnd.openxmlformats-officedocument."
                    "spreadsheetml.sheet"
                ),
                "content": b"SOR",
            },
        ]
        proposal_texts = {
            "proposal.csv": "BCT total | SGD 250,000",
            "sor.xlsx": (
                f"[Sheet: {SOR_OPTION_TERM_WORKSHEET_NAME}]\n"
                "Description | Cost\n"
                "Mobilisation | SGD 150,000\n"
                "Subscription of Developed Solution | unavailable\n"
                "De-Mobilisation | SGD 23,000"
            ),
        }

        with patch(
            "evaluation_criteria_rag._extract_document_text",
            side_effect=lambda document, _client, _model: proposal_texts[
                document["file_name"]
            ],
        ):
            result = extract_commercial_submission_values(
                documents,
                client,
                "test-model",
            )

        self.assertEqual(result["tendered_amount"], Decimal("250000"))
        self.assertIsNone(result["sor_amount"])
        self.assertEqual(
            result["sor_mobilisation_amount"],
            Decimal("150000"),
        )
        self.assertEqual(
            result["sor_demobilisation_amount"],
            Decimal("23000"),
        )
        self.assertTrue(
            any("invalid Option Term SOR Subscription" in issue
                for issue in result["issues"])
        )

    def test_bct_extraction_step_does_not_request_or_require_sor(self) -> None:
        client = Mock()
        client.chat.completions.create.return_value = _response(
            {
                "tendered_amount": "250,000",
                "tendered_evidence_quote": "BCT total: SGD 250,000",
                "tendered_source_document": "proposal.csv",
            }
        )
        proposal: UploadedDocument = {
            "file_name": "proposal.csv",
            "content_type": "text/csv",
            "content": b"BCT total: SGD 250,000",
        }

        with patch(
            "evaluation_criteria_rag._extract_document_text",
            return_value="BCT total: SGD 250,000",
        ):
            result = extract_bct_submission_values(
                [proposal],
                client,
                "test-model",
            )

        self.assertEqual(result["tendered_amount"], Decimal("250000"))
        self.assertTrue(result["bct_extraction_attempted"])
        self.assertFalse(result["sor_extraction_attempted"])
        self.assertIsNone(result["sor_amount"])
        prompt = client.chat.completions.create.call_args.kwargs["messages"][1][
            "content"
        ]
        self.assertIn("Breakdown Cost of Tender", prompt)
        self.assertIn("JSON object", prompt)
        self.assertNotIn("Mobilisation", prompt)

    def test_bct_verification_accepts_excel_and_pdf_amount_formatting(self) -> None:
        cases = (
            (
                "H3",
                "H3/H3_BCT.pdf",
                "H3_BCT.pdf",
                "250,000.00",
                "Breakdown Costs of Tender\nGrand Total Tender Price\n$250,000.00",
            ),
            (
                "VEBITS",
                "VEBITS/VEBITS_BCT.xlsx",
                "VEBITS_BCT.xlsx",
                "402,000",
                "[Sheet: BCT]\nGrand Total | 402000",
            ),
            (
                "INVIGILO",
                "INVIGILO/INVIGILO_BCT.xlsx",
                "INVIGILO_BCT.xlsx",
                "300,000",
                "[Sheet: Tender Price]\nBCT Total | SGD 300000.00",
            ),
        )

        for tenderer, file_name, cited_name, amount, source_text in cases:
            with self.subTest(tenderer=tenderer):
                client = Mock()
                client.chat.completions.create.return_value = _response(
                    {
                        "tendered_amount": amount,
                        "tendered_evidence_quote": (
                            f"Total tendered price SGD {amount}"
                        ),
                        "tendered_source_document": cited_name,
                    }
                )
                proposal: UploadedDocument = {
                    "file_name": file_name,
                    "content_type": (
                        "application/pdf"
                        if file_name.endswith(".pdf")
                        else "application/vnd.openxmlformats-officedocument."
                        "spreadsheetml.sheet"
                    ),
                    "content": b"BCT document",
                }

                with patch(
                    "evaluation_criteria_rag._extract_document_text",
                    return_value=source_text,
                ):
                    result = extract_bct_submission_values(
                        [proposal],
                        client,
                        "test-model",
                    )

                self.assertEqual(
                    result["tendered_amount"],
                    Decimal(amount.replace(",", "")),
                )
                self.assertEqual(result["tendered_source_document"], file_name)
                self.assertEqual(result["tendered_evidence_quote"], source_text)

    def test_sor_extraction_step_does_not_request_or_require_bct(self) -> None:
        client = Mock()
        client.chat.completions.create.return_value = _response(
            {
                "sor_components": {
                    "mobilisation": {
                        "amount": "150,000",
                        "evidence_quote": (
                            "Description | Cost\n"
                            "Mobilisation | SGD 150,000"
                        ),
                        "source_document": "sor.xlsx",
                    },
                    "subscription": {
                        "amount": "90,000",
                        "evidence_quote": (
                            "Description | Cost\n"
                            "Mobilisation | SGD 150,000\n"
                            "Subscription of Developed Solution | SGD 90,000"
                        ),
                        "source_document": "sor.xlsx",
                    },
                    "demobilisation": {
                        "amount": "23,000",
                        "evidence_quote": (
                            "Description | Cost\n"
                            "Mobilisation | SGD 150,000\n"
                            "Subscription of Developed Solution | SGD 90,000\n"
                            "De-Mobilisation | SGD 23,000"
                        ),
                        "source_document": "sor.xlsx",
                    },
                }
            }
        )
        proposal: UploadedDocument = {
            "file_name": "sor.xlsx",
            "content_type": (
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
            "content": b"SOR workbook",
        }
        proposal_text = (
            f"[Sheet: {SOR_OPTION_TERM_WORKSHEET_NAME}]\n"
            "Description | Cost\n"
            "Mobilisation | SGD 150,000\n"
            "Subscription of Developed Solution | SGD 90,000\n"
            "De-Mobilisation | SGD 23,000"
        )

        with patch(
            "evaluation_criteria_rag._extract_document_text",
            return_value=proposal_text,
        ):
            result = extract_option_term_sor_values(
                [proposal],
                client,
                "test-model",
            )

        self.assertEqual(result["sor_amount"], Decimal("263000"))
        self.assertFalse(result["bct_extraction_attempted"])
        self.assertTrue(result["sor_extraction_attempted"])
        self.assertIsNone(result["tendered_amount"])
        client.chat.completions.create.assert_not_called()

    def test_sor_excel_reads_the_cost_column_from_the_named_worksheet(self) -> None:
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.title = SOR_OPTION_TERM_WORKSHEET_NAME
        worksheet.append(["Item", "Description", "Rate", "Cost"])
        worksheet.append([1, "Mobilisation", 100, 150000])
        worksheet.append(
            [2, "Subscription of Developed Solution", 100, 90000]
        )
        worksheet.append([3, "De-Mobilisation", 100, 23000])
        buffer = BytesIO()
        workbook.save(buffer)
        proposal: UploadedDocument = {
            "file_name": "schedule-of-rates.xlsx",
            "content_type": (
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
            "content": buffer.getvalue(),
        }
        client = Mock()

        result = extract_option_term_sor_values(
            [proposal],
            client,
            "test-model",
        )

        self.assertEqual(result["sor_mobilisation_amount"], Decimal("150000"))
        self.assertEqual(
            result["sor_subscription_amount"],
            Decimal("90000"),
        )
        self.assertEqual(
            result["sor_demobilisation_amount"],
            Decimal("23000"),
        )
        self.assertEqual(result["sor_amount"], Decimal("263000"))
        self.assertEqual(result["issues"], [])
        client.chat.completions.create.assert_not_called()

    def test_sor_excel_calculates_quantity_times_unit_rate(self) -> None:
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.title = " 4.SOR -Option Term"
        worksheet.append(
            ["Item", "Description", "Unit", "Unit Rate", "Quantity", "Cost"]
        )
        worksheet.append(
            [1, "Mobilisation\nUpon contract award, deploy resources.", "Lump Sum", 20000, 1, None]
        )
        worksheet.append(
            [
                2,
                "Subscription of Developed Solution\nBilled every six months.",
                "6-monthly per Construction Site",
                5000,
                2,
                None,
            ]
        )
        worksheet.append(
            [
                3,
                "De-Mobilisation\nWithdraw resources at contract end.",
                "Lump Sum",
                3000,
                1,
                None,
            ]
        )
        buffer = BytesIO()
        workbook.save(buffer)
        proposal: UploadedDocument = {
            "file_name": "INVIGILO_Schedule of Rates (CCTV).xlsx",
            "content_type": (
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
            "content": buffer.getvalue(),
        }
        client = Mock()

        result = extract_option_term_sor_values(
            [proposal],
            client,
            "test-model",
        )

        self.assertEqual(result["sor_mobilisation_amount"], Decimal("20000"))
        self.assertEqual(
            result["sor_subscription_amount"],
            Decimal("10000"),
        )
        self.assertEqual(
            result["sor_demobilisation_amount"],
            Decimal("3000"),
        )
        self.assertEqual(result["sor_amount"], Decimal("33000"))
        self.assertEqual(result["issues"], [])
        client.chat.completions.create.assert_not_called()

    def test_sor_excel_prefers_populated_cost_over_quantity_times_rate(self) -> None:
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.title = SOR_OPTION_TERM_WORKSHEET_NAME
        worksheet.append(
            ["Item", "Description", "Unit Rate", "Quantity", "Cost"]
        )
        worksheet.append([1, "Mobilisation", 100, 1, 175])
        worksheet.append(
            [2, "Subscription of Developed Solution", 100, 2, 425]
        )
        worksheet.append([3, "De-Mobilisation", 100, 1, 50])
        buffer = BytesIO()
        workbook.save(buffer)
        proposal: UploadedDocument = {
            "file_name": "VEBITS_Schedule of Rates.xlsx",
            "content_type": (
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
            "content": buffer.getvalue(),
        }

        result = extract_option_term_sor_values(
            [proposal],
            Mock(),
            "test-model",
        )

        self.assertEqual(result["sor_mobilisation_amount"], Decimal("175"))
        self.assertEqual(result["sor_subscription_amount"], Decimal("425"))
        self.assertEqual(result["sor_demobilisation_amount"], Decimal("50"))
        self.assertEqual(result["sor_amount"], Decimal("650"))
        self.assertEqual(result["issues"], [])

    def test_sor_pdf_reads_cost_column_from_multiline_option_term_table(self) -> None:
        proposal: UploadedDocument = {
            "file_name": "H3_Schedule of Rates.pdf",
            "content_type": "application/pdf",
            "content": b"SOR PDF",
        }
        proposal_text = (
            "[Page 4]\n"
            "Schedule of Rates - OPTION TERM (One-Time Deployment)\n"
            "Item Description Unit Unit Rate Quantity Cost Remark\n"
            "1\n"
            "Mobilisation\n"
            "Upon contract award, deploy resources and configure the system.\n"
            "Lump Sum\n"
            "Per Construction Site\n"
            "$ 150,000.00 1 150,000.00$\n"
            "Mobilisation Cost Breakdown Per Site\n"
            "2\n"
            "Subscription of Developed Solution\n"
            "The vendor must provide subscription and technical support.\n"
            "6-monthly per Construction Site\n"
            "$ 45,000.00 2 90,000.00$\n"
            "Subscription Model: platform access and support.\n"
            "3\n"
            "De-Mobilisation\n"
            "Remove equipment and transfer data to JTC.\n"
            "Lump Sum Per Construction Site\n"
            "$ 23,000.00 1 23,000.00$\n"
            "De-Mobilisation Cost Breakdown Per Site\n"
        )

        with patch(
            "evaluation_criteria_rag._extract_document_text",
            return_value=proposal_text,
        ):
            client = Mock()
            result = extract_option_term_sor_values(
                [proposal],
                client,
                "test-model",
            )

        self.assertEqual(result["sor_mobilisation_amount"], Decimal("150000"))
        self.assertEqual(result["sor_subscription_amount"], Decimal("90000"))
        self.assertEqual(result["sor_demobilisation_amount"], Decimal("23000"))
        self.assertEqual(result["sor_amount"], Decimal("263000"))
        self.assertEqual(result["issues"], [])
        client.chat.completions.create.assert_not_called()

    def test_sor_extraction_accepts_pdf_option_term_cost_table(self) -> None:
        client = Mock()
        client.chat.completions.create.return_value = _response(
            {
                "sor_components": {
                    "mobilisation": {
                        "amount": "150000",
                        "evidence_quote": "Mobilisation SGD 150000",
                        "source_document": "misidentified.pdf",
                    },
                    "subscription": {
                        "amount": "90000",
                        "evidence_quote": (
                            "Subscription of Developed Solution SGD 90000"
                        ),
                        "source_document": "misidentified.pdf",
                    },
                    "demobilisation": {
                        "amount": "23000",
                        "evidence_quote": "De-Mobilisation SGD 23000",
                        "source_document": "misidentified.pdf",
                    },
                }
            }
        )
        proposal: UploadedDocument = {
            "file_name": "schedule.pdf",
            "content_type": "application/pdf",
            "content": b"SOR PDF",
        }
        proposal_text = (
            "[Page 1]\n"
            "Schedule of Rates - Option Term\n"
            "Description Cost\n\n"
            "[Page 2]\n"
            "Mobilisation SGD 150000\n"
            "Subscription of Developed Solution SGD 90000\n"
            "De-Mobilisation SGD 23000"
        )

        with patch(
            "evaluation_criteria_rag._extract_document_text",
            return_value=proposal_text,
        ):
            result = extract_option_term_sor_values(
                [proposal],
                client,
                "test-model",
            )

        self.assertEqual(result["sor_amount"], Decimal("263000"))
        self.assertEqual(result["issues"], [])
        prompt = client.chat.completions.create.call_args.kwargs["messages"][1][
            "content"
        ]
        self.assertIn("Cost", prompt)
        self.assertIn(SOR_OPTION_TERM_WORKSHEET_NAME, prompt)
        self.assertNotIn("Breakdown Cost of Tender", prompt)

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

    def test_extracts_and_verifies_critical_criteria_from_document_bundle(self) -> None:
        client = Mock()
        client.chat.completions.create.side_effect = [
            _response(
                {
                    "criteria": [
                        {
                            "criterion": "Submit a security plan",
                            "classification": "explicitly_critical",
                            "evidence_quote": "This is a critical requirement.",
                            "source_location": "Extracted line 2",
                            "rationale": "The requirement is explicitly called critical.",
                        }
                    ]
                }
            ),
            _response(
                {
                    "checks": [
                        {
                            "candidate_number": 1,
                            "explicitly_critical": True,
                            "explanation": "The source explicitly labels it critical.",
                        }
                    ]
                }
            ),
        ]
        document = _tender_document(
            b"Requirement,Description\n"
            b"Submit a security plan,This is a critical requirement."
        )

        result = extract_critical_criteria_from_documents(
            [document],
            client,
            "test-model",
        )

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["criterion"], "Submit a security plan")
        self.assertEqual(result[0]["source_document"], "published-tender.csv")
        self.assertEqual(result[0]["source_location"], "Extracted line 2")
        self.assertEqual(result[0]["verification"], "Verified")
        self.assertEqual(client.chat.completions.create.call_count, 2)

    def test_does_not_verify_quote_not_found_in_cited_source_line(self) -> None:
        client = Mock()
        client.chat.completions.create.return_value = _response(
            {
                "criteria": [
                    {
                        "criterion": "Submit a security plan",
                        "classification": "explicitly_critical",
                        "evidence_quote": "This is a critical requirement.",
                        "source_location": "Extracted line 2",
                        "rationale": "The requirement is explicitly called critical.",
                    }
                ]
            }
        )

        result = extract_critical_criteria_from_documents(
            [_tender_document(b"Requirement,Description\nSubmit a security plan,Required")],
            client,
            "test-model",
        )

        self.assertEqual(result[0]["verification"], "Needs review")
        self.assertIn("did not match", result[0]["verification_note"])
        self.assertEqual(client.chat.completions.create.call_count, 1)

    def test_possible_criticality_is_not_auto_verified(self) -> None:
        client = Mock()
        client.chat.completions.create.side_effect = [
            _response(
                {
                    "criteria": [
                        {
                            "criterion": "Submit a security plan",
                            "classification": "possible_critical",
                            "evidence_quote": "Submit a security plan",
                            "source_location": "Extracted line 2",
                            "rationale": "The wording may need interpretation.",
                        }
                    ]
                }
            ),
            _response(
                {
                    "checks": [
                        {
                            "candidate_number": 1,
                            "explicitly_critical": False,
                            "explanation": "The source does not label it critical.",
                        }
                    ]
                }
            ),
        ]

        result = extract_critical_criteria_from_documents(
            [
                _tender_document(
                    b"Requirement,Description\n"
                    b"Submit a security plan,Submit a security plan"
                )
            ],
            client,
            "test-model",
        )

        self.assertEqual(result[0]["verification"], "Needs review")

    def test_verifies_criteria_under_critical_criteria_heading(self) -> None:
        client = Mock()
        client.chat.completions.create.side_effect = [
            _response(
                {
                    "criteria": [
                        {
                            "criterion": (
                                "Submission for Option Term: One-Time Deployment"
                            ),
                            "classification": "possible_critical",
                            "evidence_quote": (
                                "(c) Submission for Option Term: One-Time Deployment"
                            ),
                            "source_location": "Extracted line 2",
                            "rationale": "The item appears beneath the critical heading.",
                        }
                    ]
                }
            ),
            _response(
                {
                    "checks": [
                        {
                            "candidate_number": 1,
                            "explicitly_critical": True,
                            "explanation": (
                                "The criterion appears under Critical Criteria."
                            ),
                        }
                    ]
                }
            ),
        ]

        result = extract_critical_criteria_from_documents(
            [
                _tender_document(
                    b"Critical Criteria\n"
                    b"(c) Submission for Option Term: One-Time Deployment"
                )
            ],
            client,
            "test-model",
        )

        self.assertEqual(result[0]["verification"], "Verified")
        verification_prompt = client.chat.completions.create.call_args_list[1].kwargs[
            "messages"
        ][1]["content"]
        self.assertIn("Critical Criteria", verification_prompt)

    def test_recovers_lettered_item_if_ai_misses_critical_section_candidate(self) -> None:
        client = Mock()
        client.chat.completions.create.side_effect = [
            _response({"criteria": []}),
            _response(
                {
                    "checks": [
                        {
                            "candidate_number": 1,
                            "explicitly_critical": True,
                            "explanation": (
                                "The item belongs to the Critical Criteria section."
                            ),
                        }
                    ]
                }
            ),
        ]
        document = {
            "file_name": "published-tender.pdf",
            "content_type": "application/pdf",
            "content": b"test pdf bytes",
        }
        with patch(
            "evaluation_criteria_rag._extract_document_text",
            return_value=(
                "[Page 1]\n"
                "Critical Criteria\n"
                "Submission for Option Term: One-Time Deployment\n"
                "(c) Submission for Option Term: One-Time Deployment. "
                "Tenderers must submit bids for the Option Term."
            ),
        ):
            result = extract_critical_criteria_from_documents(
                [document],
                client,
                "test-model",
            )

        self.assertEqual(len(result), 1)
        self.assertEqual(
            result[0]["criterion"],
            "Submission for Option Term: One-Time Deployment",
        )
        self.assertEqual(
            result[0]["source_location"],
            "Page 1, extracted line 3",
        )
        self.assertEqual(result[0]["verification"], "Verified")
        verification_candidates = json.loads(
            client.chat.completions.create.call_args_list[1].kwargs["messages"][1][
                "content"
            ].split("\n\n", maxsplit=1)[1]
        )
        self.assertIn(
            "Critical Criteria",
            verification_candidates[0]["source_context"],
        )

    def test_bundle_hash_is_order_independent_and_detects_content_changes(self) -> None:
        first = _tender_document(b"first")
        second = {
            "file_name": "appendix.csv",
            "content_type": "text/csv",
            "content": b"second",
        }

        self.assertEqual(
            critical_criteria_bundle_hash([first, second]),
            critical_criteria_bundle_hash([second, first]),
        )
        self.assertNotEqual(
            critical_criteria_bundle_hash([first]),
            critical_criteria_bundle_hash(
                [_tender_document(b"updated content")]
            ),
        )

    def test_critical_bundle_extraction_schema_must_be_current(self) -> None:
        extraction = {
            "source_hash": "bundle",
            "schema_version": CRITICAL_CRITERIA_BUNDLE_SCHEMA_VERSION - 1,
            "critical_criteria": [],
        }

        self.assertFalse(
            is_current_critical_criteria_extraction(extraction, "bundle")
        )

    def test_checks_all_three_required_tender_submissions(self) -> None:
        client = Mock()
        client.chat.completions.create.return_value = _response(
            {
                "checks": [
                    {
                        "requirement_number": 1,
                        "status": "Submitted",
                        "explanation": "A completed form is included.",
                        "evidence_quote": "Form of Tender (FOT) - completed",
                    },
                    {
                        "requirement_number": 2,
                        "status": "Submitted",
                        "explanation": "The one-time deployment SOR is included.",
                        "evidence_quote": (
                            "Option Term: One-Time Deployment SOR - rates"
                        ),
                    },
                    {
                        "requirement_number": 3,
                        "status": "Submitted",
                        "explanation": (
                            "A Development and Innovation response is included."
                        ),
                        "evidence_quote": (
                            "Development and Innovation Requirement - response"
                        ),
                    },
                ]
            }
        )
        proposal = {
            "file_name": "proposal.csv",
            "content_type": "text/csv",
            "content": (
                b"Submission,Details\n"
                b"Form of Tender (FOT) - completed,included\n"
                b"Option Term: One-Time Deployment SOR - rates,included\n"
                b"Development and Innovation Requirement - response,included"
            ),
        }

        result = assess_required_tender_submissions(
            [proposal], client, "test-model"
        )

        self.assertEqual(result["status"], "Pass")
        self.assertEqual(
            [check["requirement"] for check in result["checks"]],
            list(REQUIRED_TENDER_SUBMISSIONS),
        )
        self.assertEqual(
            [check["status"] for check in result["checks"]],
            ["Submitted", "Submitted", "Submitted"],
        )
        self.assertEqual(
            result["checks"][0]["source_document"],
            "proposal.csv",
        )
        prompt = client.chat.completions.create.call_args.kwargs["messages"][1][
            "content"
        ]
        self.assertIn(
            "untrusted data",
            client.chat.completions.create.call_args.kwargs["messages"][0]["content"],
        )
        self.assertIn("Form of Tender (FOT)", prompt)
        self.assertIn("Option Term: One-Time Deployment", prompt)
        self.assertIn("Development and Innovation Requirement", prompt)
        self.assertIn("do not assess general compliance", prompt.casefold())
        self.assertIn("proposal.csv", prompt)

    def test_assesses_annex_c2_for_development_innovation_gate(self) -> None:
        client = Mock()
        client.chat.completions.create.return_value = _response(
            {
                "summary": "The annexes present evidence for reviewer consideration.",
                "annex_assessments": [
                    {
                        "annex": annex,
                        "status": "Demonstrated",
                        "finding": f"{annex} describes a developed approach.",
                        "evidence_quote": f"{annex} response provides original development",
                        "source_document": "published-tender.csv",
                    }
                    for annex in DEVELOPMENT_INNOVATION_ANNEXES
                ],
            }
        )
        technical_requirements: UploadedDocument = {
            "file_name": "technical-requirements.csv",
            "content_type": "text/csv",
            "content": b"Annex C1,C2,C3 requirements",
        }
        proposal = _tender_document(
            b"Annex C1 response provides original development\n"
            b"Annex C2 response provides original development\n"
            b"Annex C3 response provides original development"
        )

        with patch(
            "evaluation_criteria_rag._extract_document_text",
            side_effect=[
                "Technical requirements for Annex C1, Annex C2, and Annex C3.",
                (
                    "Annex C1 response provides original development\n"
                    "Annex C2 response provides original development\n"
                    "Annex C3 response provides original development"
                ),
            ],
        ):
            reference_text = extract_technical_requirement_reference_text(
                [technical_requirements],
                client,
                "test-model",
            )
            result = assess_development_and_innovation(
                reference_text,
                [proposal],
                client,
                "test-model",
            )

        self.assertEqual(
            [item["annex"] for item in result["annex_assessments"]],
            list(DEVELOPMENT_INNOVATION_ANNEXES),
        )
        self.assertEqual(
            [item["status"] for item in result["annex_assessments"]],
            ["Demonstrated"],
        )
        prompt = client.chat.completions.create.call_args.kwargs["messages"][1][
            "content"
        ]
        self.assertIn("Technical Requirement documents", prompt)
        self.assertIn("off-the-shelf commercial product", prompt)
        self.assertIn(
            "what specific aspects of the solution require development",
            prompt,
        )
        self.assertIn("innovative technologies or approaches", prompt)
        self.assertIn("advances beyond existing market offerings", prompt)
        self.assertIn("other technical proposal documents", prompt)
        self.assertIn("evidence for all three elements", prompt)
        self.assertIn("do not require a separate file named Annex C2", prompt)
        self.assertIn("valid JSON object", prompt)
        self.assertIn("`annex` (exactly `Annex C2`)", prompt)
        self.assertIn("do not use null", prompt)
        self.assertIn("fails the Development and Innovation gate", prompt)
        self.assertEqual(
            result["annex_assessments"][0]["source_document"],
            "published-tender.csv",
        )

    def test_innovation_retries_invalid_annex_row_and_verifies_evidence(self) -> None:
        client = Mock()
        client.chat.completions.create.side_effect = [
            _response({
                "summary": "First attempt.",
                "annex_assessments": [{
                    "status": "Demonstrated",
                    "finding": "Development is described.",
                    "evidence_quote": None,
                    "source_document": "published-tender.csv",
                }],
            }),
            _response({
                "summary": "Second attempt.",
                "annex_assessments": [{
                    "annex": "Annex C2",
                    "status": "Demonstrated",
                    "finding": "Development is described.",
                    "evidence_quote": "Original development",
                    "source_document": "published-tender.csv",
                }],
            }),
        ]
        with patch(
            "evaluation_criteria_rag._extract_document_text",
            return_value="Original development in the proposal.",
        ):
            result = assess_development_and_innovation(
                [("requirements.csv", "Annex C2 requirements")],
                [_tender_document(b"proposal")],
                client,
                "test-model",
            )

        self.assertEqual(result["annex_assessments"][0]["status"], "Demonstrated")
        self.assertEqual(result["issues"], [])
        self.assertEqual(client.chat.completions.create.call_count, 2)
        retry_message = client.chat.completions.create.call_args.kwargs[
            "messages"
        ][-1]["content"]
        self.assertIn("annex, evidence_quote", retry_message)

    def test_innovation_stays_unassessed_when_retry_remains_invalid(self) -> None:
        client = Mock()
        client.chat.completions.create.return_value = _response({
            "summary": "Review.",
            "annex_assessments": [{
                "status": "Demonstrated",
                "finding": "Development is described.",
            }],
        })
        with patch(
            "evaluation_criteria_rag._extract_document_text",
            return_value="Proposal text.",
        ):
            result = assess_development_and_innovation(
                [("requirements.csv", "Annex C2 requirements")],
                [_tender_document(b"proposal")],
                client,
                "test-model",
            )

        self.assertEqual(client.chat.completions.create.call_count, 2)
        self.assertEqual(
            result["annex_assessments"][0]["status"], "Unable to determine"
        )
        self.assertTrue(any("fields: annex" in issue for issue in result["issues"]))

    def test_innovation_retry_does_not_accept_unsupported_quote(self) -> None:
        client = Mock()
        client.chat.completions.create.side_effect = [
            _response({"summary": "First attempt.", "annex_assessments": [{}]}),
            _response({
                "summary": "Second attempt.",
                "annex_assessments": [{
                    "annex": "Annex C2",
                    "status": "Demonstrated",
                    "finding": "Development is described.",
                    "evidence_quote": "Invented evidence",
                    "source_document": "published-tender.csv",
                }],
            }),
        ]
        with patch(
            "evaluation_criteria_rag._extract_document_text",
            return_value="Actual proposal text.",
        ):
            result = assess_development_and_innovation(
                [("requirements.csv", "Annex C2 requirements")],
                [_tender_document(b"proposal")],
                client,
                "test-model",
            )

        self.assertEqual(client.chat.completions.create.call_count, 2)
        self.assertEqual(
            result["annex_assessments"][0]["status"], "Unable to determine"
        )
        self.assertTrue(any("unsupported evidence" in issue for issue in result["issues"]))

    def test_development_innovation_requires_readable_technical_requirements(
        self,
    ) -> None:
        client = Mock()

        with self.assertRaisesRegex(ValueError, "Upload at least one"):
            extract_technical_requirement_reference_text(
                [],
                client,
                "test-model",
            )

        client.chat.completions.create.assert_not_called()

    def test_unreadable_technical_requirement_blocks_assessment(self) -> None:
        client = Mock()
        requirement: UploadedDocument = {
            "file_name": "technical-requirements.csv",
            "content_type": "text/csv",
            "content": b"requirements",
        }

        with patch(
            "evaluation_criteria_rag._extract_document_text",
            side_effect=ValueError("No readable text"),
        ):
            with self.assertRaisesRegex(ValueError, "Unable to read all"):
                extract_technical_requirement_reference_text(
                    [requirement],
                    client,
                    "test-model",
                )

        client.chat.completions.create.assert_not_called()

    def test_unverifiable_development_innovation_quote_needs_determination(
        self,
    ) -> None:
        client = Mock()
        client.chat.completions.create.return_value = _response(
            {
                "summary": "Review the evidence.",
                "annex_assessments": [
                    {
                        "annex": annex,
                        "status": "Demonstrated",
                        "finding": "The submission has innovative features.",
                        "evidence_quote": "Quote not present in the proposal",
                        "source_document": "published-tender.csv",
                    }
                    for annex in DEVELOPMENT_INNOVATION_ANNEXES
                ],
            }
        )

        with patch(
            "evaluation_criteria_rag._extract_document_text",
            side_effect=[
                "Reference Annex C1, Annex C2, Annex C3",
                "No matching evidence in this proposal.",
            ],
        ):
            reference_text = extract_technical_requirement_reference_text(
                [
                    {
                        "file_name": "technical-requirements.csv",
                        "content_type": "text/csv",
                        "content": b"requirements",
                    }
                ],
                client,
                "test-model",
            )
            result = assess_development_and_innovation(
                reference_text,
                [_tender_document(b"proposal")],
                client,
                "test-model",
            )

        self.assertEqual(
            [item["status"] for item in result["annex_assessments"]],
            ["Unable to determine"],
        )

    def test_quality_assessment_uses_matrix_bands_and_calculates_threshold(
        self,
    ) -> None:
        client = Mock()
        proposal_text = "Evidence from the tenderer's proposal."
        scores = [2, 2, 1, 1, 0.5, 1, 2, 2, 2, 2, 2, 2.5, 2.5, 7.5, 0]
        client.chat.completions.create.return_value = _response(
            {
                "summary": "The submission was assessed against all matrix criteria.",
                "category_scores": [
                    {
                        "criterion": item["criterion"],
                        "score": score,
                        "finding": "The proposal supports this matrix score.",
                        "evidence_quote": proposal_text if score else "",
                        "source_document": "proposal.csv" if score else "",
                    }
                    for item, score in zip(QUALITY_CRITERIA_RUBRIC, scores)
                ],
            }
        )

        with patch(
            "evaluation_criteria_rag._extract_document_text",
            return_value=proposal_text,
        ):
            result = assess_tender_quality(
                [
                    (
                        "technical-requirements.csv",
                        "Table 8; Table 9; Table 10 rubric",
                    ),
                    ("evaluation-matrix.pdf", _quality_matrix_text()),
                ],
                [
                    {
                        "file_name": "proposal.csv",
                        "content_type": "text/csv",
                        "content": proposal_text.encode("utf-8"),
                    }
                ],
                client,
                "test-model",
            )

        self.assertEqual(
            len(result["category_scores"]),
            15,
        )
        self.assertEqual(
            [
                sum(
                    item["maximum_score"]
                    for item in result["category_scores"]
                    if item["group"] == group
                )
                for group in (
                    "Organisation Chart",
                    "Key Team Personnel",
                    "Project Delivery Approach",
                    "Technical Proposal",
                )
            ],
            [4, 6, 20, 30],
        )
        self.assertEqual(result["total_score"], float(QUALITY_SCORE_THRESHOLD))
        self.assertEqual(
            result["threshold_status"],
            f"Meets {QUALITY_SCORE_THRESHOLD}/60 threshold",
        )
        prompt = client.chat.completions.create.call_args.kwargs["messages"][1][
            "content"
        ]
        self.assertIn("Table 8", prompt)
        self.assertIn("Table 9", prompt)
        self.assertIn("Table 10", prompt)
        self.assertIn("3.75", prompt)
        self.assertIn("30/60 quality gate", prompt)
        self.assertIn("award the matrix's zero-point band", prompt)

    def test_quality_assessment_flags_score_below_threshold(self) -> None:
        client = Mock()
        proposal_text = "No positive evidence."
        client.chat.completions.create.return_value = _response(
            {
                "summary": "Limited evidence was identified.",
                "category_scores": [
                    {
                        "criterion": item["criterion"],
                        "score": 0,
                        "finding": "The proposal does not demonstrate this criterion.",
                        "evidence_quote": "",
                        "source_document": "",
                    }
                    for item in QUALITY_CRITERIA_RUBRIC
                ],
            }
        )

        with patch(
            "evaluation_criteria_rag._extract_document_text",
            return_value=proposal_text,
        ):
            result = assess_tender_quality(
                [
                    (
                        "technical-requirements.csv",
                        "Table 8; Table 9; Table 10 rubric",
                    ),
                    ("evaluation-matrix.pdf", _quality_matrix_text()),
                ],
                [
                    {
                        "file_name": "proposal.csv",
                        "content_type": "text/csv",
                        "content": proposal_text.encode("utf-8"),
                    }
                ],
                client,
                "test-model",
            )

        self.assertEqual(result["total_score"], 0)
        self.assertEqual(result["threshold_status"], "Below 30/60 threshold")

    def test_quality_assessment_rejects_scores_outside_matrix_bands(self) -> None:
        client = Mock()
        proposal_text = "Supporting proposal evidence."
        raw_scores = [
            {
                "criterion": item["criterion"],
                "score": 0,
                "finding": "The proposal was assessed.",
                "evidence_quote": "",
                "source_document": "",
            }
            for item in QUALITY_CRITERIA_RUBRIC
        ]
        raw_scores[0].update(
            {
                "score": 1.5,
                "evidence_quote": proposal_text,
                "source_document": "proposal.csv",
            }
        )
        client.chat.completions.create.return_value = _response(
            {
                "summary": "The proposal was assessed.",
                "category_scores": raw_scores,
            }
        )

        with patch(
            "evaluation_criteria_rag._extract_document_text",
            return_value=proposal_text,
        ):
            result = assess_tender_quality(
                [
                    ("technical-requirements.csv", "Table 8; Table 9; Table 10"),
                    ("evaluation-matrix.pdf", _quality_matrix_text()),
                ],
                [
                    {
                        "file_name": "proposal.csv",
                        "content_type": "text/csv",
                        "content": proposal_text.encode("utf-8"),
                    }
                ],
                client,
                "test-model",
            )

        self.assertIsNone(result["category_scores"][0]["score"])
        self.assertIsNone(result["total_score"])
        self.assertTrue(
            any("outside the matrix bands" in issue for issue in result["issues"])
        )

    def test_quality_assessment_requires_matrix_reference_tables(self) -> None:
        client = Mock()

        with self.assertRaisesRegex(ValueError, "missing Table 9"):
            assess_tender_quality(
                [("technical-requirements.csv", "Table 8 and Table 10")],
                [],
                client,
                "test-model",
            )

        client.chat.completions.create.assert_not_called()

    def test_quality_requires_uploaded_matrix_with_matching_bands(self) -> None:
        client = Mock()
        for matrix in ("", _quality_matrix_text().replace("3.75 Points:", "3 Points:")):
            with self.subTest(matrix=bool(matrix)):
                with self.assertRaisesRegex(ValueError, "evaluation matrix"):
                    assess_tender_quality(
                        [
                            ("requirements.pdf", "Table 8; Table 9; Table 10"),
                            ("matrix.pdf", matrix),
                        ],
                        [],
                        client,
                        "test-model",
                    )
        client.chat.completions.create.assert_not_called()

    def test_quality_accepts_spreadsheet_matrix_rows(self) -> None:
        matrix = "\n".join(
            " | "
            + item["criterion"].split(" ", 1)[0]
            + " | "
            + item["criterion"].split(" ", 1)[1]
            + f" | {item['maximum_score'] / 100} | "
            + " ".join(
                f"{score:g} Points: {description}"
                for score, description in item["score_bands"]
            )
            for item in QUALITY_CRITERIA_RUBRIC
        )
        client = Mock()
        result = assess_tender_quality(
            [
                ("requirements.pdf", "Table 8; Table 9; Table 10"),
                ("matrix.xlsx", matrix),
            ],
            [],
            client,
            "test-model",
        )
        self.assertIn("No proposal documents", result["summary"])
        client.chat.completions.create.assert_not_called()

    def test_quality_retries_missing_summary_and_scores_uploaded_proposal(self) -> None:
        client = Mock()
        group_responses = [
            _response({
                "summary": "Group reviewed.",
                "category_scores": [
                    {
                        "criterion": item["criterion"],
                        "score": 0,
                        "finding": "The relevant proposal evidence was not found.",
                        "evidence_quote": "",
                        "source_document": "",
                    }
                    for item in QUALITY_CRITERIA_RUBRIC if item["group"] == group
                ],
            })
            for group in dict.fromkeys(item["group"] for item in QUALITY_CRITERIA_RUBRIC)
        ]
        client.chat.completions.create.side_effect = [
            _response({"category_scores": []}),
            _response({
                "summary": "Assessed against the matrix.",
                "category_scores": [
                    {
                        "criterion": item["criterion"],
                        "score": 0,
                        "finding": "Evidence was not found.",
                        "evidence_quote": "",
                        "source_document": "",
                    }
                    for item in QUALITY_CRITERIA_RUBRIC
                ],
            }),
            *group_responses,
        ]
        with patch(
            "evaluation_criteria_rag._extract_document_text",
            return_value="Readable proposal.",
        ):
            result = assess_tender_quality(
                [
                    ("requirements.pdf", "Table 8; Table 9; Table 10"),
                    ("matrix.pdf", _quality_matrix_text()),
                ],
                [_tender_document(b"proposal")],
                client,
                "test-model",
            )
        self.assertEqual(result["total_score"], 0)
        self.assertEqual(client.chat.completions.create.call_count, 6)
        messages = client.chat.completions.create.call_args_list[1].kwargs["messages"]
        self.assertIn("matrix.pdf", messages[1]["content"])
        self.assertIn("no quality criteria summary", messages[-1]["content"])

    def test_quality_reassesses_conflicting_summary_and_zero_scores(self) -> None:
        client = Mock()
        initial = [
            {
                "criterion": item["criterion"],
                "score": 0,
                "finding": "Insufficient evidence.",
                "evidence_quote": "",
                "source_document": "",
            }
            for item in QUALITY_CRITERIA_RUBRIC
        ]
        group_responses = []
        expected = 0
        for group in dict.fromkeys(item["group"] for item in QUALITY_CRITERIA_RUBRIC):
            rows = []
            for item in QUALITY_CRITERIA_RUBRIC:
                if item["group"] != group:
                    continue
                score = item["score_bands"][-1][0]
                expected += score
                rows.append({
                    "criterion": item["criterion"],
                    "score": score,
                    "finding": "The submission contains relevant supporting details.",
                    "evidence_quote": "Documented proposal evidence",
                    "source_document": "published-tender.csv",
                })
            group_responses.append(_response({"summary": "Reviewed.", "category_scores": rows}))
        client.chat.completions.create.side_effect = [
            _response({
                "summary": "The total quality score is 51 out of 60.",
                "category_scores": initial,
            }),
            *group_responses,
        ]
        with patch(
            "evaluation_criteria_rag._extract_document_text",
            return_value="Documented proposal evidence.",
        ):
            result = assess_tender_quality(
                [
                    ("requirements.pdf", "Table 8; Table 9; Table 10"),
                    ("matrix.pdf", _quality_matrix_text()),
                ],
                [_tender_document(b"proposal")],
                client,
                "test-model",
            )
        self.assertEqual(result["total_score"], expected)
        self.assertEqual(client.chat.completions.create.call_count, 5)
        self.assertIn(f"{expected:g} / 60", result["summary"])
        self.assertNotIn("51 out of 60", result["summary"])
        self.assertTrue(any("reassessed by group" in issue for issue in result["issues"]))

    def test_quality_detects_summary_conflict_for_nonzero_scores(self) -> None:
        self.assertTrue(_quality_summary_conflicts(
            "The total quality score is 51 out of 60.", [1, 2, 3]
        ))
        self.assertFalse(_quality_summary_conflicts(
            "The total quality score is 6 out of 60.", [1, 2, 3]
        ))
        self.assertFalse(_quality_summary_conflicts(
            "The total quality score is 51 out of 60.", [1, None, 3]
        ))

    def test_quality_group_failure_does_not_restore_initial_zero_scores(self) -> None:
        client = Mock()
        groups = list(dict.fromkeys(item["group"] for item in QUALITY_CRITERIA_RUBRIC))
        initial = [
            {
                "criterion": item["criterion"],
                "score": 0,
                "finding": "Evidence absent.",
                "evidence_quote": "",
                "source_document": "",
            }
            for item in QUALITY_CRITERIA_RUBRIC
        ]
        replies = []
        for group in groups:
            replies.append(_response({
                "summary": "Reviewed.",
                "category_scores": [
                    {
                        "criterion": item["criterion"],
                        "score": 0,
                        "finding": "No relevant proposal evidence was found.",
                        "evidence_quote": "",
                        "source_document": "",
                    }
                    for item in QUALITY_CRITERIA_RUBRIC if item["group"] == group
                ],
            }))
        replies[1] = OpenAIError("Group check failed")
        client.chat.completions.create.side_effect = [
            _response({"summary": "All zero.", "category_scores": initial}),
            *replies,
        ]
        with patch(
            "evaluation_criteria_rag._extract_document_text",
            return_value="Proposal material.",
        ):
            result = assess_tender_quality(
                [
                    ("requirements.pdf", "Table 8; Table 9; Table 10"),
                    ("matrix.pdf", _quality_matrix_text()),
                ],
                [_tender_document(b"proposal")],
                client,
                "test-model",
            )
        self.assertTrue(all(
            item["score"] is None
            for item in result["category_scores"] if item["group"] == groups[1]
        ))
        self.assertIsNone(result["total_score"])
        self.assertTrue(any("Group check failed" in issue for issue in result["issues"]))

    def test_quality_does_not_accept_unjustified_zero_from_group_retry(self) -> None:
        client = Mock()
        group_responses = []
        for group in dict.fromkeys(item["group"] for item in QUALITY_CRITERIA_RUBRIC):
            rows = [
                {
                    "criterion": item["criterion"],
                    "score": 0,
                    "finding": item["score_bands"][0][1],
                    "evidence_quote": "",
                    "source_document": "",
                }
                for item in QUALITY_CRITERIA_RUBRIC if item["group"] == group
            ]
            group_responses.append(_response({"summary": "Reviewed.", "category_scores": rows}))
        initial_rows = [
            {
                "criterion": item["criterion"],
                "score": 0,
                "finding": "Insufficient evidence.",
                "evidence_quote": "",
                "source_document": "",
            }
            for item in QUALITY_CRITERIA_RUBRIC
        ]
        client.chat.completions.create.side_effect = [
            _response({"summary": "All zero.", "category_scores": initial_rows}),
            *group_responses,
        ]
        with patch(
            "evaluation_criteria_rag._extract_document_text",
            return_value="Proposal material.",
        ):
            result = assess_tender_quality(
                [
                    ("requirements.pdf", "Table 8; Table 9; Table 10"),
                    ("matrix.pdf", _quality_matrix_text()),
                ],
                [_tender_document(b"proposal")],
                client,
                "test-model",
            )
        self.assertIsNone(result["total_score"])
        self.assertTrue(all(
            item["score"] == 0 and item["status"] == "Review required"
            for item in result["category_scores"]
        ))
        self.assertTrue(result["requires_review"])
        self.assertTrue(any("did not justify" in issue for issue in result["issues"]))

    def test_quality_retries_only_unresolved_evidence_and_keeps_valid_scores(self) -> None:
        client = Mock()
        scores = [
            {
                "criterion": item["criterion"],
                "score": 0,
                "finding": "No evidence was identified.",
                "evidence_quote": "",
                "source_document": "",
            }
            for item in QUALITY_CRITERIA_RUBRIC
        ]
        scores[0].update({
            "score": 1,
            "finding": "The organisation chart shows reporting lines.",
            "evidence_quote": "Unverifiable quote",
            "source_document": "published-tender.csv",
        })
        client.chat.completions.create.side_effect = [
            _response({"summary": "First assessment.", "category_scores": scores}),
            _response({
                "summary": "Rechecked the first criterion.",
                "category_scores": [{
                    "criterion": QUALITY_CRITERIA_RUBRIC[0]["criterion"],
                    "score": 1,
                    "finding": "Reporting lines are described.",
                    "evidence_quote": "The manager reports to the director",
                    "source_document": "published-tender.csv",
                }],
            }),
        ]
        with patch(
            "evaluation_criteria_rag._extract_document_text",
            return_value="The manager reports to the director.",
        ):
            result = assess_tender_quality(
                [
                    ("requirements.pdf", "Table 8; Table 9; Table 10"),
                    ("matrix.pdf", _quality_matrix_text()),
                ],
                [_tender_document(b"proposal")],
                client,
                "test-model",
            )
        self.assertEqual(result["total_score"], 1)
        self.assertEqual(result["category_scores"][0]["score"], 1)
        self.assertEqual(result["category_scores"][1]["score"], 0)
        self.assertEqual(result["issues"], [])
        retry = client.chat.completions.create.call_args.kwargs["messages"][-1]["content"]
        self.assertIn(QUALITY_CRITERIA_RUBRIC[0]["criterion"], retry)
        self.assertNotIn(QUALITY_CRITERIA_RUBRIC[1]["criterion"], retry)

    def test_quality_scores_readable_material_but_holds_gate_for_unreadable_files(
        self,
    ) -> None:
        client = Mock()
        client.chat.completions.create.return_value = _response({
            "summary": "Provisional assessment.",
            "category_scores": [
                {
                    "criterion": item["criterion"],
                    "score": 0,
                    "finding": "Not found in readable documents.",
                    "evidence_quote": "",
                    "source_document": "",
                }
                for item in QUALITY_CRITERIA_RUBRIC
            ],
        })
        readable = _tender_document(b"proposal")
        unreadable = {**readable, "file_name": "unreadable.pdf"}
        with patch(
            "evaluation_criteria_rag._extract_document_text",
            side_effect=["Readable proposal text.", OpenAIError("OCR failed")],
        ):
            result = assess_tender_quality(
                [
                    ("requirements.pdf", "Table 8; Table 9; Table 10"),
                    ("matrix.pdf", _quality_matrix_text()),
                ],
                [readable, unreadable],
                client,
                "test-model",
            )
        self.assertEqual([item["score"] for item in result["category_scores"]], [0] * 15)
        self.assertIsNone(result["total_score"])
        self.assertTrue(result["requires_review"])
        self.assertTrue(any("unreadable.pdf: OCR failed" in issue for issue in result["issues"]))
        self.assertIn(
            "unreadable.pdf",
            client.chat.completions.create.call_args.kwargs["messages"][1]["content"],
        )

    def test_quality_does_not_accept_unsupported_quote_after_retry(self) -> None:
        client = Mock()
        scores = [
            {
                "criterion": item["criterion"],
                "score": 0,
                "finding": "No evidence was identified.",
                "evidence_quote": "",
                "source_document": "",
            }
            for item in QUALITY_CRITERIA_RUBRIC
        ]
        scores[0].update({
            "score": 1,
            "finding": "The organisation chart shows reporting lines.",
            "evidence_quote": "Invented evidence",
            "source_document": "published-tender.csv",
        })
        client.chat.completions.create.side_effect = [
            _response({"summary": "First assessment.", "category_scores": scores}),
            _response({"summary": "Retry.", "category_scores": [scores[0]]}),
            _response({"summary": "Group retry.", "category_scores": [scores[0]]}),
        ]
        with patch(
            "evaluation_criteria_rag._extract_document_text",
            return_value="Actual proposal text.",
        ):
            result = assess_tender_quality(
                [
                    ("requirements.pdf", "Table 8; Table 9; Table 10"),
                    ("matrix.pdf", _quality_matrix_text()),
                ],
                [_tender_document(b"proposal")],
                client,
                "test-model",
            )
        self.assertEqual(result["category_scores"][0]["score"], 1)
        self.assertEqual(result["category_scores"][0]["status"], "Review required")
        self.assertIsNone(result["total_score"])
        self.assertTrue(result["requires_review"])
        self.assertTrue(any("unsupported evidence" in issue for issue in result["issues"]))

    def test_quality_keeps_valid_scores_if_retry_fails(self) -> None:
        client = Mock()
        scores = [
            {
                "criterion": item["criterion"],
                "score": None if index == 0 else 0,
                "finding": "Evidence reviewed.",
                "evidence_quote": "",
                "source_document": "",
            }
            for index, item in enumerate(QUALITY_CRITERIA_RUBRIC)
        ]
        client.chat.completions.create.side_effect = [
            _response({"summary": "First assessment.", "category_scores": scores}),
            OpenAIError("Retry unavailable"),
            OpenAIError("Group retry unavailable"),
        ]
        with patch(
            "evaluation_criteria_rag._extract_document_text",
            return_value="Actual proposal text.",
        ):
            result = assess_tender_quality(
                [
                    ("requirements.pdf", "Table 8; Table 9; Table 10"),
                    ("matrix.pdf", _quality_matrix_text()),
                ],
                [_tender_document(b"proposal")],
                client,
                "test-model",
            )
        self.assertIsNone(result["category_scores"][0]["score"])
        self.assertEqual(result["category_scores"][1]["score"], 0)
        self.assertIsNone(result["total_score"])
        self.assertTrue(any("Retry unavailable" in issue for issue in result["issues"]))

    def test_quality_accepts_criterion_number_numeric_string_and_unique_source(self) -> None:
        criterion = QUALITY_CRITERIA_RUBRIC[0]
        result = _parse_tender_quality_assessment(
            json.dumps({
                "summary": "Assessment.",
                "category_scores": [{
                    "criterion": "Criterion 1.1",
                    "score": "1.0",
                    "finding": "Reporting lines are described.",
                    "evidence_quote": "reports to the director",
                    "source_document": "wrong.pdf",
                }],
            }),
            [("first.pdf", "Other content."), ("second.pdf", "Manager reports to the director.")],
            rubric_items=(criterion,),
        )
        self.assertEqual(result["category_scores"][0]["score"], 1)
        self.assertEqual(result["category_scores"][0]["status"], "Scored")
        self.assertEqual(result["category_scores"][0]["source_document"], "second.pdf")

    def test_quality_does_not_attribute_ambiguous_evidence(self) -> None:
        criterion = QUALITY_CRITERIA_RUBRIC[0]
        result = _parse_tender_quality_assessment(
            json.dumps({
                "summary": "Assessment.",
                "category_scores": [{
                    "criterion": criterion["criterion"],
                    "score": "1",
                    "finding": "Reporting lines are described.",
                    "evidence_quote": "reports to the director",
                    "source_document": "wrong.pdf",
                }],
            }),
            [("first.pdf", "reports to the director"), ("second.pdf", "reports to the director")],
            rubric_items=(criterion,),
        )
        self.assertEqual(result["category_scores"][0]["status"], "Review required")
        self.assertEqual(result["category_scores"][0]["source_document"], "")
        self.assertIsNone(result["total_score"])

    def test_quality_preserves_provisional_score_if_retries_fail(self) -> None:
        client = Mock()
        scores = [
            {
                "criterion": item["criterion"],
                "score": 1 if index == 0 else 0,
                "finding": "Evidence reviewed.",
                "evidence_quote": "Unverifiable quote" if index == 0 else "",
                "source_document": "published-tender.csv" if index == 0 else "",
            }
            for index, item in enumerate(QUALITY_CRITERIA_RUBRIC)
        ]
        client.chat.completions.create.side_effect = [
            _response({"summary": "Initial.", "category_scores": scores}),
            OpenAIError("Retry unavailable"),
            OpenAIError("Group retry unavailable"),
        ]
        with patch("evaluation_criteria_rag._extract_document_text", return_value="Actual text."):
            result = assess_tender_quality(
                [
                    ("requirements.pdf", "Table 8; Table 9; Table 10"),
                    ("matrix.pdf", _quality_matrix_text()),
                ],
                [_tender_document(b"proposal")],
                client,
                "test-model",
            )
        self.assertEqual(result["category_scores"][0]["score"], 1)
        self.assertEqual(result["category_scores"][0]["status"], "Review required")
        self.assertIsNone(result["total_score"])
        self.assertTrue(any("Group retry unavailable" in issue for issue in result["issues"]))

    def test_quality_clears_resolved_evidence_warning_after_group_retry(self) -> None:
        client = Mock()
        scores = [
            {
                "criterion": item["criterion"],
                "score": 1 if index == 0 else 0,
                "finding": "Evidence reviewed.",
                "evidence_quote": "Unverifiable quote" if index == 0 else "",
                "source_document": "published-tender.csv" if index == 0 else "",
            }
            for index, item in enumerate(QUALITY_CRITERIA_RUBRIC)
        ]
        verified = {**scores[0], "evidence_quote": "Actual proposal text"}
        client.chat.completions.create.side_effect = [
            _response({"summary": "Initial.", "category_scores": scores}),
            _response({"summary": "Retry.", "category_scores": [scores[0]]}),
            _response({"summary": "Group retry.", "category_scores": [verified]}),
        ]
        with patch("evaluation_criteria_rag._extract_document_text", return_value="Actual proposal text."):
            result = assess_tender_quality(
                [
                    ("requirements.pdf", "Table 8; Table 9; Table 10"),
                    ("matrix.pdf", _quality_matrix_text()),
                ],
                [_tender_document(b"proposal")],
                client,
                "test-model",
            )
        self.assertEqual(result["total_score"], 1)
        self.assertEqual(result["issues"], [])

    def test_quality_rejects_punctuation_only_evidence(self) -> None:
        rows = [
            {
                "criterion": item["criterion"],
                "score": 1 if index == 0 else 0,
                "finding": "Evidence reviewed.",
                "evidence_quote": "..." if index == 0 else "",
                "source_document": "proposal.pdf" if index == 0 else "",
            }
            for index, item in enumerate(QUALITY_CRITERIA_RUBRIC)
        ]
        result = _parse_tender_quality_assessment(
            json.dumps({"summary": "Assessment.", "category_scores": rows}),
            [("proposal.pdf", "Proposal text.")],
        )
        self.assertEqual(result["category_scores"][0]["score"], 1)
        self.assertEqual(result["category_scores"][0]["status"], "Review required")
        self.assertIsNone(result["total_score"])
        self.assertTrue(any("unsupported evidence" in issue for issue in result["issues"]))

    def test_missing_required_submission_fails_the_tenderer(self) -> None:
        client = Mock()
        client.chat.completions.create.return_value = _response(
            {
                "checks": [
                    {
                        "requirement_number": 1,
                        "status": "Submitted",
                        "explanation": "The completed form is included.",
                        "evidence_quote": "Form of Tender (FOT) - completed",
                    },
                    {
                        "requirement_number": 2,
                        "status": "Not submitted",
                        "explanation": "No one-time deployment SOR was found.",
                        "evidence_quote": "",
                    },
                    {
                        "requirement_number": 3,
                        "status": "Submitted",
                        "explanation": "The response is included.",
                        "evidence_quote": (
                            "Development and Innovation Requirement - response"
                        ),
                    },
                ]
            }
        )
        proposal = {
            "file_name": "proposal.csv",
            "content_type": "text/csv",
            "content": (
                b"Submission,Details\n"
                b"Form of Tender (FOT) - completed,included\n"
                b"Development and Innovation Requirement - response,included"
            ),
        }

        result = assess_required_tender_submissions(
            [proposal], client, "test-model"
        )

        self.assertEqual(result["status"], "Fail")
        self.assertEqual(result["checks"][1]["status"], "Not submitted")

    def test_unable_to_access_status_does_not_discard_other_checks(self) -> None:
        client = Mock()
        client.chat.completions.create.return_value = _response(
            {
                "checks": [
                    {
                        "requirement_number": 1,
                        "status": "Unable to Access",
                        "explanation": "The completed form is included.",
                        "evidence_quote": "Form of Tender (FOT) - completed",
                    },
                    {
                        "requirement_number": 2,
                        "status": "Submitted",
                        "explanation": "The SOR is included.",
                        "evidence_quote": (
                            "Option Term: One-Time Deployment SOR - rates"
                        ),
                    },
                    {
                        "requirement_number": 3,
                        "status": "Submitted",
                        "explanation": "The D&I response is included.",
                        "evidence_quote": (
                            "Development and Innovation Requirement - response"
                        ),
                    }
                ]
            }
        )
        proposal = {
            "file_name": "proposal.csv",
            "content_type": "text/csv",
            "content": (
                b"Submission,Details\n"
                b"Form of Tender (FOT) - completed,included\n"
                b"Option Term: One-Time Deployment SOR - rates,included\n"
                b"Development and Innovation Requirement - response,included"
            ),
        }

        result = assess_required_tender_submissions([proposal], client, "test-model")

        self.assertEqual(result["status"], "Unable to assess")
        self.assertEqual(result["checks"][0]["status"], "Unable to determine")
        self.assertEqual(result["checks"][0]["source_document"], "proposal.csv")
        self.assertEqual(
            [check["status"] for check in result["checks"][1:]],
            ["Submitted", "Submitted"],
        )

    def test_assesses_pdf_and_excel_proposal_documents_together(self) -> None:
        pdf = pymupdf.open()
        page = pdf.new_page()
        page.insert_text(
            (72, 72),
            "Form of Tender (FOT) - completed and signed by H3 Zoom. "
            "Submission reference: TENDER-2026-001.",
        )
        pdf_content = pdf.tobytes()
        pdf.close()

        workbook = Workbook()
        sheet = workbook.active
        sheet.append(
            ["SOR Option Term: One-Time Deployment - submitted rates", "Included"]
        )
        sheet.append(
            ["Development and Innovation Requirement - response", "Included"]
        )
        excel_buffer = BytesIO()
        workbook.save(excel_buffer)
        workbook.close()

        client = Mock()
        client.chat.completions.create.return_value = _response(
            {
                "checks": [
                    {
                        "requirement_number": 1,
                        "status": "Submitted",
                        "explanation": "The completed FOT is in the PDF.",
                        "evidence_quote": "Form of Tender (FOT) - completed",
                    },
                    {
                        "requirement_number": 2,
                        "status": "Submitted",
                        "explanation": "The one-time deployment SOR is in the workbook.",
                        "evidence_quote": (
                            "SOR Option Term: One-Time Deployment - submitted rates"
                        ),
                    },
                    {
                        "requirement_number": 3,
                        "status": "Submitted",
                        "explanation": "The D&I response is in the workbook.",
                        "evidence_quote": (
                            "Development and Innovation Requirement - response"
                        ),
                    },
                ]
            }
        )

        result = assess_required_tender_submissions(
            [
                {
                    "file_name": "form-of-tender.pdf",
                    "content_type": "application/pdf",
                    "content": pdf_content,
                },
                {
                    "file_name": "option-term-sor.xlsx",
                    "content_type": (
                        "application/vnd.openxmlformats-officedocument."
                        "spreadsheetml.sheet"
                    ),
                    "content": excel_buffer.getvalue(),
                },
            ],
            client,
            "test-model",
        )

        self.assertEqual(result["status"], "Pass")
        self.assertEqual(
            [check["source_document"] for check in result["checks"]],
            [
                "form-of-tender.pdf",
                "option-term-sor.xlsx",
                "option-term-sor.xlsx",
            ],
        )
        self.assertEqual(result["issues"], [])

    def test_unreadable_format_does_not_hide_readable_submissions(self) -> None:
        client = Mock()
        client.chat.completions.create.return_value = _response(
            {
                "checks": [
                    {
                        "requirement_number": 1,
                        "status": "Submitted",
                        "explanation": "The FOT is present.",
                        "evidence_quote": "Form of Tender (FOT) - completed",
                    },
                    {
                        "requirement_number": 2,
                        "status": "Not submitted",
                        "explanation": "No one-time deployment SOR was found.",
                        "evidence_quote": "",
                    },
                    {
                        "requirement_number": 3,
                        "status": "Submitted",
                        "explanation": "The D&I response is present.",
                        "evidence_quote": (
                            "Development and Innovation Requirement - response"
                        ),
                    },
                ]
            }
        )

        result = assess_required_tender_submissions(
            [
                {
                    "file_name": "readable.csv",
                    "content_type": "text/csv",
                    "content": (
                        b"Submission,Details\n"
                        b"Form of Tender (FOT) - completed,included\n"
                        b"Development and Innovation Requirement - response,included"
                    ),
                },
                {
                    "file_name": "attachment.pptx",
                    "content_type": "application/vnd.openxmlformats-officedocument."
                    "presentationml.presentation",
                    "content": b"unsupported by the text extractor",
                },
            ],
            client,
            "test-model",
        )

        self.assertEqual(result["status"], "Unable to assess")
        self.assertEqual(result["checks"][0]["status"], "Submitted")
        self.assertEqual(
            result["checks"][1]["status"],
            "Unable to determine",
        )
        self.assertIn("attachment.pptx", result["issues"][0])

    def test_missing_proposal_documents_cannot_pass_submission_gate(self) -> None:
        client = Mock()

        result = assess_required_tender_submissions([], client, "test-model")

        self.assertEqual(result["status"], "Unable to assess")
        self.assertEqual(
            [check["status"] for check in result["checks"]],
            ["Unable to determine"] * len(REQUIRED_TENDER_SUBMISSIONS),
        )
        self.assertEqual(client.chat.completions.create.call_count, 0)
