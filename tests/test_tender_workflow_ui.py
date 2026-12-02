from decimal import Decimal
from unittest import TestCase
from unittest.mock import Mock, patch

from streamlit.testing.v1 import AppTest

from evaluation_criteria_rag import QUALITY_CRITERIA_RUBRIC
from tender_workflow_ui import (
    _assessment_is_current,
    _append_tenderer_submission,
    _bct_price_summary_rows,
    _combined_price_summary_rows,
    _display_full_compliance,
    _display_option_term,
    _group_proposal_files,
    _option_term_eligibility_summary_rows,
    _option_term_eligible_tenderers,
    _render_assessment,
    _render_gate_review,
    _review_outcome,
    _render_price_and_results,
    _render_quality_stage,
    _run_quality_assessment,
    render_tender_workflow,
    _sor_price_summary_rows,
    _sor_results_pending,
    _sort_tenderers_by_bct_price,
    _tenderers_after_gates,
    _validate_quality_review,
)


class TenderWorkflowUiTests(TestCase):
    def test_debarment_selection_reruns_immediately_for_each_first_click(
        self,
    ) -> None:
        for initial_status, clicked_status in (
            (None, "Debarred"),
            ("Debarred", "Not Debarred"),
        ):
            with self.subTest(clicked_status=clicked_status):
                statuses = (
                    {"1": initial_status}
                    if initial_status is not None
                    else {}
                )
                session_state = {
                    "workflow_stage": 4,
                    "workflow_reference_documents": [
                        {"file_name": "reference.pdf", "content": b"reference"},
                    ],
                    "workflow_reference_hash": "reference-hash",
                    "workflow_confirmed_tenderers": [
                        {"S/N": 1, "Tenderers Name": "Tenderer"},
                    ],
                    "workflow_proposal_packages": {
                        1: {
                            "documents": [
                                {"file_name": "proposal.pdf", "content": b"proposal"},
                            ],
                        },
                    },
                    "workflow_proposal_hash": "proposal-hash",
                    "workflow_debarment": statuses,
                    "workflow_commercial": {
                        "assessments": {
                            "1": {"sor_amount": Decimal("100")},
                        },
                    },
                }
                columns = (Mock(), Mock())
                columns[0].button.return_value = clicked_status == "Debarred"
                columns[1].button.return_value = (
                    clicked_status == "Not Debarred"
                )

                with (
                    patch("tender_workflow_ui.st") as streamlit,
                    patch(
                        "tender_workflow_ui._bundle_hash",
                        return_value="reference-hash",
                    ),
                    patch(
                        "tender_workflow_ui._proposal_hash",
                        return_value="proposal-hash",
                    ),
                ):
                    streamlit.session_state = session_state
                    streamlit.button.return_value = False
                    streamlit.columns.return_value = columns
                    render_tender_workflow()

                self.assertEqual(statuses["1"], clicked_status)
                self.assertIn("workflow_commercial", session_state)
                self.assertEqual(
                    columns[0].button.call_args.kwargs["key"],
                    "workflow_debarment_1_debarred",
                )
                self.assertEqual(
                    columns[1].button.call_args.kwargs["key"],
                    "workflow_debarment_1_notdebarred",
                )
                self.assertEqual(
                    streamlit.dataframe.call_args.args[0],
                    [
                        {
                            "Tenderer": "Tenderer",
                            "Option Term total (SGD)": "100.00",
                            "Option Term price score (/10)": "10.00",
                        },
                    ],
                )
                streamlit.rerun.assert_called_once_with()

    def test_step3_allows_scored_tenderers_to_proceed_when_others_are_invalid(
        self,
    ) -> None:
        tenderers = [
            {"S/N": 1, "Tenderers Name": "Eligible"},
            {"S/N": 2, "Tenderers Name": "Invalid Option Term"},
        ]
        session_state = {
            "workflow_stage": 3,
            "workflow_reference_documents": [
                {"file_name": "reference.pdf", "content": b"reference"},
            ],
            "workflow_reference_hash": "reference-hash",
            "workflow_confirmed_tenderers": tenderers,
            "workflow_proposal_packages": {
                1: {"documents": []},
                2: {"documents": []},
            },
            "workflow_proposal_hash": "proposal-hash",
            "workflow_commercial": {
                "reference_hash": "reference-hash",
                "proposal_hash": "proposal-hash",
                "schema_version": 4,
                "assessments": {
                    "1": {
                        "tendered_amount": Decimal("100"),
                        "sor_amount": Decimal("100"),
                        "issues": [],
                    },
                    "2": {
                        "tendered_amount": Decimal("200"),
                        "sor_amount": None,
                        "issues": [],
                    },
                },
                "errors": {},
                "sor_errors": {},
                "sor_extraction_complete": True,
            },
        }

        with (
            patch("tender_workflow_ui.st") as streamlit,
            patch(
                "tender_workflow_ui._bundle_hash",
                return_value="reference-hash",
            ),
            patch(
                "tender_workflow_ui._proposal_hash",
                return_value="proposal-hash",
            ),
        ):
            streamlit.session_state = session_state
            streamlit.button.side_effect = (
                lambda _label, **kwargs: kwargs.get("key", "").startswith(
                    "workflow_proceed_to_debarment_"
                )
            )
            render_tender_workflow()

        self.assertEqual(session_state["workflow_stage"], 4)

    def test_step3_blocks_proceed_when_no_option_term_score_is_valid(
        self,
    ) -> None:
        tenderer = {"S/N": 1, "Tenderers Name": "Invalid Option Term"}
        session_state = {
            "workflow_stage": 3,
            "workflow_reference_documents": [
                {"file_name": "reference.pdf", "content": b"reference"},
            ],
            "workflow_reference_hash": "reference-hash",
            "workflow_confirmed_tenderers": [tenderer],
            "workflow_proposal_packages": {1: {"documents": []}},
            "workflow_proposal_hash": "proposal-hash",
            "workflow_commercial": {
                "reference_hash": "reference-hash",
                "proposal_hash": "proposal-hash",
                "schema_version": 4,
                "assessments": {
                    "1": {
                        "tendered_amount": Decimal("100"),
                        "sor_amount": None,
                        "issues": [],
                    },
                },
                "errors": {},
                "sor_errors": {},
                "sor_extraction_complete": True,
            },
        }

        with (
            patch("tender_workflow_ui.st") as streamlit,
            patch(
                "tender_workflow_ui._bundle_hash",
                return_value="reference-hash",
            ),
            patch(
                "tender_workflow_ui._proposal_hash",
                return_value="proposal-hash",
            ),
        ):
            streamlit.session_state = session_state
            streamlit.button.side_effect = (
                lambda _label, **kwargs: kwargs.get("key", "").startswith(
                    "workflow_proceed_to_debarment_"
                )
            )
            render_tender_workflow()

        self.assertEqual(session_state["workflow_stage"], 3)
        self.assertFalse(
            any(
                call.kwargs.get("key", "").startswith(
                    "workflow_proceed_to_debarment_"
                )
                for call in streamlit.button.call_args_list
            )
        )

    def test_full_compliance_lists_and_assesses_only_not_debarred_tenderers(
        self,
    ) -> None:
        eligible = {"S/N": 1, "Tenderers Name": "Eligible"}
        invalid = {"S/N": 2, "Tenderers Name": "Invalid Option Term"}
        debarred = {"S/N": 3, "Tenderers Name": "Debarred"}
        session_state = {
            "workflow_stage": 5,
            "workflow_reference_documents": [
                {"file_name": "reference.pdf", "content": b"reference"},
            ],
            "workflow_reference_hash": "reference-hash",
            "workflow_confirmed_tenderers": [eligible, invalid, debarred],
            "workflow_proposal_packages": {
                1: {"documents": []},
                2: {"documents": []},
                3: {"documents": []},
            },
            "workflow_proposal_hash": "proposal-hash",
            "workflow_debarment": {
                "1": "Not Debarred",
                "2": "Not Debarred",
                "3": "Debarred",
            },
            "workflow_commercial": {
                "assessments": {
                    "1": {"sor_amount": Decimal("100")},
                    "2": {"sor_amount": None},
                    "3": {"sor_amount": Decimal("200")},
                },
            },
        }

        with (
            patch("tender_workflow_ui.st") as streamlit,
            patch(
                "tender_workflow_ui._bundle_hash",
                return_value="reference-hash",
            ),
            patch(
                "tender_workflow_ui._proposal_hash",
                return_value="proposal-hash",
            ),
            patch("tender_workflow_ui._render_assessment") as render_assessment,
        ):
            streamlit.session_state = session_state
            render_tender_workflow()

        self.assertEqual(
            streamlit.dataframe.call_args.args[0],
            [{"Tenderer": "Eligible"}],
        )
        self.assertEqual(
            render_assessment.call_args.args[2],
            "Step 4b - Full Compliance Checks",
        )
        self.assertEqual(render_assessment.call_args.args[5], [eligible])

    def test_appends_each_confirmed_batch_as_a_tenderer_package(self) -> None:
        tenderers, packages = _append_tenderer_submission(
            [],
            {},
            {
                "name": "VEBITS",
                "documents": [{"file_name": "VEBITS/BCT.xlsx", "content": b"BCT"}],
            },
        )
        tenderers, packages = _append_tenderer_submission(
            tenderers,
            packages,
            {
                "name": "ACME",
                "documents": [{"file_name": "ACME/BCT.pdf", "content": b"BCT"}],
            },
        )

        self.assertEqual(
            [(item["S/N"], item["Tenderers Name"]) for item in tenderers],
            [(1, "VEBITS"), (2, "ACME")],
        )
        self.assertEqual(list(packages), [1, 2])
        self.assertEqual(
            packages[2]["documents"][0]["file_name"],
            "ACME/BCT.pdf",
        )

    def test_appending_rejects_duplicate_tenderer_names(self) -> None:
        with self.assertRaisesRegex(ValueError, "non-empty and unique"):
            _append_tenderer_submission(
                [{"S/N": 1, "Tenderers Name": "VEBITS"}],
                {1: {"documents": []}},
                {"name": "vebits", "documents": []},
            )

    def test_bct_summary_has_only_requested_columns_and_score_order(self) -> None:
        rows = _bct_price_summary_rows(
            [
                {"S/N": 1, "Tenderers Name": "VEBITS"},
                {"S/N": 2, "Tenderers Name": "ACME"},
            ],
            {
                "assessments": {
                    "1": {
                        "tendered_amount": Decimal("1234.50"),
                        "sor_amount": Decimal("456.75"),
                    },
                    "2": {
                        "tendered_amount": Decimal("2469.00"),
                        "sor_amount": Decimal("913.50"),
                    },
                },
                "errors": {},
            },
        )

        self.assertEqual(
            list(rows[0]),
            [
                "BCT Order",
                "Tenderer",
                "Breakdown Cost Tender (SGD)",
                "BCT price score (/30)",
            ],
        )
        self.assertEqual(
            [(row["BCT Order"], row["Tenderer"]) for row in rows],
            [("1", "VEBITS"), ("2", "ACME")],
        )
        self.assertEqual(
            [row["Breakdown Cost Tender (SGD)"] for row in rows],
            ["1,234.50", "2,469.00"],
        )
        self.assertEqual(
            [row["BCT price score (/30)"] for row in rows],
            ["30.00", "15.00"],
        )

    def test_bct_scores_remain_available_before_sor_is_verified(self) -> None:
        rows = _bct_price_summary_rows(
            [
                {"S/N": 1, "Tenderers Name": "H3"},
                {"S/N": 2, "Tenderers Name": "VEBITS"},
            ],
            {
                "assessments": {
                    "1": {
                        "tendered_amount": Decimal("250000"),
                        "sor_amount": Decimal("100"),
                    },
                    "2": {
                        "tendered_amount": Decimal("300000"),
                        "sor_amount": None,
                    },
                },
                "errors": {},
            },
        )

        self.assertEqual(rows[0]["Tenderer"], "H3")
        self.assertEqual(rows[0]["BCT Order"], "1")
        self.assertEqual(rows[0]["BCT price score (/30)"], "30.00")
        self.assertEqual(rows[1]["Tenderer"], "VEBITS")
        self.assertEqual(rows[1]["BCT Order"], "2")
        self.assertEqual(rows[1]["BCT price score (/30)"], "25.00")

    def test_sor_summary_remains_separate_from_bct_price_table(self) -> None:
        rows = _sor_price_summary_rows(
            [
                {"S/N": 1, "Tenderers Name": "H3"},
                {"S/N": 2, "Tenderers Name": "VEBITS"},
            ],
            {
                "assessments": {
                    "1": {
                        "sor_amount": Decimal("263000"),
                        "sor_mobilisation_amount": Decimal("150000"),
                        "sor_subscription_amount": Decimal("90000"),
                        "sor_demobilisation_amount": Decimal("23000"),
                    },
                    "2": {
                        "sor_amount": Decimal("300000"),
                        "sor_mobilisation_amount": Decimal("180000"),
                        "sor_subscription_amount": Decimal("100000"),
                        "sor_demobilisation_amount": Decimal("20000"),
                    },
                },
            },
        )

        self.assertEqual([row["Tenderer"] for row in rows], ["H3", "VEBITS"])
        self.assertEqual(rows[0]["Option Term total (SGD)"], "263,000.00")
        self.assertEqual(rows[0]["Option Term price score (/10)"], "10.00")
        self.assertEqual(rows[1]["Option Term price score (/10)"], "8.77")

    def test_option_term_scores_only_tenderers_with_verified_totals(self) -> None:
        tenderers = [
            {"S/N": 1, "Tenderers Name": "H3"},
            {"S/N": 2, "Tenderers Name": "INVIGILO"},
            {"S/N": 3, "Tenderers Name": "VEBITS"},
        ]
        state = {
            "assessments": {
                "1": {"sor_amount": Decimal("263000")},
                "2": {"sor_amount": Decimal("33000")},
                "3": {"sor_amount": None},
            },
        }

        rows = _sor_price_summary_rows(tenderers, state)
        eligible = _option_term_eligible_tenderers(
            tenderers,
            state["assessments"],
        )

        self.assertEqual(
            [(row["Tenderer"], row["Option Term price score (/10)"]) for row in rows],
            [
                ("INVIGILO", "10.00"),
                ("H3", "1.25"),
                ("VEBITS", "Not eligible"),
            ],
        )
        self.assertEqual(
            [tenderer["Tenderers Name"] for tenderer in eligible],
            ["H3", "INVIGILO"],
        )

    def test_step4a_option_term_summary_lists_only_scored_tenderers(self) -> None:
        rows = _option_term_eligibility_summary_rows(
            [
                {"S/N": 1, "Tenderers Name": "H3"},
                {"S/N": 2, "Tenderers Name": "INVIGILO"},
                {"S/N": 3, "Tenderers Name": "VEBITS"},
            ],
            {
                "assessments": {
                    "1": {"sor_amount": Decimal("263000")},
                    "2": {"sor_amount": Decimal("33000")},
                    "3": {"sor_amount": None},
                },
            },
        )

        self.assertEqual(
            rows,
            [
                {
                    "Tenderer": "INVIGILO",
                    "Option Term total (SGD)": "33,000.00",
                    "Option Term price score (/10)": "10.00",
                },
                {
                    "Tenderer": "H3",
                    "Option Term total (SGD)": "263,000.00",
                    "Option Term price score (/10)": "1.25",
                },
            ],
        )

    def test_combined_price_summary_adds_scores_and_sorts_descending(self) -> None:
        rows = _combined_price_summary_rows(
            [
                {"S/N": 1, "Tenderers Name": "H3"},
                {"S/N": 2, "Tenderers Name": "INVIGILO"},
                {"S/N": 3, "Tenderers Name": "VEBITS"},
            ],
            {
                "assessments": {
                    "1": {
                        "tendered_amount": Decimal("250000"),
                        "sor_amount": Decimal("263000"),
                    },
                    "2": {
                        "tendered_amount": Decimal("300000"),
                        "sor_amount": Decimal("33000"),
                    },
                    "3": {
                        "tendered_amount": Decimal("402000"),
                        "sor_amount": Decimal("68000"),
                    },
                },
            },
        )

        self.assertEqual(
            [row["Tenderer"] for row in rows],
            ["INVIGILO", "H3", "VEBITS"],
        )
        self.assertEqual(
            [
                (
                    row["BCT price score (/30)"],
                    row["Option Term price score (/10)"],
                    row["Combined price score (/40)"],
                )
                for row in rows
            ],
            [
                ("25.00", "10.00", "35.00"),
                ("30.00", "1.25", "31.25"),
                ("18.66", "4.85", "23.51"),
            ],
        )

    def test_combined_price_summary_marks_invalid_option_term_as_ineligible(
        self,
    ) -> None:
        rows = _combined_price_summary_rows(
            [
                {"S/N": 1, "Tenderers Name": "H3"},
                {"S/N": 2, "Tenderers Name": "INVIGILO"},
                {"S/N": 3, "Tenderers Name": "VEBITS"},
            ],
            {
                "assessments": {
                    "1": {
                        "tendered_amount": Decimal("250000"),
                        "sor_amount": Decimal("263000"),
                    },
                    "2": {
                        "tendered_amount": Decimal("300000"),
                        "sor_amount": Decimal("33000"),
                    },
                    "3": {
                        "tendered_amount": Decimal("402000"),
                        "sor_amount": None,
                    },
                },
            },
        )

        self.assertEqual(
            [row["Tenderer"] for row in rows],
            ["INVIGILO", "H3", "VEBITS"],
        )
        self.assertEqual(rows[-1]["Combined price order"], "Not eligible")

    def test_combined_price_scores_only_verified_option_term_tenderers(
        self,
    ) -> None:
        rows = _combined_price_summary_rows(
            [
                {"S/N": 1, "Tenderers Name": "H3"},
                {"S/N": 2, "Tenderers Name": "VEBITS"},
            ],
            {
                "assessments": {
                    "1": {
                        "tendered_amount": Decimal("250000"),
                        "sor_amount": Decimal("263000"),
                    },
                    "2": {
                        "tendered_amount": Decimal("402000"),
                        "sor_amount": None,
                    },
                },
            },
        )

        self.assertEqual(
            [row["Combined price score (/40)"] for row in rows],
            ["40.00", "Not eligible"],
        )

    def test_missing_sor_amount_keeps_extraction_retry_available(self) -> None:
        tenderers = [
            {"S/N": 1, "Tenderers Name": "H3"},
            {"S/N": 2, "Tenderers Name": "VEBITS"},
        ]
        assessments = {
            "1": {"sor_amount": Decimal("263000")},
            "2": {"sor_amount": None},
        }

        self.assertTrue(_sor_results_pending(tenderers, assessments))
        assessments["2"]["sor_amount"] = Decimal("300000")
        self.assertFalse(_sor_results_pending(tenderers, assessments))

    def test_groups_individual_files_by_tenderer_filename_prefix(self) -> None:
        folders = _group_proposal_files(
            [
                {
                    "file_name": (
                        "VEBITS_03_Breakdown Costs of Tender (CCTV).xlsx"
                    ),
                    "content_type": (
                        "application/vnd.openxmlformats-officedocument."
                        "spreadsheetml.sheet"
                    ),
                    "content": b"bct",
                },
                {
                    "file_name": "VEBITS_04_Schedule of Rates.xlsx",
                    "content_type": (
                        "application/vnd.openxmlformats-officedocument."
                        "spreadsheetml.sheet"
                    ),
                    "content": b"sor",
                },
                {
                    "file_name": "VEBITS_A1 - Organization Chart.pdf",
                    "content_type": "application/pdf",
                    "content": b"organization chart",
                },
                {
                    "file_name": "ACME_03_Breakdown Costs.pdf",
                    "content_type": "application/pdf",
                    "content": b"bct",
                },
            ],
            "Files named by tenderer",
        )

        self.assertEqual([folder["name"] for folder in folders], ["VEBITS", "ACME"])
        self.assertEqual(
            [len(folder["documents"]) for folder in folders],
            [3, 1],
        )

    def test_auto_groups_bare_tenderer_filename_even_if_folder_mode_selected(
        self,
    ) -> None:
        folders = _group_proposal_files(
            [
                {
                    "file_name": (
                        "VEBITS_03_Breakdown Costs of Tender (CCTV).xlsx"
                    ),
                    "content_type": "",
                    "content": b"bct",
                },
            ],
            "One folder per tenderer",
        )

        self.assertEqual(folders[0]["name"], "VEBITS")

    def test_loose_files_require_a_reliable_tenderer_identity(
        self,
    ) -> None:
        with self.assertRaisesRegex(
            ValueError,
            "could not be identified from the loose filenames",
        ):
            _group_proposal_files(
                [
                    {
                        "file_name": "Breakdown Costs.xlsx",
                        "content_type": "",
                        "content": b"xlsx",
                    },
                ],
                "Files named by tenderer",
            )

    def test_groups_loose_files_using_a_filename_tenderer_prefix(self) -> None:
        folders = _group_proposal_files(
            [
                {
                    "file_name": "Vebits_02_Offer.pdf",
                    "content_type": "application/pdf",
                    "content": b"offer",
                },
                {
                    "file_name": "03_Breakdown Costs of Tender.xlsx",
                    "content_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    "content": b"breakdown",
                },
                {
                    "file_name": "04_Schedule of Rates.xlsx",
                    "content_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    "content": b"rates",
                },
            ],
            "One folder per tenderer",
        )

        self.assertEqual(folders[0]["name"], "Vebits")
        self.assertEqual(
            [document["file_name"] for document in folders[0]["documents"]],
            [
                "Vebits/Vebits_02_Offer.pdf",
                "Vebits/03_Breakdown Costs of Tender.xlsx",
                "Vebits/04_Schedule of Rates.xlsx",
            ],
        )

    def test_extracts_tenderer_name_from_form_of_tender_pdf(self) -> None:
        import pymupdf

        pdf = pymupdf.open()
        page = pdf.new_page()
        page.insert_text((72, 72), "Name of Tenderer: Vebits AI Pte Ltd")
        form_content = pdf.tobytes()
        pdf.close()

        folders = _group_proposal_files(
            [
                {
                    "file_name": "Vebits_02_FOT (TL).pdf",
                    "content_type": "application/pdf",
                    "content": form_content,
                },
                {
                    "file_name": "03_Breakdown Costs of Tender (CCTV).xlsx",
                    "content_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    "content": b"breakdown",
                },
                {
                    "file_name": "04_Schedule of Rates_(CCTV).xlsx",
                    "content_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    "content": b"rates",
                },
                {
                    "file_name": "C3 - Preliminary Conceptual Design.pdf",
                    "content_type": "application/pdf",
                    "content": b"design",
                },
                {
                    "file_name": "C2 - Innovation and Development Elements.pdf",
                    "content_type": "application/pdf",
                    "content": b"innovation",
                },
                {
                    "file_name": "A2-1-Pjm Resume_marcus_chen.pdf",
                    "content_type": "application/pdf",
                    "content": b"resume",
                },
            ],
            "One folder per tenderer",
        )

        self.assertEqual(folders[0]["name"], "Vebits AI Pte Ltd")
        self.assertEqual(
            [document["file_name"] for document in folders[0]["documents"]],
            [
                "Vebits AI Pte Ltd/Vebits_02_FOT (TL).pdf",
                "Vebits AI Pte Ltd/03_Breakdown Costs of Tender (CCTV).xlsx",
                "Vebits AI Pte Ltd/04_Schedule of Rates_(CCTV).xlsx",
                "Vebits AI Pte Ltd/C3 - Preliminary Conceptual Design.pdf",
                "Vebits AI Pte Ltd/C2 - Innovation and Development Elements.pdf",
                "Vebits AI Pte Ltd/A2-1-Pjm Resume_marcus_chen.pdf",
            ],
        )

    def test_infers_name_from_shared_distinctive_filename_prefix(self) -> None:
        folders = _group_proposal_files(
            [
                {
                    "file_name": "InvigiloAITechnicalProposal.pdf",
                    "content_type": "application/pdf",
                    "content": b"proposal",
                },
                {
                    "file_name": "InvigiloAIOrganizationChart.pdf",
                    "content_type": "application/pdf",
                    "content": b"organization chart",
                },
                {
                    "file_name": "PricingSchedule.xlsx",
                    "content_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    "content": b"pricing",
                },
            ],
            "Files named by tenderer",
        )

        self.assertEqual(folders[0]["name"], "InvigiloAI")

    def test_rejects_ambiguous_loose_files_from_multiple_tenderers(self) -> None:
        with self.assertRaisesRegex(ValueError, "more than one tenderer"):
            _group_proposal_files(
                [
                    {
                        "file_name": "Vebits_02_Offer.pdf",
                        "content_type": "application/pdf",
                        "content": b"offer",
                    },
                    {
                        "file_name": "ACME_03_Offer.pdf",
                        "content_type": "application/pdf",
                        "content": b"offer",
                    },
                    {
                        "file_name": "PricingSchedule.xlsx",
                        "content_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        "content": b"pricing",
                    },
                ],
                "One folder per tenderer",
            )

    def test_groups_folder_uploads_by_tenderer_subfolder(self) -> None:
        folders = _group_proposal_files(
            [
                {
                    "file_name": "Tender submissions/Alpha/BCT.pdf",
                    "content_type": "application/pdf",
                    "content": b"bct",
                },
                {
                    "file_name": "Tender submissions/Alpha/SOR.xlsx",
                    "content_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    "content": b"sor",
                },
                {
                    "file_name": "Tender submissions/Beta/BCT.pdf",
                    "content_type": "application/pdf",
                    "content": b"bct",
                },
            ],
            "Parent folder containing tenderer folders",
        )

        self.assertEqual([folder["name"] for folder in folders], ["Alpha", "Beta"])
        self.assertEqual(
            [document["file_name"] for document in folders[0]["documents"]],
            ["Alpha/BCT.pdf", "Alpha/SOR.xlsx"],
        )

    def test_groups_individually_selected_tenderer_folders(self) -> None:
        folders = _group_proposal_files(
            [
                {
                    "file_name": "Alpha/technical/annex.pdf",
                    "content_type": "application/pdf",
                    "content": b"annex",
                },
                {
                    "file_name": "Beta/SOR.xlsx",
                    "content_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    "content": b"sor",
                },
            ],
            "One folder per tenderer",
        )

        self.assertEqual([folder["name"] for folder in folders], ["Alpha", "Beta"])
        self.assertEqual(
            folders[0]["documents"][0]["file_name"],
            "Alpha/technical/annex.pdf",
        )

    def test_folder_upload_rejects_zip_packages_and_unsafe_paths(self) -> None:
        with self.assertRaisesRegex(ValueError, "ZIP file"):
            _group_proposal_files(
                [
                    {
                        "file_name": "Alpha/proposal.zip",
                        "content_type": "application/zip",
                        "content": b"zip",
                    },
                ],
                "One folder per tenderer",
            )
        with self.assertRaisesRegex(ValueError, "path is unsafe"):
            _group_proposal_files(
                [
                    {
                        "file_name": "Alpha/../proposal.pdf",
                        "content_type": "application/pdf",
                        "content": b"pdf",
                    },
                ],
                "One folder per tenderer",
            )

    def test_sorts_tenderers_from_highest_to_lowest_bct_price(self) -> None:
        tenderers = [
            {"S/N": 1, "Tenderers Name": "Lower"},
            {"S/N": 2, "Tenderers Name": "Higher"},
        ]
        assessments = {
            "1": {"tendered_amount": Decimal("100.00")},
            "2": {"tendered_amount": Decimal("250.00")},
        }

        self.assertEqual(
            _sort_tenderers_by_bct_price(tenderers, assessments),
            [tenderers[1], tenderers[0]],
        )

    def test_bct_price_sorting_requires_a_verified_amount_for_every_tenderer(
        self,
    ) -> None:
        with self.assertRaisesRegex(ValueError, "verified BCT price"):
            _sort_tenderers_by_bct_price(
                [{"S/N": 1, "Tenderers Name": "Missing price"}],
                {"1": {"tendered_amount": None}},
            )

    def test_full_compliance_displays_requested_columns_and_statuses(
        self,
    ) -> None:
        result = {
            "summary": "Review the submissions.",
            "checks": [
                {
                    "submission": "BCT",
                    "section": "Commercial",
                    "submission_status": "Submitted",
                    "format_finding": (
                        "The template is used. The required sections are present."
                    ),
                    "format_evidence_quote": "BCT submission",
                    "format_source_document": "proposal.pdf",
                    "substantive_status": "Pass",
                    "substantive_finding": (
                        "The positive finding lacks verifiable proposal "
                        "evidence. The requirement is addressed."
                    ),
                    "substantive_evidence_quote": "BCT submission",
                    "substantive_source_document": "proposal.pdf",
                },
                {
                    "submission": "SOR",
                    "section": "Commercial",
                    "submission_status": "Not submitted",
                    "format_finding": "No matching template was found.",
                    "format_evidence_quote": "",
                    "format_source_document": "",
                    "substantive_status": "Fail",
                    "substantive_finding": "No response was provided.",
                    "substantive_evidence_quote": "",
                    "substantive_source_document": "",
                },
                {
                    "submission": "Annex A1",
                    "section": "Technical",
                    "submission_status": "Unable to determine",
                    "format_finding": (
                        "The file could not be read. A reviewer must verify it."
                    ),
                    "format_evidence_quote": "",
                    "format_source_document": "",
                    "substantive_status": "Unable to determine",
                    "substantive_finding": "The response needs review.",
                    "substantive_evidence_quote": "",
                    "substantive_source_document": "",
                },
            ],
            "issues": [],
        }

        with (
            patch("tender_workflow_ui.st.write"),
            patch("tender_workflow_ui.st.data_editor") as data_editor,
            patch("tender_workflow_ui.st.warning"),
        ):
            _display_full_compliance(result)

        rows = data_editor.call_args.args[0]
        self.assertEqual(
            list(rows[0]),
            [
                "Submission",
                "Section",
                "Submission Status",
                "Substantive findings",
                "Reviewer Remark",
            ],
        )
        self.assertEqual(
            [row["Submission Status"] for row in rows],
            ["Submitted", "Not Submitted", "To be Verify"],
        )
        self.assertEqual(
            rows[0]["Substantive findings"],
            "The requirement is addressed.",
        )
        self.assertEqual(
            rows[1]["Substantive findings"],
            "No response was provided.",
        )
        self.assertEqual([row["Reviewer Remark"] for row in rows], [""] * 3)
        self.assertEqual(
            data_editor.call_args.kwargs["disabled"],
            [
                "Submission",
                "Section",
                "Submission Status",
                "Substantive findings",
            ],
        )
        self.assertEqual(
            data_editor.call_args.kwargs["num_rows"],
            "fixed",
        )

    def test_full_compliance_table_has_tenderer_specific_remark_editor_key(
        self,
    ) -> None:
        reviewer_remark = "Confirmed against the submitted records."
        assessment = {
            "status": "Pass",
            "checks": [],
        }
        state = {
            "assessments": {"1": assessment},
            "errors": {},
        }
        session_state = {
            "workflow_gate_decisions": {
                "workflow_full_compliance": {
                    "1": {
                        "decision": "Pass",
                        "reason": reviewer_remark,
                    },
                },
            },
        }
        display_result = Mock()

        with (
            patch("tender_workflow_ui.st") as streamlit,
            patch(
                "tender_workflow_ui._assessment_is_current",
                return_value=state,
            ),
            patch("tender_workflow_ui._render_gate_review"),
        ):
            streamlit.session_state = session_state
            streamlit.button.return_value = False
            _render_assessment(
                5,
                "workflow_full_compliance",
                "Step 4b - Full Compliance Checks",
                "Assess Full Compliance",
                "Assessing submissions",
                [{"S/N": 1, "Tenderers Name": "Tenderer"}],
                {1: {"documents": []}},
                [],
                "reference",
                "proposal",
                display_result,
            )

        self.assertEqual(
            display_result.call_args.args[0]["reviewer_remark_widget_key"],
            "workflow_full_compliance_remarks_1",
        )

    def test_reviewer_must_select_gate_outcome_and_can_override_ai_result(
        self,
    ) -> None:
        session_state = {"workflow_gate_decisions": {}}
        pass_column = Mock()
        fail_column = Mock()
        pass_column.button.return_value = True
        fail_column.button.return_value = False

        with (
            patch("tender_workflow_ui.st.session_state", session_state),
            patch("tender_workflow_ui.st.warning"),
            patch(
                "tender_workflow_ui.st.text_input",
                return_value="Reviewed supporting documents.",
            ),
            patch(
                "tender_workflow_ui.st.columns",
                return_value=(pass_column, fail_column),
            ),
            patch("tender_workflow_ui.st.rerun"),
        ):
            self.assertEqual(
                _review_outcome("workflow_full_compliance", "1"),
                "Pending reviewer decision",
            )
            _render_gate_review(
                "workflow_full_compliance",
                "Tenderer",
                "1",
                "Fail",
            )
            self.assertEqual(
                _review_outcome("workflow_full_compliance", "1"),
                "Pass",
            )

        self.assertEqual(pass_column.button.call_args.args[0], "Pass")
        self.assertEqual(fail_column.button.call_args.args[0], "Fail")

    def test_tenderer_with_reviewed_full_compliance_pass_reaches_next_stage(
        self,
    ) -> None:
        tenderer = {"S/N": 1, "Tenderers Name": "Tenderer"}
        session_state = {
            "workflow_debarment": {"1": "Not Debarred"},
            "workflow_commercial": {
                "assessments": {"1": {"sor_amount": Decimal("100")}},
            },
            "workflow_full_compliance": {
                "assessments": {"1": {"status": "Fail"}},
            },
            "workflow_gate_decisions": {
                "workflow_full_compliance": {
                    "1": {"decision": "Pass", "reason": "Verified by reviewer."},
                },
            },
        }

        with patch("tender_workflow_ui.st.session_state", session_state):
            eligible = _tenderers_after_gates([tenderer], "full_compliance")

        self.assertEqual(eligible, [tenderer])

    def test_only_full_compliance_reviewer_pass_advances_through_later_gates(
        self,
    ) -> None:
        passed = {"S/N": 1, "Tenderers Name": "Reviewer Pass"}
        failed = {"S/N": 2, "Tenderers Name": "Reviewer Fail"}
        pending = {"S/N": 3, "Tenderers Name": "Pending Review"}
        tenderers = [passed, failed, pending]
        session_state = {
            "workflow_debarment": {
                "1": "Not Debarred",
                "2": "Not Debarred",
                "3": "Not Debarred",
            },
            "workflow_commercial": {
                "assessments": {
                    "1": {"sor_amount": Decimal("100")},
                    "2": {"sor_amount": Decimal("200")},
                    "3": {"sor_amount": Decimal("300")},
                },
            },
            "workflow_full_compliance": {
                "assessments": {
                    "1": {"status": "Fail"},
                    "2": {"status": "Pass"},
                    "3": {"status": "Pass"},
                },
            },
            "workflow_option_term": {
                "assessments": {
                    "1": {"status": "Pass"},
                    "2": {"status": "Pass"},
                    "3": {"status": "Pass"},
                },
            },
            "workflow_gate_decisions": {
                "workflow_full_compliance": {
                    "1": {"decision": "Pass", "reason": "Reviewer accepted."},
                    "2": {"decision": "Fail", "reason": "Reviewer rejected."},
                },
            },
        }

        with patch("tender_workflow_ui.st.session_state", session_state):
            option_term_candidates = _tenderers_after_gates(
                tenderers,
                "full_compliance",
            )
            developmental_innovation_candidates = _tenderers_after_gates(
                tenderers,
                "option_term",
            )

        self.assertEqual(option_term_candidates, [passed])
        self.assertEqual(developmental_innovation_candidates, [passed])

    def test_option_term_gate_uses_automatic_assessment_without_review(self) -> None:
        passed = {"S/N": 1, "Tenderers Name": "Automatic Pass"}
        failed = {"S/N": 2, "Tenderers Name": "Automatic Fail"}
        uncertain = {"S/N": 3, "Tenderers Name": "Automatic Unable"}
        tenderers = [passed, failed, uncertain]
        session_state = {
            "workflow_debarment": {
                "1": "Not Debarred",
                "2": "Not Debarred",
                "3": "Not Debarred",
            },
            "workflow_commercial": {
                "assessments": {
                    "1": {"sor_amount": Decimal("100")},
                    "2": {"sor_amount": Decimal("200")},
                    "3": {"sor_amount": Decimal("300")},
                },
            },
            "workflow_full_compliance": {
                "assessments": {
                    "1": {"status": "Pass"},
                    "2": {"status": "Pass"},
                    "3": {"status": "Pass"},
                },
            },
            "workflow_option_term": {
                "assessments": {
                    "1": {"status": "Pass"},
                    "2": {"status": "Fail"},
                    "3": {"status": "Unable to determine"},
                },
            },
            "workflow_gate_decisions": {
                "workflow_full_compliance": {
                    "1": {"decision": "Pass", "reason": "Reviewed."},
                    "2": {"decision": "Pass", "reason": "Reviewed."},
                    "3": {"decision": "Pass", "reason": "Reviewed."},
                },
                "workflow_option_term": {
                    "2": {"decision": "Pass", "reason": "Stale override."},
                },
            },
        }

        with patch("tender_workflow_ui.st.session_state", session_state):
            eligible = _tenderers_after_gates(tenderers, "option_term")

        self.assertEqual(eligible, [passed])

    def test_option_term_assessment_requires_no_reviewer_controls(self) -> None:
        candidates = [
            {"S/N": 1, "Tenderers Name": "Pass"},
            {"S/N": 2, "Tenderers Name": "Fail"},
            {"S/N": 3, "Tenderers Name": "Unable"},
        ]
        state = {
            "assessments": {
                "1": {"status": "Pass"},
                "2": {"status": "Fail"},
                "3": {"status": "Unable to determine"},
            },
            "errors": {},
        }
        display_result = Mock()

        with (
            patch("tender_workflow_ui.st") as streamlit,
            patch(
                "tender_workflow_ui._assessment_is_current",
                return_value=state,
            ),
            patch("tender_workflow_ui._render_gate_review") as render_review,
        ):
            streamlit.session_state = {}
            streamlit.button.return_value = False
            _render_assessment(
                6,
                "workflow_option_term",
                "Step 4c — Option Term check",
                "Assess Option Term submission",
                "Assessing the Option Term submission...",
                candidates,
                {},
                [],
                "reference",
                "proposal",
                display_result,
            )

        render_review.assert_not_called()
        continue_call = next(
            call
            for call in streamlit.button.call_args_list
            if call.args[0] == "Continue"
        )
        self.assertFalse(continue_call.kwargs["disabled"])
        gate_outcomes = [
            call.args[0]
            for call in streamlit.write.call_args_list
            if call.args and call.args[0].startswith("**Gate outcome:**")
        ]
        self.assertEqual(
            gate_outcomes,
            [
                "**Gate outcome:** Pass",
                "**Gate outcome:** Fail",
                "**Gate outcome:** Unable to determine",
            ],
        )

    def test_quality_candidates_must_pass_each_preceding_gate(self) -> None:
        passed = {"S/N": 1, "Tenderers Name": "Passed"}
        option_failed = {"S/N": 2, "Tenderers Name": "Option Term failed"}
        innovation_failed = {"S/N": 3, "Tenderers Name": "Innovation failed"}
        debarred = {"S/N": 4, "Tenderers Name": "Debarred"}
        tenderers = [passed, option_failed, innovation_failed, debarred]
        session_state = {
            "workflow_debarment": {
                "1": "Not Debarred",
                "2": "Not Debarred",
                "3": "Not Debarred",
                "4": "Debarred",
            },
            "workflow_commercial": {
                "assessments": {
                    "1": {"sor_amount": Decimal("100")},
                    "2": {"sor_amount": Decimal("200")},
                    "3": {"sor_amount": Decimal("300")},
                    "4": {"sor_amount": Decimal("400")},
                },
            },
            "workflow_full_compliance": {
                "assessments": {
                    str(serial): {"status": "Fail"}
                    for serial in range(1, 5)
                },
            },
            "workflow_option_term": {
                "assessments": {
                    "1": {"status": "Pass"},
                    "2": {"status": "Fail"},
                    "3": {"status": "Pass"},
                    "4": {"status": "Pass"},
                },
            },
            "workflow_innovation": {
                "assessments": {
                    str(serial): {"status": "Fail"}
                    for serial in range(1, 5)
                },
            },
            "workflow_gate_decisions": {
                "workflow_full_compliance": {
                    str(serial): {
                        "decision": "Pass",
                        "reason": "Reviewer verified compliance.",
                    }
                    for serial in range(1, 5)
                },
                "workflow_innovation": {
                    "1": {
                        "decision": "Pass",
                        "reason": "Reviewer verified the evidence.",
                    },
                    "2": {
                        "decision": "Pass",
                        "reason": "Reviewer verified the evidence.",
                    },
                    "3": {
                        "decision": "Fail",
                        "reason": "Required evidence is absent.",
                    },
                    "4": {
                        "decision": "Pass",
                        "reason": "Reviewer verified the evidence.",
                    },
                },
            },
        }

        with patch("tender_workflow_ui.st.session_state", session_state):
            candidates = _tenderers_after_gates(tenderers, "innovation")

        self.assertEqual(candidates, [passed])

    def test_old_quality_assessment_is_invalidated_after_matrix_update(self) -> None:
        session_state = {
            "workflow_quality": {
                "reference_hash": "reference",
                "proposal_hash": "proposal",
                "assessments": {"1": {"total_score": 50}},
                "errors": {},
            },
        }

        with patch("tender_workflow_ui.st.session_state", session_state):
            assessment = _assessment_is_current(
                "workflow_quality",
                "reference",
                "proposal",
            )

        self.assertIsNone(assessment)
        self.assertNotIn("workflow_quality", session_state)

    def test_quality_table_exposes_reviewer_scores_and_remarks(self) -> None:
        assessment = {
            "summary": "Quality assessment needs reviewer scoring.",
            "category_scores": [
                {
                    "criterion": item["criterion"],
                    "score": None,
                    "maximum_score": item["maximum_score"],
                    "group": item["group"],
                    "status": "Unable to determine",
                    "finding": "No automatic finding is available.",
                    "evidence_quote": "",
                    "source_document": "",
                }
                for item in QUALITY_CRITERIA_RUBRIC
            ],
            "total_score": None,
            "threshold_status": "Unable to determine",
            "issues": [],
        }
        quality_state = {
            "assessments": {"1": assessment},
            "errors": {},
            "matrix_verified": True,
        }

        with (
            patch("tender_workflow_ui.st") as streamlit,
            patch(
                "tender_workflow_ui._assessment_is_current",
                return_value=quality_state,
            ),
        ):
            streamlit.session_state = {}
            streamlit.button.return_value = False
            streamlit.form_submit_button.return_value = False
            _render_quality_stage(
                [{"S/N": 1, "Tenderers Name": "Tenderer"}],
                {},
                [],
                "reference",
                "proposal",
            )

        self.assertIn(
            "Re-run AI Quality Scores",
            [call.args[0] for call in streamlit.button.call_args_list],
        )
        rows = streamlit.data_editor.call_args.args[0]
        self.assertEqual(len(rows), 15)
        self.assertEqual(rows[0]["AI recommended score"], "Unable to determine / 2")
        self.assertEqual(rows[0]["Reviewer score"], "Select score")
        self.assertEqual(rows[0]["Reviewer remark"], "")
        self.assertEqual(rows[0]["Permitted scores"], "0, 1, 2")
        self.assertNotIn(
            "Reviewer score", streamlit.data_editor.call_args.kwargs["disabled"]
        )
        self.assertNotIn(
            "Reviewer remark", streamlit.data_editor.call_args.kwargs["disabled"]
        )
        streamlit.number_input.assert_not_called()

    def test_quality_review_requires_valid_bands_and_explains_changes(self) -> None:
        rows = [
            {
                "Criterion": item["criterion"],
                "Reviewer score": "0",
                "Reviewer remark": "",
            }
            for item in QUALITY_CRITERIA_RUBRIC
        ]
        recommendations = {item["criterion"]: 0 for item in QUALITY_CRITERIA_RUBRIC}
        scores, remarks = _validate_quality_review(rows, recommendations)
        self.assertEqual(sum(scores.values()), 0)
        self.assertEqual(remarks[rows[0]["Criterion"]], "")

        rows[0]["Reviewer score"] = "1.5"
        with self.assertRaisesRegex(ValueError, "permitted matrix bands"):
            _validate_quality_review(rows, recommendations)
        rows[0]["Reviewer score"] = "1"
        with self.assertRaisesRegex(ValueError, "provide a remark"):
            _validate_quality_review(rows, recommendations)
        rows[0]["Reviewer remark"] = "Reviewed the organisation chart."
        scores, remarks = _validate_quality_review(rows, recommendations)
        self.assertEqual(scores[rows[0]["Criterion"]], 1)
        self.assertEqual(remarks[rows[0]["Criterion"]], rows[0]["Reviewer remark"])

        rows[1]["Reviewer score"] = "Select score"
        with self.assertRaisesRegex(ValueError, "select a score"):
            _validate_quality_review(rows, recommendations)

    def test_quality_review_requires_remark_for_unverified_recommendation(self) -> None:
        rows = [
            {"Criterion": item["criterion"], "Reviewer score": "0", "Reviewer remark": ""}
            for item in QUALITY_CRITERIA_RUBRIC
        ]
        recommendations = {item["criterion"]: 0 for item in QUALITY_CRITERIA_RUBRIC}
        unverified = {rows[0]["Criterion"]}
        with self.assertRaisesRegex(ValueError, "unverified AI recommendation"):
            _validate_quality_review(rows, recommendations, unverified)
        rows[0]["Reviewer remark"] = "Checked the proposal."
        scores, _ = _validate_quality_review(rows, recommendations, unverified)
        self.assertEqual(scores[rows[0]["Criterion"]], 0)

    def test_quality_table_saves_amendments_to_consolidated_total(self) -> None:
        app = AppTest.from_string(
            """
from unittest.mock import patch
import tender_workflow_ui as ui
from evaluation_criteria_rag import QUALITY_CRITERIA_RUBRIC

assessment = {
    "summary": "AI recommendations.",
    "category_scores": [
        {
            "criterion": item["criterion"], "score": 0,
            "maximum_score": item["maximum_score"], "group": item["group"],
            "status": "Scored", "finding": "Reviewed.",
            "evidence_quote": "", "source_document": "",
        }
        for item in QUALITY_CRITERIA_RUBRIC
    ],
    "total_score": 0, "issues": [],
}
state = {"assessments": {"1": assessment}, "errors": {}, "matrix_verified": True}
with patch.object(ui, "_assessment_is_current", return_value=state):
    ui._render_quality_stage(
        [{"S/N": 1, "Tenderers Name": "Tenderer"}], {}, [], "reference", "proposal"
    )
"""
        ).run(timeout=30)
        self.assertFalse(app.exception)

        def save_edit(score: str, remark: str) -> None:
            app.session_state["workflow_quality_review_1"] = {
                "edited_rows": {0: {"Reviewer score": score, "Reviewer remark": remark}},
                "added_rows": [],
                "deleted_rows": [],
            }
            next(
                button for button in app.button
                if button.label == "Save reviewer quality scores"
            ).click().run(timeout=30)
            self.assertFalse(app.exception)

        def consolidated_total() -> float:
            table = next(
                table.value for table in app.dataframe
                if "Reviewer quality score (/60)" in table.value.columns
            )
            return table.iloc[0]["Reviewer quality score (/60)"]

        save_edit("1", "Verified against the proposal.")
        self.assertEqual(app.session_state["workflow_quality_manual_scores"]["1"]["total_score"], 1)
        self.assertEqual(consolidated_total(), 1)

        save_edit("2", "")
        self.assertTrue(any("provide a remark" in error.value for error in app.error))
        self.assertEqual(consolidated_total(), 1)

        save_edit("2", "Reviewed the revised score.")
        self.assertEqual(app.session_state["workflow_quality_manual_scores"]["1"]["total_score"], 2)
        self.assertEqual(consolidated_total(), 2)

    def test_quality_reviewer_scores_and_remarks_are_saved(self) -> None:
        assessment = {
            "summary": "AI recommendations.",
            "category_scores": [
                {
                    "criterion": item["criterion"],
                    "score": None,
                    "maximum_score": item["maximum_score"],
                    "group": item["group"],
                    "finding": "No recommendation.",
                    "evidence_quote": "",
                    "source_document": "",
                }
                for item in QUALITY_CRITERIA_RUBRIC
            ],
            "total_score": None,
            "issues": [],
        }
        quality_state = {
            "assessments": {"1": assessment},
            "errors": {},
            "matrix_verified": True,
        }
        session_state = {}

        def edit_rows(rows, **kwargs):
            return [
                {**row, "Reviewer score": "0", "Reviewer remark": "Reviewed."}
                for row in rows
            ]

        with (
            patch("tender_workflow_ui.st") as streamlit,
            patch(
                "tender_workflow_ui._assessment_is_current",
                return_value=quality_state,
            ),
        ):
            streamlit.session_state = session_state
            streamlit.button.return_value = False
            streamlit.form_submit_button.return_value = True
            streamlit.data_editor.side_effect = edit_rows
            _render_quality_stage(
                [{"S/N": 1, "Tenderers Name": "Tenderer"}],
                {},
                [],
                "reference",
                "proposal",
            )

        saved = session_state["workflow_quality_manual_scores"]["1"]
        self.assertEqual(saved["total_score"], 0)
        self.assertEqual(len(saved["category_scores"]), 15)
        self.assertEqual(saved["remarks"][QUALITY_CRITERIA_RUBRIC[0]["criterion"]], "Reviewed.")
        streamlit.rerun.assert_called_once()

    def test_quality_comparison_shows_saved_totals_and_highlights_passes(self) -> None:
        candidates = [
            {"S/N": 1, "Tenderers Name": "Passing"},
            {"S/N": 2, "Tenderers Name": "Below threshold"},
            {"S/N": 3, "Tenderers Name": "Pending"},
        ]
        assessment = {
            "summary": "AI recommendations.",
            "category_scores": [
                {
                    "criterion": item["criterion"],
                    "score": 0,
                    "maximum_score": item["maximum_score"],
                    "group": item["group"],
                    "status": "Scored",
                    "finding": "Reviewed.",
                    "evidence_quote": "",
                    "source_document": "",
                }
                for item in QUALITY_CRITERIA_RUBRIC
            ],
            "total_score": 50,
            "issues": [],
        }
        quality_state = {
            "assessments": {str(item["S/N"]): assessment for item in candidates},
            "errors": {},
            "matrix_verified": True,
        }
        scores = {item["criterion"]: 0 for item in QUALITY_CRITERIA_RUBRIC}
        session_state = {
            "workflow_quality_manual_scores": {
                serial: {
                    "schema_version": 5,
                    "reference_hash": "reference",
                    "proposal_hash": "proposal",
                    "category_scores": scores,
                    "remarks": {},
                    "total_score": total,
                }
                for serial, total in (("1", 30), ("2", 29))
            }
        }
        with (
            patch("tender_workflow_ui.st") as streamlit,
            patch("tender_workflow_ui._assessment_is_current", return_value=quality_state),
        ):
            streamlit.session_state = session_state
            streamlit.button.return_value = False
            streamlit.form_submit_button.return_value = False
            _render_quality_stage(candidates, {}, [], "reference", "proposal")

        styled = streamlit.dataframe.call_args.args[0]
        self.assertEqual(styled.data["Quality outcome"].tolist(), [
            "Pass", "Fail", "Pending reviewer scores",
        ])
        self.assertEqual(styled.data["Reviewer quality score (/60)"].iloc[0], 30)
        self.assertEqual(styled.data["Reviewer quality score (/60)"].iloc[1], 29)
        styles = styled._compute().ctx
        self.assertTrue(styles[(0, 0)])
        self.assertFalse(styles[(1, 0)])
        self.assertFalse(styles[(2, 0)])
        self.assertEqual(streamlit.html.call_count, 1)
        self.assertIn("st-key-workflow_quality_save_2", streamlit.html.call_args.args[0])
        self.assertIn("#b91c1c", streamlit.html.call_args.args[0])
        self.assertIn("29.00 / 60", streamlit.error.call_args.args[0])
        self.assertIn("30.00 / 60", streamlit.success.call_args.args[0])
        continue_call = next(
            call for call in streamlit.button.call_args_list
            if call.args[0] == "Continue to total price + quality score"
        )
        self.assertTrue(continue_call.kwargs["disabled"])

    def test_quality_continue_uses_finalized_reviewer_score(self) -> None:
        criterion_scores = {
            item["criterion"]: item["score_bands"][-1][0]
            for item in QUALITY_CRITERIA_RUBRIC
        }
        assessment = {
            "summary": "AI recommendations.",
            "category_scores": [
                {
                    "criterion": item["criterion"],
                    "score": 0,
                    "maximum_score": item["maximum_score"],
                    "group": item["group"],
                    "status": "Scored",
                    "finding": "Reviewed.",
                    "evidence_quote": "",
                    "source_document": "",
                }
                for item in QUALITY_CRITERIA_RUBRIC
            ],
            "total_score": 0,
            "issues": [],
        }
        quality_state = {
            "assessments": {"1": assessment}, "errors": {}, "matrix_verified": True,
        }
        session_state = {
            "workflow_quality_manual_scores": {
                "1": {
                    "schema_version": 5,
                    "reference_hash": "reference",
                    "proposal_hash": "proposal",
                    "category_scores": criterion_scores,
                    "remarks": {},
                    "total_score": sum(criterion_scores.values()),
                }
            }
        }
        with (
            patch("tender_workflow_ui.st") as streamlit,
            patch("tender_workflow_ui._assessment_is_current", return_value=quality_state),
        ):
            streamlit.session_state = session_state
            streamlit.button.side_effect = lambda label, **kwargs: (
                label == "Continue to total price + quality score" and not kwargs.get("disabled")
            )
            streamlit.form_submit_button.return_value = False
            _render_quality_stage(
                [{"S/N": 1, "Tenderers Name": "Tenderer"}], {}, [], "reference", "proposal"
            )
        self.assertEqual(session_state["workflow_stage"], 9)
        styled = streamlit.dataframe.call_args.args[0]
        self.assertEqual(styled.data["Quality outcome"].iloc[0], "Pass")

    def test_final_combined_ranking_uses_saved_reviewer_quality(self) -> None:
        tenderer = {"S/N": 1, "Tenderers Name": "Tenderer"}
        session_state = {
            "workflow_quality": {
                "schema_version": 5,
                "matrix_verified": True,
                "reference_hash": "reference",
                "proposal_hash": "proposal",
                "assessments": {"1": {"total_score": 50}},
            },
            "workflow_quality_manual_scores": {
                "1": {
                    "schema_version": 5,
                    "reference_hash": "reference",
                    "proposal_hash": "proposal",
                    "total_score": 30,
                },
            },
        }
        commercial = {
            "assessments": {
                "1": {"tendered_amount": Decimal("100"), "sor_amount": Decimal("50")},
            },
            "errors": {},
        }
        with (
            patch("tender_workflow_ui.st") as streamlit,
            patch("tender_workflow_ui._tenderers_after_gates", return_value=[tenderer]),
            patch("tender_workflow_ui._assessment_is_current", return_value=commercial),
        ):
            streamlit.session_state = session_state
            streamlit.button.return_value = False
            _render_price_and_results([tenderer], {}, "reference", "proposal")
        result = session_state["workflow_combined_scores"]["scores"][0]
        self.assertEqual(result["quality_score"], Decimal("30"))
        self.assertEqual(result["final_score"], Decimal("70"))

    def test_final_ranking_sorts_by_combined_score_and_excludes_failed_quality(self) -> None:
        tenderers = [
            {"S/N": 1, "Tenderers Name": "Lower price"},
            {"S/N": 2, "Tenderers Name": "Higher combined"},
            {"S/N": 3, "Tenderers Name": "Below threshold"},
        ]
        commercial = {
            "assessments": {
                "1": {"tendered_amount": Decimal("100"), "sor_amount": Decimal("50")},
                "2": {"tendered_amount": Decimal("200"), "sor_amount": Decimal("100")},
                "3": {"tendered_amount": Decimal("50"), "sor_amount": Decimal("25")},
            },
            "errors": {},
        }
        session_state = {
            "workflow_commercial": commercial,
            "workflow_debarment": {str(n): "Not Debarred" for n in (1, 2, 3)},
            "workflow_full_compliance": {"assessments": {str(n): {"status": "Pass"} for n in (1, 2, 3)}},
            "workflow_option_term": {"assessments": {str(n): {"status": "Pass"} for n in (1, 2, 3)}},
            "workflow_innovation": {"assessments": {str(n): {"status": "Pass"} for n in (1, 2, 3)}},
            "workflow_gate_decisions": {
                gate: {str(n): {"decision": "Pass"} for n in (1, 2, 3)}
                for gate in ("workflow_full_compliance", "workflow_innovation")
            },
            "workflow_quality": {
                "schema_version": 5,
                "matrix_verified": True,
                "reference_hash": "reference",
                "proposal_hash": "proposal",
                "assessments": {},
            },
            "workflow_quality_manual_scores": {
                str(serial): {
                    "schema_version": 5,
                    "reference_hash": "reference",
                    "proposal_hash": "proposal",
                    "total_score": total,
                }
                for serial, total in ((1, 30), (2, 60), (3, 29))
            },
        }
        with (
            patch("tender_workflow_ui.st") as streamlit,
            patch("tender_workflow_ui._assessment_is_current", return_value=commercial),
        ):
            streamlit.session_state = session_state
            streamlit.button.return_value = False
            _render_price_and_results(tenderers, {}, "reference", "proposal")
        ranking = streamlit.dataframe.call_args_list[-1].args[0]
        self.assertEqual([row["Tenderer"] for row in ranking], ["Higher combined", "Lower price"])
        self.assertEqual([row["Combined score (/100)"] for row in ranking], ["80.00", "70.00"])
        self.assertEqual([row["Combined Rank"] for row in ranking], [1, 2])
        self.assertEqual([row["BCT Rank"] for row in ranking], [2, 1])

    def test_quality_gate_uses_saved_reviewer_total_over_ai_total(self) -> None:
        tenderer = {"S/N": 1, "Tenderers Name": "Tenderer"}
        session_state = {
            "workflow_commercial": {"assessments": {"1": {"sor_amount": Decimal("100")}}},
            "workflow_debarment": {"1": "Not Debarred"},
            "workflow_full_compliance": {"assessments": {"1": {"status": "Pass"}}},
            "workflow_option_term": {"assessments": {"1": {"status": "Pass"}}},
            "workflow_innovation": {"assessments": {"1": {"status": "Pass"}}},
            "workflow_gate_decisions": {
                "workflow_full_compliance": {"1": {"decision": "Pass"}},
                "workflow_innovation": {"1": {"decision": "Pass"}},
            },
            "workflow_quality": {
                "schema_version": 5,
                "reference_hash": "reference",
                "proposal_hash": "proposal",
                "assessments": {"1": {"total_score": 50}},
                "matrix_verified": True,
            },
            "workflow_quality_manual_scores": {
                "1": {
                    "schema_version": 5,
                    "reference_hash": "reference",
                    "proposal_hash": "proposal",
                    "total_score": 29,
                }
            },
        }
        with patch("tender_workflow_ui.st.session_state", session_state):
            self.assertEqual(_tenderers_after_gates([tenderer], "commercial"), [])
            session_state["workflow_quality_manual_scores"]["1"]["total_score"] = 30
            self.assertEqual(
                _tenderers_after_gates([tenderer], "commercial"), [tenderer]
            )
            session_state["workflow_quality"]["matrix_verified"] = False
            self.assertEqual(_tenderers_after_gates([tenderer], "commercial"), [])

    def test_quality_gate_blocks_unverified_ai_total_without_reviewer(self) -> None:
        tenderer = {"S/N": 1, "Tenderers Name": "Tenderer"}
        session_state = {
            "workflow_commercial": {"assessments": {"1": {"sor_amount": Decimal("100")}}},
            "workflow_debarment": {"1": "Not Debarred"},
            "workflow_full_compliance": {"assessments": {"1": {"status": "Pass"}}},
            "workflow_option_term": {"assessments": {"1": {"status": "Pass"}}},
            "workflow_innovation": {"assessments": {"1": {"status": "Pass"}}},
            "workflow_gate_decisions": {
                "workflow_full_compliance": {"1": {"decision": "Pass"}},
                "workflow_innovation": {"1": {"decision": "Pass"}},
            },
            "workflow_quality": {
                "schema_version": 5,
                "reference_hash": "reference",
                "proposal_hash": "proposal",
                "assessments": {"1": {"total_score": 50, "requires_review": True}},
                "matrix_verified": True,
            },
        }
        with patch("tender_workflow_ui.st.session_state", session_state):
            self.assertEqual(_tenderers_after_gates([tenderer], "commercial"), [])
            session_state["workflow_quality"]["assessments"]["1"]["requires_review"] = False
            self.assertEqual(_tenderers_after_gates([tenderer], "commercial"), [])
            session_state["workflow_quality_manual_scores"] = {
                "1": {
                    "schema_version": 5,
                    "reference_hash": "reference",
                    "proposal_hash": "proposal",
                    "total_score": 30,
                }
            }
            self.assertEqual(_tenderers_after_gates([tenderer], "commercial"), [tenderer])

    def test_quality_review_is_blocked_when_matrix_is_not_verified(self) -> None:
        quality_state = {
            "assessments": {},
            "errors": {"1": "The uploaded evaluation matrix could not be verified."},
            "matrix_verified": False,
        }
        with (
            patch("tender_workflow_ui.st") as streamlit,
            patch(
                "tender_workflow_ui._assessment_is_current",
                return_value=quality_state,
            ),
        ):
            streamlit.session_state = {}
            streamlit.button.return_value = False
            _render_quality_stage(
                [{"S/N": 1, "Tenderers Name": "Tenderer"}],
                {},
                [],
                "reference",
                "proposal",
            )
        streamlit.data_editor.assert_not_called()
        self.assertIn("matrix", streamlit.warning.call_args.args[0])

    def test_quality_configuration_error_is_recorded_without_crashing(self) -> None:
        session_state = {}
        with (
            patch("tender_workflow_ui.st") as streamlit,
            patch("tender_workflow_ui._secret_section", return_value={}),
        ):
            streamlit.session_state = session_state
            _run_quality_assessment(
                [{"S/N": 1, "Tenderers Name": "Tenderer"}],
                {},
                [],
                "reference",
                "proposal",
            )
        state = session_state["workflow_quality"]
        self.assertFalse(state["matrix_verified"])
        self.assertIn("not configured", state["errors"]["1"])

    def test_quality_rerun_with_stale_results_runs_only_once(self) -> None:
        assessment = {
            "summary": "Recommendation.",
            "category_scores": [
                {
                    "criterion": item["criterion"],
                    "score": 0,
                    "maximum_score": item["maximum_score"],
                    "group": item["group"],
                    "finding": "Evidence reviewed.",
                    "evidence_quote": "",
                    "source_document": "",
                }
                for item in QUALITY_CRITERIA_RUBRIC
            ],
            "total_score": 0,
            "issues": [],
        }
        state = {
            "assessments": {"1": assessment},
            "errors": {},
            "matrix_verified": True,
        }
        with (
            patch("tender_workflow_ui.st") as streamlit,
            patch(
                "tender_workflow_ui._assessment_is_current",
                side_effect=[None, state],
            ),
            patch("tender_workflow_ui._run_quality_assessment") as run_assessment,
        ):
            streamlit.session_state = {}
            streamlit.button.side_effect = lambda label, **kwargs: (
                label == "Re-run AI Quality Scores"
            )
            streamlit.form_submit_button.return_value = False
            _render_quality_stage(
                [{"S/N": 1, "Tenderers Name": "Tenderer"}],
                {},
                [],
                "reference",
                "proposal",
            )
        run_assessment.assert_called_once()

    def test_quality_scoring_runs_automatically_for_eligible_candidates(
        self,
    ) -> None:
        candidates = [{"S/N": 1, "Tenderers Name": "Eligible"}]
        packages = {
            1: {
                "documents": [
                    {"file_name": "Eligible proposal.pdf", "content": b"proposal"},
                ],
            },
        }
        assessment = {
            "summary": "Scored against the matrix.",
            "category_scores": [
                {
                    "criterion": item["criterion"],
                    "score": item["score_bands"][0][0],
                    "maximum_score": item["maximum_score"],
                    "group": item["group"],
                    "status": "Assessed",
                    "finding": "Evidence reviewed.",
                    "evidence_quote": "Proposal evidence.",
                    "source_document": "Eligible proposal.pdf",
                }
                for item in QUALITY_CRITERIA_RUBRIC
            ],
            "total_score": 30,
            "threshold_status": "Meets 30/60 threshold",
            "issues": [],
        }
        quality_state = {
            "assessments": {"1": assessment},
            "errors": {},
            "matrix_verified": True,
        }

        with (
            patch("tender_workflow_ui.st") as streamlit,
            patch(
                "tender_workflow_ui._assessment_is_current",
                side_effect=[None, quality_state],
            ),
            patch("tender_workflow_ui._run_quality_assessment") as run_assessment,
        ):
            streamlit.session_state = {}
            streamlit.button.return_value = False
            streamlit.form_submit_button.return_value = False
            _render_quality_stage(
                candidates,
                packages,
                [{"file_name": "matrix.pdf", "content": b"matrix"}],
                "reference-hash",
                "proposal-hash",
            )

        run_assessment.assert_called_once_with(
            candidates,
            packages,
            [{"file_name": "matrix.pdf", "content": b"matrix"}],
            "reference-hash",
            "proposal-hash",
        )
        self.assertIn(
            "Re-run AI Quality Scores",
            [call.args[0] for call in streamlit.button.call_args_list],
        )

    def test_only_not_debarred_tenderers_are_eligible_for_full_compliance(
        self,
    ) -> None:
        not_debarred = {"S/N": 1, "Tenderers Name": "Eligible"}
        debarred = {"S/N": 2, "Tenderers Name": "Excluded"}
        session_state = {
            "workflow_debarment": {
                "1": "Not Debarred",
                "2": "Debarred",
            },
            "workflow_commercial": {
                "assessments": {
                    "1": {"sor_amount": Decimal("100")},
                    "2": {"sor_amount": Decimal("200")},
                },
            },
        }

        with patch("tender_workflow_ui.st.session_state", session_state):
            candidates = _tenderers_after_gates(
                [not_debarred, debarred],
                "debarment",
            )

        self.assertEqual(candidates, [not_debarred])

    def test_old_option_term_assessment_is_invalidated_after_parser_update(
        self,
    ) -> None:
        session_state = {
            "workflow_option_term": {
                "reference_hash": "reference",
                "proposal_hash": "proposal",
                "schema_version": 3,
                "assessments": {"1": {"status": "Unable to determine"}},
                "errors": {},
            },
        }

        with patch("tender_workflow_ui.st.session_state", session_state):
            assessment = _assessment_is_current(
                "workflow_option_term",
                "reference",
                "proposal",
            )

        self.assertIsNone(assessment)
        self.assertNotIn("workflow_option_term", session_state)

    def test_old_innovation_assessment_is_invalidated_after_prompt_update(
        self,
    ) -> None:
        session_state = {
            "workflow_innovation": {
                "reference_hash": "reference",
                "proposal_hash": "proposal",
                "schema_version": 2,
                "assessments": {},
                "errors": {
                    "1": "Response format error",
                },
            },
        }

        with patch("tender_workflow_ui.st.session_state", session_state):
            assessment = _assessment_is_current(
                "workflow_innovation",
                "reference",
                "proposal",
            )

        self.assertIsNone(assessment)
        self.assertNotIn("workflow_innovation", session_state)

    def test_old_commercial_assessment_preserves_bct_and_reextracts_sor(
        self,
    ) -> None:
        session_state = {
            "workflow_commercial": {
                "reference_hash": "reference",
                "proposal_hash": "proposal",
                "schema_version": 3,
                "assessments": {
                    "1": {
                        "tendered_amount": Decimal("250000"),
                        "tendered_evidence_quote": "BCT total: 250000",
                        "sor_amount": Decimal("263000"),
                    }
                },
                "errors": {},
            },
        }

        with patch("tender_workflow_ui.st.session_state", session_state):
            assessment = _assessment_is_current(
                "workflow_commercial",
                "reference",
                "proposal",
            )

        self.assertIsNotNone(assessment)
        self.assertEqual(assessment["schema_version"], 4)
        self.assertTrue(assessment["sor_reextract_required"])
        self.assertEqual(
            assessment["assessments"]["1"]["tendered_amount"],
            Decimal("250000"),
        )
        self.assertIsNone(assessment["assessments"]["1"]["sor_amount"])
        self.assertTrue(
            any(
                "must be re-extracted" in issue
                for issue in assessment["assessments"]["1"]["issues"]
            )
        )

    def test_previous_sor_results_are_invalidated_but_bct_is_preserved(
        self,
    ) -> None:
        session_state = {
            "workflow_commercial": {
                "reference_hash": "reference",
                "proposal_hash": "proposal",
                "schema_version": 2,
                "assessments": {
                    "1": {
                        "tendered_amount": Decimal("250000"),
                        "sor_amount": Decimal("263000"),
                        "sor_mobilisation_amount": Decimal("150000"),
                    }
                },
                "errors": {},
            },
        }

        with patch("tender_workflow_ui.st.session_state", session_state):
            assessment = _assessment_is_current(
                "workflow_commercial",
                "reference",
                "proposal",
            )

        self.assertEqual(assessment["schema_version"], 4)
        self.assertEqual(
            assessment["assessments"]["1"]["tendered_amount"],
            Decimal("250000"),
        )
        self.assertIsNone(assessment["assessments"]["1"]["sor_amount"])
        self.assertTrue(assessment["sor_reextract_required"])
        self.assertFalse(assessment["sor_extraction_complete"])

    def test_option_term_result_displays_extracted_worksheet_names(self) -> None:
        result = {
            "finding": "The worksheet tab was found.",
            "evidence_quote": "[Sheet: Option Term]",
            "source_document": "schedule.xlsx",
            "worksheets_found": [
                {
                    "source_document": "schedule.xlsx",
                    "worksheet": "Option Term",
                }
            ],
            "issues": [],
        }

        with (
            patch("tender_workflow_ui.st.write"),
            patch("tender_workflow_ui.st.caption"),
            patch("tender_workflow_ui.st.dataframe") as dataframe,
            patch("tender_workflow_ui.st.info"),
            patch("tender_workflow_ui.st.warning"),
        ):
            _display_option_term(result)

        self.assertEqual(dataframe.call_args.args[0], result["worksheets_found"])

