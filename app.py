import hashlib
import hmac
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

import streamlit as st
from openai import OpenAI, OpenAIError
from pypdf.errors import FileNotDecryptedError, PdfReadError

from tender_summary_rag import analyze_tender_pdf
from evaluation_criteria_rag import (
    CRITERIA_EXTRACTION_SCHEMA_VERSION,
    extract_evaluation_criteria,
    is_current_criteria_extraction,
)


PROPOSAL_DOCUMENT_TYPES = [
    "pdf",
    "doc",
    "docx",
    "docm",
    "dot",
    "dotx",
    "dotm",
    "rtf",
    "odt",
    "xls",
    "xlsx",
    "xlsm",
    "xlsb",
    "xlt",
    "xltx",
    "xltm",
    "csv",
    "ods",
    "ppt",
    "pptx",
    "pptm",
    "pps",
    "ppsx",
    "ppsm",
    "pot",
    "potx",
    "potm",
    "odp",
    "zip",
    "png",
    "jpg",
    "jpeg",
    "gif",
    "bmp",
    "tif",
    "tiff",
    "webp",
    "svg",
    "heic",
    "heif",
    "avif",
    "ico",
]

EVALUATION_DOCUMENT_TYPES = [
    "pdf",
    "docx",
    "docm",
    "dotx",
    "dotm",
    "rtf",
    "odt",
    "xls",
    "xlsx",
    "xlsm",
    "xlsb",
    "xlt",
    "xltx",
    "xltm",
    "csv",
    "ods",
]


st.set_page_config(
    page_title="INTEGRAL | Tender Evaluation",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="collapsed",
)

st.markdown(
    """
    <style>
    .stApp {
        background:
            radial-gradient(ellipse at 10% 12%, #e8f4f0 0, transparent 34%),
            #f7f9fc;
    }
    .block-container {
        max-width: 1180px;
        padding-top: 2.2rem;
        padding-bottom: 3rem;
    }
    .brand {
        color: #173a46;
        font-size: 0.9rem;
        font-weight: 750;
        letter-spacing: 0.18em;
        margin-top: 0.75rem;
    }
    .eyebrow {
        color: #16816e;
        font-size: 0.75rem;
        font-weight: 750;
        letter-spacing: 0.16em;
        text-transform: uppercase;
    }
    .hero-title {
        color: #173a46;
        font-size: clamp(2.5rem, 5vw, 4.1rem);
        font-weight: 760;
        letter-spacing: -0.055em;
        line-height: 1.02;
        margin: 0.65rem 0 1rem;
    }
    .hero-copy {
        color: #51666d;
        font-size: 1.08rem;
        line-height: 1.75;
        max-width: 39rem;
    }
    .feature-strip {
        background: rgba(255, 255, 255, 0.78);
        border: 1px solid #e3ebe9;
        border-radius: 16px;
        color: #36545b;
        font-size: 0.91rem;
        line-height: 1.5;
        margin-top: 1.35rem;
        padding: 1rem 1.1rem;
    }
    [data-testid="stVerticalBlockBorderWrapper"] {
        background: #ffffff;
        border: 1px solid #e8edee;
        border-radius: 22px;
        box-shadow: 0 20px 60px rgba(27, 58, 68, 0.09);
        padding: 1.4rem 1.5rem 1rem;
    }
    .login-title {
        color: #173a46;
        font-size: 1.65rem;
        font-weight: 720;
        letter-spacing: -0.035em;
        margin: 0.25rem 0 0.25rem;
    }
    .login-copy {
        color: #697b80;
        font-size: 0.95rem;
        margin-bottom: 1.2rem;
    }
    [data-testid="stForm"] {
        border: 0;
        padding: 0;
    }
    [data-testid="stTextInput"] label {
        color: #314d54;
        font-weight: 600;
    }
    [data-testid="stButton"] button,
    [data-testid="stFormSubmitButton"] button {
        background: #147c6b;
        border: 0;
        border-radius: 10px;
        color: white;
        font-weight: 700;
    }
    [data-testid="stFormSubmitButton"] button {
        min-height: 2.9rem;
        width: 100%;
    }
    [data-testid="stButton"] button:hover,
    [data-testid="stFormSubmitButton"] button:hover {
        background: #106858;
        color: white;
    }
    .footnote {
        color: #819095;
        font-size: 0.8rem;
        margin-top: 2rem;
        text-align: center;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


def _format_tendered_amount(amount: int | float | None) -> str:
    return f"{amount:,.2f}" if amount is not None else ""


def _normalize_edited_tendered_amount(value: object) -> str:
    if value is None or (isinstance(value, str) and not value.strip()):
        return ""
    if not isinstance(value, str):
        raise ValueError("Tendered amount must be entered as a number.")

    amount_text = value.strip()
    if not re.fullmatch(
        r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{1,2})?",
        amount_text,
    ):
        raise ValueError(
            "Tendered amount must be numeric with up to two decimal places."
        )
    try:
        amount = Decimal(amount_text.replace(",", ""))
    except InvalidOperation as error:
        raise ValueError("Tendered amount must be numeric.") from error
    if not amount.is_finite() or amount < 0:
        raise ValueError("Tendered amount must be a non-negative number.")
    return f"{amount:,.2f}"


def _evaluation_criteria_source_hash(
    criteria_document: dict,
) -> str:
    digest = hashlib.sha256()
    digest.update(criteria_document["file_name"].encode("utf-8"))
    digest.update(b"\0")
    digest.update(criteria_document["content"])
    digest.update(b"\0")
    return digest.hexdigest()


def _render_proposal_uploads(results, file_hash: str) -> None:
    st.title("Upload tenderer proposal documents")
    st.write("Upload one or more proposal files for each confirmed tenderer.")
    st.write(
        f"**Tender Reference No.:** "
        f"{results['tender_reference_no'] or 'Not found before RESPONSE DETAILS'}"
    )
    st.write(
        f"**Tender Title:** "
        f"{results['tender_title'] or 'Not found before RESPONSE DETAILS'}"
    )
    if st.button("Back to edit tenderers"):
        st.session_state.pop("review_confirmed_file_hash", None)
        st.session_state.pop("tenderer_proposal_documents", None)
        st.session_state.pop("evaluation_documents_page_file_hash", None)
        st.session_state.pop("tender_submission_evaluation_page_file_hash", None)
        st.session_state.pop("tender_evaluation_documents", None)
        st.session_state.pop("evaluation_criteria_extraction", None)
        st.session_state["return_to_tenderer_editor"] = True
        st.rerun()

    saved_proposal_documents = st.session_state.get(
        "tenderer_proposal_documents",
        {},
    )
    proposal_documents = {}
    for tenderer in st.session_state["confirmed_tenderers"]:
        serial_number = tenderer["S/N"]
        with st.container(border=True):
            st.subheader(tenderer["Tenderers Name"])
            st.write(
                f"**S/N:** {serial_number} · "
                f"**Tendered Amount (SGD):** "
                f"{tenderer['Tendered Amount (SGD)'] or 'Not provided'}"
            )
            uploaded_documents = st.file_uploader(
                "Upload proposal documents",
                type=PROPOSAL_DOCUMENT_TYPES,
                accept_multiple_files=True,
                key=f"proposal_documents_{file_hash}_{serial_number}",
                help=(
                    "Supported formats: PDF, Word, Excel, PowerPoint, ZIP, "
                    "and image files."
                ),
            )
            selected_documents = [
                {
                    "file_name": document.name,
                    "content_type": document.type,
                    "content": document.getvalue(),
                }
                for document in uploaded_documents
            ]
            if not selected_documents:
                selected_documents = saved_proposal_documents.get(
                    serial_number,
                    [],
                )
            proposal_documents[serial_number] = selected_documents
            if selected_documents:
                st.caption(
                    f"{len(selected_documents)} document(s) selected: "
                    + ", ".join(
                        document["file_name"] for document in selected_documents
                    )
                )
            else:
                st.caption("No proposal documents uploaded yet.")

    st.session_state["tenderer_proposal_documents"] = proposal_documents
    st.info("Uploaded files are held in this app session for further processing.")
    if st.button("Continue", type="primary"):
        st.session_state["evaluation_documents_page_file_hash"] = file_hash
        st.rerun()


def _render_evaluation_document_uploads(file_hash: str) -> None:
    st.title("Upload tender evaluation documents")
    st.write(
        "Upload the documents used to evaluate the tender. They will be held "
        "in this app session for further processing."
    )
    if st.button("Back to proposal uploads"):
        st.session_state.pop("evaluation_documents_page_file_hash", None)
        st.session_state.pop("tender_submission_evaluation_page_file_hash", None)
        st.rerun()

    saved_documents = st.session_state.get("tender_evaluation_documents", {})
    evaluation_documents = {}
    with st.container(border=True):
        st.subheader("Tender Evaluation Criteria")
        uploaded_document = st.file_uploader(
            "Upload Tender Evaluation Criteria document",
            type=EVALUATION_DOCUMENT_TYPES,
            key=f"tender_evaluation_criteria_{file_hash}",
        )
        if uploaded_document is not None:
            evaluation_documents["criteria"] = {
                "file_name": uploaded_document.name,
                "content_type": uploaded_document.type,
                "content": uploaded_document.getvalue(),
            }
        elif "criteria" in saved_documents:
            evaluation_documents["criteria"] = saved_documents["criteria"]
            st.caption(
                f"Previously selected: {saved_documents['criteria']['file_name']}"
            )

    criteria_document = evaluation_documents.get("criteria")
    source_hash = None
    if criteria_document is not None:
        source_hash = _evaluation_criteria_source_hash(criteria_document)

    saved_extraction = st.session_state.get("evaluation_criteria_extraction")
    if (
        saved_extraction is not None
        and not is_current_criteria_extraction(saved_extraction, source_hash)
    ):
        extraction_matches_sources = (
            isinstance(saved_extraction, dict)
            and saved_extraction.get("source_hash") == source_hash
        )
        st.session_state.pop("evaluation_criteria_extraction", None)
        saved_extraction = None
        if extraction_matches_sources:
            st.info(
                "The saved criteria extraction has an outdated format. Click "
                "**Extract Criteria** to refresh it."
            )

    st.caption(
        "Criteria are classified as critical only when the uploaded documents "
        "explicitly label them as critical."
    )
    if st.button("Extract Criteria"):
        if criteria_document is None:
            st.error("Upload the Tender Evaluation Criteria document first.")
        else:
            openai_settings = st.secrets.get("openai", {})
            api_key = str(openai_settings.get("api_key", "")).strip()
            model = str(openai_settings.get("model", "gpt-4o-mini")).strip()
            if not api_key:
                st.error("AI extraction is not configured. Add an [openai] API key.")
            else:
                st.session_state.pop("evaluation_criteria_extraction", None)
                for category in ("critical", "other"):
                    st.session_state.pop(
                        f"evaluation_{category}_criteria_editor_{source_hash}",
                        None,
                    )
                try:
                    extracted_criteria = extract_evaluation_criteria(
                        criteria_document,
                        OpenAI(api_key=api_key),
                        model,
                    )
                    st.session_state["evaluation_criteria_extraction"] = {
                        "source_hash": source_hash,
                        "schema_version": CRITERIA_EXTRACTION_SCHEMA_VERSION,
                        **extracted_criteria,
                    }
                except (OpenAIError, ValueError) as error:
                    st.error(f"Unable to extract evaluation criteria: {error}")

    saved_extraction = st.session_state.get("evaluation_criteria_extraction")
    if is_current_criteria_extraction(saved_extraction, source_hash):
        st.subheader("Critical Criteria")
        if saved_extraction["critical_criteria"]:
            st.data_editor(
                saved_extraction["critical_criteria"],
                hide_index=True,
                use_container_width=True,
                num_rows="dynamic",
                column_config={
                    "S/N": st.column_config.NumberColumn(
                        "S/N",
                        disabled=True,
                    ),
                },
                key=(
                    f"evaluation_critical_criteria_editor_{source_hash}_"
                    f"{CRITERIA_EXTRACTION_SCHEMA_VERSION}"
                ),
            )
        else:
            st.caption("No explicitly labeled critical criteria were found.")

        st.subheader("Other Criteria")
        if saved_extraction["other_criteria"]:
            st.data_editor(
                saved_extraction["other_criteria"],
                hide_index=True,
                use_container_width=True,
                num_rows="dynamic",
                column_config={
                    "S/N": st.column_config.NumberColumn(
                        "S/N",
                        disabled=True,
                    )
                },
                key=(
                    f"evaluation_other_criteria_editor_{source_hash}_"
                    f"{CRITERIA_EXTRACTION_SCHEMA_VERSION}"
                ),
            )
        else:
            st.caption("No other evaluation criteria were found.")

    with st.container(border=True):
        st.subheader("Technical Requirement Documents")
        st.write(
            "Examples include the Project Brief, Tender Specification, and any "
            "annexes related to the technical requirements."
        )
        uploaded_documents = st.file_uploader(
            "Upload technical requirement documents",
            type=EVALUATION_DOCUMENT_TYPES,
            accept_multiple_files=True,
            key=f"tender_evaluation_technical_requirements_{file_hash}",
        )
        technical_documents = [
            {
                "file_name": document.name,
                "content_type": document.type,
                "content": document.getvalue(),
            }
            for document in uploaded_documents
        ]
        if not technical_documents:
            technical_documents = saved_documents.get("technical_requirements", [])
        if technical_documents:
            evaluation_documents["technical_requirements"] = technical_documents
            st.caption(
                f"{len(technical_documents)} document(s) selected: "
                + ", ".join(
                    document["file_name"] for document in technical_documents
                )
            )

    st.session_state["tender_evaluation_documents"] = evaluation_documents
    if st.button("Continue to Evaluate Tender Submissions", type="primary"):
        st.session_state["tender_submission_evaluation_page_file_hash"] = file_hash
        st.rerun()


def _render_tender_submission_evaluation_placeholder() -> None:
    st.title("Evaluate Tender Submissions")
    st.info("The tender submission evaluation workflow will be added here.")
    if st.button("Back to tender evaluation documents"):
        st.session_state.pop("tender_submission_evaluation_page_file_hash", None)
        st.rerun()


def render_workspace() -> None:
    """Render the app content available after a successful demo login."""
    username = st.session_state.get("username", "")
    header, logout = st.columns([5, 1])
    with header:
        st.markdown('<div class="brand">INTEGRAL</div>', unsafe_allow_html=True)
    with logout:
        if st.button("Log out", use_container_width=True):
            st.session_state.pop("authenticated", None)
            st.session_state.pop("username", None)
            st.rerun()

    results = st.session_state.get("analysis_results")
    file_hash = st.session_state.get("analysis_file_hash")
    if (
        results
        and file_hash
        and st.session_state.get("review_confirmed_file_hash") == file_hash
    ):
        if (
            st.session_state.get("tender_submission_evaluation_page_file_hash")
            == file_hash
        ):
            _render_tender_submission_evaluation_placeholder()
        elif (
            st.session_state.get("evaluation_documents_page_file_hash")
            == file_hash
        ):
            _render_evaluation_document_uploads(file_hash)
        else:
            _render_proposal_uploads(results, file_hash)
        return

    st.title(f"Welcome, {username}")
    st.write(
        "Upload a GeBIZ Tender Summary - Supplier Responses PDF to extract its tender details."
    )

    openai_settings = st.secrets.get("openai", {})
    api_key = str(openai_settings.get("api_key", "")).strip()
    model = str(openai_settings.get("model", "gpt-4o-mini")).strip()
    if not api_key:
        st.info(
            "AI extraction is not configured. Add an [openai] section with an "
            "API key to `.streamlit/secrets.toml` as described in the README."
        )

    uploaded_file = st.file_uploader(
        "GeBIZ Tender Summary - Supplier Responses",
        type=["pdf"],
        help=(
            "Text PDFs and scanned/image-heavy PDFs are supported. Image-heavy "
            "pages are rendered and analyzed with the configured OpenAI vision model."
        ),
    )
    if uploaded_file is None:
        if not st.session_state.get("return_to_tenderer_editor"):
            return
        pdf_bytes = st.session_state.get("analysis_pdf_bytes")
        if pdf_bytes is None:
            st.error("The tender summary is no longer available. Please upload it again.")
            return
    else:
        pdf_bytes = uploaded_file.getvalue()
        st.session_state["analysis_pdf_bytes"] = pdf_bytes
        st.session_state.pop("return_to_tenderer_editor", None)

    if len(pdf_bytes) > 25 * 1024 * 1024:
        st.error("The PDF exceeds the 25 MB upload limit.")
        return

    file_hash = hashlib.sha256(pdf_bytes).hexdigest()
    if st.session_state.get("analysis_file_hash") != file_hash:
        st.session_state.analysis_file_hash = file_hash
        st.session_state.pop("analysis_results", None)
        st.session_state.pop("confirmed_tenderers", None)
        st.session_state.pop("review_confirmed_file_hash", None)
        st.session_state.pop("evaluation_documents_page_file_hash", None)
        st.session_state.pop("tender_submission_evaluation_page_file_hash", None)
        st.session_state.pop("tender_evaluation_documents", None)
        st.session_state.pop("evaluation_criteria_extraction", None)

    if st.button("Analyze tender summary", type="primary", disabled=not api_key):
        try:
            with st.spinner("Reading and analyzing the tender summary..."):
                st.session_state.analysis_results = analyze_tender_pdf(
                    pdf_bytes,
                    OpenAI(api_key=api_key),
                    model,
                )
        except (PdfReadError, FileNotDecryptedError, ValueError, OpenAIError) as error:
            st.session_state.pop("analysis_results", None)
            st.error(f"Unable to analyze this PDF: {error}")

    results = st.session_state.get("analysis_results")
    if results:
        for warning in results.get("extraction_warnings", []):
            st.warning(warning)
        if results.get("response_value_pages"):
            st.caption(
                "RESPONSE VALUE section found on page(s): "
                + ", ".join(map(str, results["response_value_pages"]))
            )
        if results.get("response_details_found"):
            st.caption("Tenderer extraction stopped before the RESPONSE DETAILS section.")
        if results.get("pages_read"):
            st.caption(
                "Pages read: " + ", ".join(map(str, results["pages_read"]))
            )
        if results.get("visual_pages"):
            st.caption(
                "Vision analysis was used on page(s): "
                + ", ".join(map(str, results["visual_pages"]))
            )

        st.subheader("Tender details")
        st.write(
            f"**Tender Reference No.:** "
            f"{results['tender_reference_no'] or 'Not found before RESPONSE DETAILS'}"
        )
        st.write(
            f"**Tender Title:** "
            f"{results['tender_title'] or 'Not found before RESPONSE DETAILS'}"
        )
        if results["metadata_pages"]:
            st.caption(
                "Metadata source page(s): "
                + ", ".join(map(str, results["metadata_pages"]))
            )

        st.subheader("Tenderers")
        if results["tenderers"]:
            tenderer_rows = st.session_state.get("confirmed_tenderers")
            if tenderer_rows is None:
                tenderer_rows = [
                    {
                        "S/N": index,
                        "Tenderers Name": tenderer["name"],
                        "Tendered Amount (SGD)": _format_tendered_amount(
                            tenderer["tendered_amount"]
                        ),
                    }
                    for index, tenderer in enumerate(results["tenderers"], start=1)
                ]
            else:
                tenderer_rows = [
                    {
                        "S/N": tenderer["S/N"],
                        "Tenderers Name": tenderer["Tenderers Name"],
                        "Tendered Amount (SGD)": tenderer["Tendered Amount (SGD)"],
                    }
                    for tenderer in tenderer_rows
                ]

            edited_tenderers = st.data_editor(
                tenderer_rows,
                hide_index=True,
                use_container_width=True,
                num_rows="fixed",
                key=f"tenderers_editor_{file_hash}",
                column_config={
                    "S/N": st.column_config.NumberColumn(
                        "S/N",
                        min_value=1,
                        step=1,
                        format="%d",
                    ),
                    "Tenderers Name": st.column_config.TextColumn(
                        "Tenderers Name",
                        required=True,
                    ),
                    "Tendered Amount (SGD)": st.column_config.TextColumn(
                        "Tendered Amount (SGD)",
                    ),
                },
            )
            if st.button("Confirm", type="primary"):
                edited_rows = edited_tenderers
                serial_numbers = []
                confirmed_rows = []
                invalid_rows = False
                for row_index, row in enumerate(edited_rows):
                    serial_number = row.get("S/N")
                    name = row.get("Tenderers Name")
                    amount_text = row.get("Tendered Amount (SGD)", "")
                    try:
                        normalized_serial = int(serial_number)
                    except (TypeError, ValueError, OverflowError):
                        invalid_rows = True
                        break
                    try:
                        amount = _normalize_edited_tendered_amount(amount_text)
                    except ValueError:
                        invalid_rows = True
                        break
                    if (
                        isinstance(serial_number, bool)
                        or normalized_serial != serial_number
                        or normalized_serial < 1
                        or not isinstance(name, str)
                        or not name.strip()
                    ):
                        invalid_rows = True
                        break
                    serial_numbers.append(normalized_serial)
                    confirmed_rows.append(
                        {
                            "S/N": normalized_serial,
                            "Tenderers Name": name.strip(),
                            "Tendered Amount (SGD)": amount,
                            "Source page": results["tenderers"][row_index][
                                "source_page"
                            ],
                        }
                    )

                if (
                    invalid_rows
                    or len(serial_numbers) != len(set(serial_numbers))
                ):
                    st.error(
                        "Please enter a non-empty tenderer name and a unique positive "
                        "whole number for each S/N. Tendered amounts must be numbers "
                        "with up to two decimal places and optional valid thousand separators."
                    )
                else:
                    st.session_state["confirmed_tenderers"] = confirmed_rows
                    st.session_state["tenderer_proposal_documents"] = {}
                    st.session_state.pop("evaluation_documents_page_file_hash", None)
                    st.session_state.pop(
                        "tender_submission_evaluation_page_file_hash",
                        None,
                    )
                    st.session_state.pop("tender_evaluation_documents", None)
                    st.session_state.pop("evaluation_criteria_extraction", None)
                    st.session_state["review_confirmed_file_hash"] = file_hash
                    st.session_state.pop("return_to_tenderer_editor", None)
                    st.rerun()
        else:
            st.warning(
                "No tenderers could be identified before the RESPONSE DETAILS section."
            )


if st.session_state.get("authenticated", False):
    render_workspace()
    st.stop()

auth_settings = st.secrets.get("auth", {})
expected_username = str(auth_settings.get("username", "")).strip()
expected_password = str(auth_settings.get("password", ""))
credentials_configured = bool(expected_username and expected_password)

st.markdown('<div class="brand">INTEGRAL</div>', unsafe_allow_html=True)
st.write("")

welcome, login = st.columns([1.2, 0.85], gap="large", vertical_alignment="center")

with welcome:
    st.markdown('<div class="eyebrow">A clearer way to evaluate</div>', unsafe_allow_html=True)
    st.markdown(
        '<div class="hero-title">Better decisions.<br>Stronger governance.</div>',
        unsafe_allow_html=True,
    )
    st.markdown(
        """
        <div class="hero-copy">
            Innovation Tender Evaluation, Governance &amp; Review, powered by
            Artificial Intelligence — bringing structure, transparency, and
            thoughtful oversight to every tender.
        </div>
        """,
        unsafe_allow_html=True,
    )

    illustration_path = Path(__file__).parent / "assets" / "integral-evaluation.svg"
    illustration = illustration_path.read_text(encoding="utf-8")
    st.image(illustration, use_column_width=True)
    st.markdown(
        """
        <div class="feature-strip">
            <strong>One connected process</strong><br>
            Assess the proposal &nbsp;·&nbsp; Compare consistently &nbsp;·&nbsp;
            Review with confidence
        </div>
        """,
        unsafe_allow_html=True,
    )

with login:
    if not credentials_configured:
        st.info(
            "Login is not configured yet. Add an [auth] section with a username "
            "and password to `.streamlit/secrets.toml` as described in the README."
        )

    with st.container(border=True):
        st.markdown('<div class="eyebrow">Welcome back</div>', unsafe_allow_html=True)
        st.markdown('<div class="login-title">Sign in</div>', unsafe_allow_html=True)
        st.markdown(
            '<div class="login-copy">Enter your account details to continue.</div>',
            unsafe_allow_html=True,
        )
        with st.form("login_form", clear_on_submit=False):
            username = st.text_input("Username")
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button(
                "Sign in",
                disabled=not credentials_configured,
            )

    if submitted:
        username_matches = hmac.compare_digest(
            username.strip().encode("utf-8"),
            expected_username.encode("utf-8"),
        )
        password_matches = hmac.compare_digest(
            password.encode("utf-8"),
            expected_password.encode("utf-8"),
        )
        if username_matches and password_matches:
            st.session_state.authenticated = True
            st.session_state.username = expected_username
            st.rerun()
        else:
            st.error("The username or password is incorrect.")

st.markdown(
    '<div class="footnote">INTEGRAL · Innovation Tender Evaluation, Governance &amp; Review</div>',
    unsafe_allow_html=True,
)
