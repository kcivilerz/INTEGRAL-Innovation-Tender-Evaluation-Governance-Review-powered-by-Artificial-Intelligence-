import hashlib
import re
from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import PurePosixPath, PureWindowsPath

import pandas as pd
import streamlit as st
from openai import OpenAI, OpenAIError
from pypdf import PdfReader
from pypdf.errors import FileNotDecryptedError, PdfReadError
from streamlit.errors import StreamlitSecretNotFoundError

from evaluation_criteria_rag import (
    QUALITY_CRITERIA_RUBRIC,
    QUALITY_SCORE_THRESHOLD,
    SOR_OPTION_TERM_WORKSHEET_NAME,
    assess_development_and_innovation,
    assess_full_compliance,
    assess_option_term_worksheet,
    assess_tender_quality,
    extract_bct_submission_values,
    extract_option_term_sor_values,
    extract_technical_requirement_reference_text,
    validate_quality_matrix,
)
from tender_price_scoring import (
    SOR_PRICE_WEIGHT,
    TENDERED_PRICE_WEIGHT,
    TendererPriceInput,
    calculate_combined_tender_scores,
    calculate_price_component_scores,
    calculate_tender_price_scores,
)


_REFERENCE_FILE_TYPES = [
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
_ASSESSMENT_KEYS = (
    "workflow_full_compliance",
    "workflow_option_term",
    "workflow_innovation",
    "workflow_quality",
    "workflow_commercial",
)
_ASSESSMENT_SCHEMA_VERSIONS = {
    "workflow_quality": 5,
    "workflow_innovation": 3,
    "workflow_option_term": 4,
    "workflow_commercial": 4,
}


def clear_tender_workflow_state() -> None:
    for key in list(st.session_state.keys()):
        if key.startswith("workflow_"):
            st.session_state.pop(key, None)


def _secret_section(section: str) -> dict:
    try:
        return st.secrets.get(section, {})
    except StreamlitSecretNotFoundError:
        return {}


def _uploaded_documents(files) -> list[dict]:
    return [
        {
            "file_name": file.name,
            "content_type": file.type or "",
            "content": file.getvalue(),
        }
        for file in files
    ]


def _extract_tenderer_name_from_text(text: str) -> str | None:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    tenderer_label = re.compile(
        r"^(?:name\s+(?:(?:and\s+address\s+of|of)\s+)?(?:the\s+)?tenderer|"
        r"tenderer(?:['\u2019]s)?\s+name|bidder(?:['\u2019]s)?\s+name)"
        r"\s*[:\-\u2013]?\s*(.*)$",
        re.IGNORECASE,
    )
    for index, line in enumerate(lines):
        match = tenderer_label.match(line)
        if not match:
            continue
        name = match.group(1).strip(" \t:;|-\u2013")
        if not name and index + 1 < len(lines):
            name = lines[index + 1].strip()
        if name and not re.match(
            r"^(?:address|date|telephone|contact|uen)\b",
            name,
            re.IGNORECASE,
        ):
            return name
    return None


def _extract_tenderer_name_from_pdf(file_name: str, content: bytes) -> str | None:
    try:
        reader = PdfReader(BytesIO(content))
    except (FileNotDecryptedError, PdfReadError, ValueError) as error:
        raise ValueError(
            f"Unable to read {file_name} to identify the tenderer: {error}"
        ) from error
    if reader.is_encrypted:
        raise ValueError(
            f"{file_name} is password-protected and cannot be used to identify "
            "the tenderer."
        )
    try:
        page_text = []
        for page_number, page in enumerate(reader.pages):
            if page_number == 5:
                break
            page_text.append(page.extract_text() or "")
    except (FileNotDecryptedError, PdfReadError, ValueError) as error:
        raise ValueError(
            f"Unable to extract tenderer details from {file_name}: {error}"
        ) from error
    return _extract_tenderer_name_from_text("\n".join(page_text))


def _filename_tenderer_prefix(file_name: str) -> str | None:
    stem = PurePosixPath(file_name).stem
    prefix, separator, _ = stem.partition("_")
    candidate = prefix.strip(" _-.")
    letter_count = len(re.sub(r"[^A-Za-z]", "", candidate))
    if (
        not separator
        or letter_count < 4
        or re.match(r"^[A-Za-z]\d+[-.]\d+", candidate)
    ):
        return None
    return candidate


def _infer_tenderer_name_from_files(files: list[dict]) -> str:
    form_of_tender_names = []
    filename_prefixes = []
    for item in files:
        file_name = item["file_name"]
        stem = PurePosixPath(file_name).stem
        compact_stem = re.sub(r"[^a-z0-9]", "", stem.casefold())
        if (
            PurePosixPath(file_name).suffix.casefold() == ".pdf"
            and (
                "formoftender" in compact_stem
                or "fot" in compact_stem
            )
        ):
            tenderer_name = _extract_tenderer_name_from_pdf(
                file_name,
                item["content"],
            )
            if tenderer_name:
                form_of_tender_names.append(tenderer_name)
        prefix = _filename_tenderer_prefix(file_name)
        if prefix:
            filename_prefixes.append(prefix)

    def normalize(name: str) -> str:
        return re.sub(r"[^a-z0-9]", "", name.casefold())

    form_names_by_key = {
        normalize(name): name for name in form_of_tender_names
    }
    if len(form_names_by_key) > 1:
        raise ValueError(
            "The uploaded Form of Tender files identify different tenderers. "
            "Upload one tenderer's files per batch."
        )
    filename_names_by_key = {
        normalize(name): name for name in filename_prefixes
    }
    if len(filename_names_by_key) > 1:
        if not form_names_by_key:
            raise ValueError(
                "The uploaded filenames identify more than one tenderer. "
                "Upload one tenderer's files per batch."
            )
        form_name_key = next(iter(form_names_by_key))
        if any(
            prefix_key not in form_name_key and form_name_key not in prefix_key
            for prefix_key in filename_names_by_key
        ):
            raise ValueError(
                "The tenderer name in the Form of Tender does not match the "
                "tenderer names in the uploaded filenames."
            )

    if form_names_by_key:
        return next(iter(form_names_by_key.values()))
    if filename_names_by_key:
        return next(iter(filename_names_by_key.values()))

    stems = [PurePosixPath(item["file_name"]).stem for item in files]
    shared_names = {}
    for index, left in enumerate(stems):
        for right in stems[index + 1 :]:
            common_length = 0
            for left_char, right_char in zip(left, right):
                if left_char.casefold() != right_char.casefold():
                    break
                common_length += 1
            candidate = left[:common_length].rstrip(" _-.")
            letters = re.sub(r"[^A-Za-z]", "", candidate)
            is_camel_case = (
                any(char.islower() for char in candidate)
                and any(char.isupper() for char in candidate[1:])
            )
            if (
                len(letters) >= 5
                and (
                    is_camel_case
                    or (candidate.isupper() and len(letters) >= 5)
                )
                and re.fullmatch(r"[A-Za-z][A-Za-z .&'-]*[A-Za-z]", candidate)
            ):
                shared_names[normalize(candidate)] = candidate
    if len(shared_names) == 1:
        return next(iter(shared_names.values()))
    if len(shared_names) > 1:
        raise ValueError(
            "The uploaded filenames have multiple possible tenderer names. "
            "Upload one tenderer's files in a folder named for the tenderer."
        )
    raise ValueError(
        "The tenderer could not be identified from the loose filenames or "
        "Form of Tender text. Include a text-readable Form of Tender with a "
        "'Name of Tenderer' field, or upload the files inside a folder named "
        "for the tenderer."
    )


def _group_proposal_files(
    uploaded_files: list[dict],
    upload_layout: str,
) -> list[dict]:
    maximum_file_size = 25 * 1024 * 1024
    maximum_total_size = 100 * 1024 * 1024
    maximum_file_count = 200
    prepared_files = []
    file_parts_count = []
    for uploaded_file in uploaded_files:
        file_name = uploaded_file["file_name"].replace("\\", "/")
        posix_path = PurePosixPath(file_name)
        windows_path = PureWindowsPath(file_name)
        if (
            not file_name
            or posix_path.is_absolute()
            or windows_path.is_absolute()
            or windows_path.drive
            or ".." in posix_path.parts
            or ".." in windows_path.parts
        ):
            raise ValueError(
                f"The uploaded submission path is unsafe: {file_name!r}."
            )
        if (
            posix_path.parts[0] == "__MACOSX"
            or posix_path.name == ".DS_Store"
        ):
            continue
        if posix_path.suffix.casefold() == ".zip":
            raise ValueError(
                f"{file_name} is a ZIP file. Upload extracted PDF, Excel, or "
                "other supported documents in tenderer folders."
            )
        content = uploaded_file["content"]
        if len(content) > maximum_file_size:
            raise ValueError(f"{file_name} exceeds the 25 MB per-file limit.")
        file_parts_count.append(len(posix_path.parts))
        prepared_files.append(
            {
                "parts": posix_path.parts,
                "file_name": file_name,
                "content_type": uploaded_file.get("content_type", ""),
                "content": content,
            }
        )

    if not prepared_files:
        raise ValueError("The selected upload contains no usable submission files.")

    flat_file_upload = all(count == 1 for count in file_parts_count)
    if any(count == 1 for count in file_parts_count) and not flat_file_upload:
        raise ValueError(
            "Upload either individual tenderer-named files or folders, not a "
            "mixture of both."
        )

    if flat_file_upload:
        filename_prefixes = [
            _filename_tenderer_prefix(item["file_name"])
            for item in prepared_files
        ]
        if any(prefix is None for prefix in filename_prefixes):
            tenderer_name = _infer_tenderer_name_from_files(prepared_files)
            for item in prepared_files:
                item["parts"] = (
                    tenderer_name,
                    PurePosixPath(item["file_name"]).name,
                )
        else:
            for item, tenderer_name in zip(prepared_files, filename_prefixes):
                item["parts"] = (
                    tenderer_name,
                    PurePosixPath(item["file_name"]).name,
                )
    elif upload_layout == "Files named by tenderer":
        raise ValueError(
            "Select individual files named "
            "'<TendererName>_<number>_<document name>' or change to a folder "
            "upload option."
        )

    if (
        not flat_file_upload
        and upload_layout == "Parent folder containing tenderer folders"
    ):
        if any(len(item["parts"]) < 3 for item in prepared_files):
            raise ValueError(
                "The selected parent folder must contain one subfolder per "
                "tenderer, with documents inside each subfolder."
            )
        roots = {item["parts"][0].casefold() for item in prepared_files}
        if len(roots) != 1:
            raise ValueError(
                "When selecting a parent folder, all tenderer folders must be "
                "inside that same parent."
            )
    elif upload_layout not in {
        "One folder per tenderer",
        "Parent folder containing tenderer folders",
        "Files named by tenderer",
    }:
        raise ValueError("Choose a supported tenderer upload layout.")

    grouped_files: dict[str, dict] = {}
    parent_upload = (
        not flat_file_upload
        and upload_layout == "Parent folder containing tenderer folders"
    )
    for item in prepared_files:
        parts = item["parts"]
        tenderer_name = parts[1] if parent_upload else parts[0]
        document_parts = parts[2:] if parent_upload else parts[1:]
        if not document_parts:
            raise ValueError(
                f"{item['file_name']} does not identify a file inside a "
                "tenderer folder."
            )
        key = tenderer_name.casefold()
        group = grouped_files.setdefault(
            key,
            {
                "name": tenderer_name.strip(),
                "documents": [],
                "total_size": 0,
            },
        )
        if not group["name"]:
            raise ValueError("Tenderer folder names cannot be empty.")
        group["documents"].append(
            {
                "file_name": (
                    f"{tenderer_name}/{'/'.join(document_parts)}"
                ),
                "content_type": item["content_type"],
                "content": item["content"],
            }
        )
        group["total_size"] += len(item["content"])
        if len(group["documents"]) > maximum_file_count:
            raise ValueError(
                f"{tenderer_name} contains more than {maximum_file_count} files."
            )
        if group["total_size"] > maximum_total_size:
            raise ValueError(
                f"{tenderer_name} submissions exceed the 100 MB total limit."
            )

    return [
        {
            "name": group["name"],
            "documents": group["documents"],
        }
        for group in grouped_files.values()
    ]


def _append_tenderer_submission(
    tenderers: list[dict],
    packages: dict,
    submission: dict,
) -> tuple[list[dict], dict]:
    name = submission["name"].strip()
    if not name or any(
        tenderer["Tenderers Name"].casefold() == name.casefold()
        for tenderer in tenderers
    ):
        raise ValueError("Tenderer folder names must be non-empty and unique.")
    serial_number = len(tenderers) + 1
    updated_tenderers = [
        *tenderers,
        {"S/N": serial_number, "Tenderers Name": name},
    ]
    updated_packages = dict(packages)
    updated_packages[serial_number] = {
        "documents": submission["documents"],
    }
    return updated_tenderers, updated_packages


def _bundle_hash(documents: list[dict]) -> str:
    digest = hashlib.sha256()
    for document in sorted(
        documents,
        key=lambda item: (
            item["file_name"].casefold(),
            hashlib.sha256(item["content"]).hexdigest(),
        ),
    ):
        digest.update(document["file_name"].encode("utf-8"))
        digest.update(b"\0")
        digest.update(document["content"])
        digest.update(b"\0")
    return digest.hexdigest()


def _proposal_hash(tenderers: list[dict], packages: dict) -> str:
    digest = hashlib.sha256()
    for tenderer in tenderers:
        serial_number = str(tenderer["S/N"])
        digest.update(serial_number.encode("utf-8"))
        digest.update(b"\0")
        digest.update(tenderer["Tenderers Name"].encode("utf-8"))
        digest.update(b"\0")
        package = packages.get(tenderer["S/N"], {})
        for document in sorted(
            package.get("documents", []),
            key=lambda item: item["file_name"].casefold(),
        ):
            digest.update(document["file_name"].encode("utf-8"))
            digest.update(b"\0")
            digest.update(document["content"])
            digest.update(b"\0")
    return digest.hexdigest()


def _clear_assessments(*, preserve_commercial: bool = False) -> None:
    for key in _ASSESSMENT_KEYS:
        if preserve_commercial and key == "workflow_commercial":
            continue
        st.session_state.pop(key, None)
    for key in (
        "workflow_gate_decisions",
        "workflow_quality_manual_scores",
        "workflow_commercial_manual_values",
        "workflow_combined_scores",
        "workflow_reference_text_cache",
    ):
        st.session_state.pop(key, None)
    for key in list(st.session_state.keys()):
        if key.startswith("workflow_full_compliance_remarks_"):
            st.session_state.pop(key, None)


def _get_reference_texts(
    documents: list[dict],
    reference_hash: str,
    client: OpenAI,
    model: str,
) -> list[tuple[str, str]]:
    cached = st.session_state.get("workflow_reference_text_cache")
    if (
        isinstance(cached, dict)
        and cached.get("source_hash") == reference_hash
        and isinstance(cached.get("documents"), list)
    ):
        return cached["documents"]
    reference_texts = extract_technical_requirement_reference_text(
        documents,
        client,
        model,
    )
    st.session_state["workflow_reference_text_cache"] = {
        "source_hash": reference_hash,
        "documents": reference_texts,
    }
    return reference_texts


def _assessment_is_current(
    key: str,
    reference_hash: str,
    proposal_hash: str,
) -> dict | None:
    assessment = st.session_state.get(key)
    expected_version = _ASSESSMENT_SCHEMA_VERSIONS.get(key)
    if (
        key == "workflow_commercial"
        and expected_version is not None
        and isinstance(assessment, dict)
        and assessment.get("reference_hash") == reference_hash
        and assessment.get("proposal_hash") == proposal_hash
        and (
            assessment.get("schema_version") is None
            or (
                isinstance(assessment.get("schema_version"), int)
                and assessment["schema_version"] < expected_version
            )
        )
        and isinstance(assessment.get("assessments"), dict)
        and isinstance(assessment.get("errors"), dict)
    ):
        migrated_assessments = {}
        for serial_number, previous in assessment["assessments"].items():
            if not isinstance(previous, dict):
                continue
            migrated = dict(previous)
            migrated.update(
                {
                    "sor_amount": None,
                    "sor_evidence_quote": "",
                    "sor_source_document": "",
                    "sor_mobilisation_amount": None,
                    "sor_subscription_amount": None,
                    "sor_demobilisation_amount": None,
                    "sor_components": {},
                }
            )
            previous_issues = previous.get("issues", [])
            migrated["issues"] = (
                list(previous_issues)
                if isinstance(previous_issues, list)
                else []
            ) + [
                "Option Term SOR components must be re-extracted; the prior "
                "total was retained only for reference."
            ]
            migrated_assessments[serial_number] = migrated
        assessment["assessments"] = migrated_assessments
        assessment["schema_version"] = expected_version
        assessment["sor_reextract_required"] = True
        assessment["sor_extraction_complete"] = False
        st.session_state[key] = assessment
        return assessment

    if (
        isinstance(assessment, dict)
        and assessment.get("reference_hash") == reference_hash
        and assessment.get("proposal_hash") == proposal_hash
        and (
            expected_version is None
            or assessment.get("schema_version") == expected_version
        )
        and isinstance(assessment.get("assessments"), dict)
        and isinstance(assessment.get("errors"), dict)
    ):
        return assessment
    st.session_state.pop(key, None)
    return None


def _gate_decisions() -> dict:
    decisions = st.session_state.get("workflow_gate_decisions")
    if not isinstance(decisions, dict):
        decisions = {}
        st.session_state["workflow_gate_decisions"] = decisions
    return decisions


def _review_outcome(stage_key: str, serial_number: str) -> str:
    decision_key = (
        stage_key
        if stage_key.startswith("workflow_")
        else f"workflow_{stage_key}"
    )
    decision = _gate_decisions().get(decision_key, {}).get(serial_number)
    if isinstance(decision, dict) and decision.get("decision") in {"Pass", "Fail"}:
        return decision["decision"]
    return "Pending reviewer decision"


def _sort_tenderers_by_bct_price(
    tenderers: list[dict],
    assessments: dict,
) -> list[dict]:
    priced_tenderers = []
    for tenderer in tenderers:
        serial_number = str(tenderer["S/N"])
        assessment = assessments.get(serial_number)
        amount = assessment.get("tendered_amount") if isinstance(
            assessment, dict
        ) else None
        if not isinstance(amount, Decimal) or not amount.is_finite() or amount < 0:
            raise ValueError(
                f"A verified BCT price is required for "
                f"{tenderer['Tenderers Name']} before proceeding."
            )
        priced_tenderers.append((tenderer, amount))
    priced_tenderers.sort(
        key=lambda item: (-item[1], int(item[0]["S/N"]))
    )
    return [tenderer for tenderer, _amount in priced_tenderers]


def _bct_price_summary_rows(
    tenderers: list[dict],
    commercial_state: dict | None,
) -> list[dict]:
    assessments = (
        commercial_state.get("assessments", {})
        if isinstance(commercial_state, dict)
        else {}
    )

    def amount_for(tenderer: dict) -> Decimal | None:
        assessment = assessments.get(str(tenderer["S/N"]), {})
        amount = (
            assessment.get("tendered_amount")
            if isinstance(assessment, dict)
            else None
        )
        if (
            isinstance(amount, Decimal)
            and amount.is_finite()
            and amount >= 0
        ):
            return amount
        return None

    tendered_amounts = {}
    for tenderer in tenderers:
        tendered_amount = amount_for(tenderer)
        serial_number = int(tenderer["S/N"])
        if tendered_amount is not None:
            tendered_amounts[serial_number] = tendered_amount
    bct_scores = (
        calculate_price_component_scores(
            tendered_amounts,
            TENDERED_PRICE_WEIGHT,
        )
        if len(tendered_amounts) == len(tenderers) and tendered_amounts
        else {}
    )
    ordered_tenderers = sorted(
        tenderers,
        key=lambda tenderer: (
            bct_scores.get(int(tenderer["S/N"])) is None,
            -bct_scores.get(int(tenderer["S/N"]), Decimal("0")),
            int(tenderer["S/N"]),
        ),
    )

    rows = []
    for position, tenderer in enumerate(ordered_tenderers, start=1):
        serial_number_int = int(tenderer["S/N"])
        bct_score = bct_scores.get(serial_number_int)
        tendered_amount = amount_for(tenderer)

        rows.append(
            {
                "BCT Order": (
                    str(position) if bct_score is not None else "Pending"
                ),
                "Tenderer": tenderer["Tenderers Name"],
                "Breakdown Cost Tender (SGD)": (
                    f"{tendered_amount:,.2f}"
                    if tendered_amount is not None
                    else "Pending extraction"
                ),
                "BCT price score (/30)": (
                    f"{bct_score:.2f}"
                    if bct_score is not None
                    else "Pending"
                ),
            }
        )
    return rows


def _verified_option_term_amounts(
    tenderers: list[dict],
    assessments: dict,
) -> dict[int, Decimal]:
    amounts = {}
    for tenderer in tenderers:
        assessment = assessments.get(str(tenderer["S/N"]), {})
        amount = (
            assessment.get("sor_amount")
            if isinstance(assessment, dict)
            else None
        )
        if (
            isinstance(amount, Decimal)
            and amount.is_finite()
            and amount >= 0
        ):
            amounts[int(tenderer["S/N"])] = amount

    return amounts


def _option_term_price_scores(
    tenderers: list[dict],
    assessments: dict,
) -> dict[int, Decimal]:
    amounts = _verified_option_term_amounts(tenderers, assessments)
    if not amounts:
        return {}
    return calculate_price_component_scores(amounts, SOR_PRICE_WEIGHT)


def _option_term_eligible_tenderers(
    tenderers: list[dict],
    assessments: dict,
) -> list[dict]:
    scores = _option_term_price_scores(tenderers, assessments)
    return [
        tenderer
        for tenderer in tenderers
        if int(tenderer["S/N"]) in scores
    ]


def _current_option_term_tenderers(tenderers: list[dict]) -> list[dict]:
    commercial_state = st.session_state.get("workflow_commercial", {})
    assessments = (
        commercial_state.get("assessments", {})
        if isinstance(commercial_state, dict)
        else {}
    )
    return _option_term_eligible_tenderers(tenderers, assessments)


def _option_term_eligibility_summary_rows(
    tenderers: list[dict],
    commercial_state: dict | None,
) -> list[dict]:
    assessments = (
        commercial_state.get("assessments", {})
        if isinstance(commercial_state, dict)
        else {}
    )
    amounts = _verified_option_term_amounts(tenderers, assessments)
    scores = _option_term_price_scores(tenderers, assessments)
    eligible = sorted(
        (
            tenderer
            for tenderer in tenderers
            if int(tenderer["S/N"]) in scores
        ),
        key=lambda tenderer: (
            -scores[int(tenderer["S/N"])],
            int(tenderer["S/N"]),
        ),
    )
    return [
        {
            "Tenderer": tenderer["Tenderers Name"],
            "Option Term total (SGD)": (
                f'{amounts[int(tenderer["S/N"])]:,.2f}'
            ),
            "Option Term price score (/10)": (
                f'{scores[int(tenderer["S/N"])]:.2f}'
            ),
        }
        for tenderer in eligible
    ]


def _sor_price_summary_rows(
    tenderers: list[dict],
    commercial_state: dict | None,
) -> list[dict]:
    assessments = (
        commercial_state.get("assessments", {})
        if isinstance(commercial_state, dict)
        else {}
    )
    amounts = _verified_option_term_amounts(tenderers, assessments)
    scores = _option_term_price_scores(tenderers, assessments)
    ordered_tenderers = sorted(
        tenderers,
        key=lambda tenderer: (
            scores.get(int(tenderer["S/N"])) is None,
            -scores.get(int(tenderer["S/N"]), Decimal("0")),
            int(tenderer["S/N"]),
        ),
    )
    rows = []
    for position, tenderer in enumerate(ordered_tenderers, start=1):
        serial_number = str(tenderer["S/N"])
        assessment = assessments.get(serial_number, {})
        if not isinstance(assessment, dict):
            assessment = {}
        score = scores.get(int(tenderer["S/N"]))
        rows.append(
            {
                "Option Term Order": (
                    str(position) if score is not None else "Not eligible"
                ),
                "Tenderer": tenderer["Tenderers Name"],
                "Mobilisation (SGD)": (
                    f'{assessment["sor_mobilisation_amount"]:,.2f}'
                    if isinstance(
                        assessment.get("sor_mobilisation_amount"),
                        Decimal,
                    )
                    else "Pending extraction"
                ),
                "Subscription of Developed Solution (SGD)": (
                    f'{assessment["sor_subscription_amount"]:,.2f}'
                    if isinstance(
                        assessment.get("sor_subscription_amount"),
                        Decimal,
                    )
                    else "Pending extraction"
                ),
                "Demobilisation (SGD)": (
                    f'{assessment["sor_demobilisation_amount"]:,.2f}'
                    if isinstance(
                        assessment.get("sor_demobilisation_amount"),
                        Decimal,
                    )
                    else "Pending extraction"
                ),
                "Option Term total (SGD)": (
                    f'{amounts[int(tenderer["S/N"])]:,.2f}'
                    if int(tenderer["S/N"]) in amounts
                    else "Pending extraction"
                ),
                "Option Term price score (/10)": (
                    f"{score:.2f}" if score is not None else "Not eligible"
                ),
            }
        )
    return rows


def _combined_price_summary_rows(
    tenderers: list[dict],
    commercial_state: dict | None,
) -> list[dict]:
    if not tenderers:
        return []
    assessments = (
        commercial_state.get("assessments", {})
        if isinstance(commercial_state, dict)
        else {}
    )
    price_inputs: list[TendererPriceInput] = []
    ineligible_tenderers = []
    for tenderer in tenderers:
        serial_number = int(tenderer["S/N"])
        assessment = assessments.get(str(serial_number), {})
        tendered_amount = (
            assessment.get("tendered_amount")
            if isinstance(assessment, dict)
            else None
        )
        sor_amount = (
            assessment.get("sor_amount")
            if isinstance(assessment, dict)
            else None
        )
        if (
            not isinstance(tendered_amount, Decimal)
            or not tendered_amount.is_finite()
            or tendered_amount < 0
            or not isinstance(sor_amount, Decimal)
            or not sor_amount.is_finite()
            or sor_amount < 0
        ):
            ineligible_tenderers.append(tenderer)
            continue
        price_inputs.append(
            {
                "serial_number": serial_number,
                "tenderer_name": tenderer["Tenderers Name"],
                "tendered_amount": tendered_amount,
                "sor_amount": sor_amount,
            }
        )

    scores = calculate_tender_price_scores(price_inputs) if price_inputs else []
    rows = [
        {
            "Combined price order": str(score["rank"]),
            "Tenderer": score["tenderer_name"],
            "BCT price score (/30)": f'{score["tendered_price_score"]:.2f}',
            "Option Term price score (/10)": f'{score["sor_score"]:.2f}',
            "Combined price score (/40)": f'{score["total_score"]:.2f}',
        }
        for score in scores
    ]
    rows.extend(
        {
            "Combined price order": "Not eligible",
            "Tenderer": tenderer["Tenderers Name"],
            "BCT price score (/30)": "Not eligible",
            "Option Term price score (/10)": "Not eligible",
            "Combined price score (/40)": "Not eligible",
        }
        for tenderer in sorted(
            ineligible_tenderers,
            key=lambda row: int(row["S/N"]),
        )
    )
    return rows


def _sor_results_pending(
    tenderers: list[dict],
    assessments: dict,
) -> bool:
    for tenderer in tenderers:
        assessment = assessments.get(str(tenderer["S/N"]), {})
        amount = (
            assessment.get("sor_amount")
            if isinstance(assessment, dict)
            else None
        )
        if (
            not isinstance(amount, Decimal)
            or not amount.is_finite()
            or amount < 0
        ):
            return True
    return False


def _render_gate_review(
    stage_key: str,
    tenderer_name: str,
    serial_number: str,
    ai_status: str,
) -> None:
    decisions = _gate_decisions()
    stage_decisions = decisions.setdefault(stage_key, {})
    saved_decision = stage_decisions.get(serial_number, {})
    if isinstance(saved_decision, dict) and saved_decision.get("decision") in {
        "Pass",
        "Fail",
    }:
        st.info(
            f"Reviewer decision: **{saved_decision['decision']}** — "
            f"{saved_decision['reason']}"
        )
        if st.button(
            "Change reviewer decision",
            key=f"workflow_review_edit_{stage_key}_{serial_number}",
        ):
            stage_decisions.pop(serial_number, None)
            st.rerun()
        return

    st.warning(
        f"{tenderer_name}: AI assessment is {ai_status}. A reviewer must "
        "select Pass or Fail and record a reason before continuing. This "
        "reviewer decision determines the gate outcome."
    )
    reason = st.text_input(
        f"Review reason — {tenderer_name}",
        key=f"workflow_review_reason_{stage_key}_{serial_number}",
    )
    pass_column, fail_column = st.columns(2)
    if pass_column.button(
        "Pass",
        key=f"workflow_review_pass_{stage_key}_{serial_number}",
        disabled=not reason.strip(),
        use_container_width=True,
    ):
        stage_decisions[serial_number] = {
            "decision": "Pass",
            "reason": reason.strip(),
        }
        st.rerun()
    if fail_column.button(
        "Fail",
        key=f"workflow_review_fail_{stage_key}_{serial_number}",
        disabled=not reason.strip(),
        use_container_width=True,
    ):
        stage_decisions[serial_number] = {
            "decision": "Fail",
            "reason": reason.strip(),
        }
        st.rerun()


def _reviewed_quality_total(
    serial_number: str,
    quality_state: dict,
    quality_scores: dict,
) -> float | None:
    if (
        not isinstance(quality_state, dict)
        or quality_state.get("schema_version")
        != _ASSESSMENT_SCHEMA_VERSIONS["workflow_quality"]
        or quality_state.get("matrix_verified") is not True
    ):
        return None
    quality = quality_scores.get(serial_number)
    if (
        not isinstance(quality, dict)
        or quality.get("schema_version")
        != _ASSESSMENT_SCHEMA_VERSIONS["workflow_quality"]
        or quality.get("reference_hash") != quality_state.get("reference_hash")
        or quality.get("proposal_hash") != quality_state.get("proposal_hash")
    ):
        return None
    return quality.get("total_score")


def _tenderers_after_gates(
    tenderers: list[dict],
    through_stage: str,
) -> list[dict]:
    active = []
    option_term_tenderers = _current_option_term_tenderers(tenderers)
    option_term_serial_numbers = {
        int(tenderer["S/N"]) for tenderer in option_term_tenderers
    }
    for tenderer in tenderers:
        serial_number = str(tenderer["S/N"])
        if int(serial_number) not in option_term_serial_numbers:
            continue
        debarment = st.session_state.get("workflow_debarment", {}).get(
            serial_number
        )
        if debarment != "Not Debarred":
            continue
        if through_stage == "debarment":
            active.append(tenderer)
            continue
        prior_gates = ["full_compliance"]
        if through_stage in {"option_term", "innovation", "quality", "commercial"}:
            prior_gates.append("option_term")
        if through_stage in {"innovation", "quality", "commercial"}:
            prior_gates.append("innovation")
        if through_stage in {"quality", "commercial"}:
            quality_scores = st.session_state.get(
                "workflow_quality_manual_scores",
                {},
            )
            quality_state = st.session_state.get("workflow_quality", {})
            quality_total = _reviewed_quality_total(
                serial_number, quality_state, quality_scores
            )
            if quality_total is None or quality_total < QUALITY_SCORE_THRESHOLD:
                continue
        passed = True
        for gate in prior_gates:
            assessment_key = {
                "full_compliance": "workflow_full_compliance",
                "option_term": "workflow_option_term",
                "innovation": "workflow_innovation",
            }[gate]
            state = st.session_state.get(assessment_key)
            if not isinstance(state, dict):
                passed = False
                break
            result = state.get("assessments", {}).get(serial_number)
            if not isinstance(result, dict):
                passed = False
                break
            outcome = (
                result.get("status", "Unable to determine")
                if gate == "option_term"
                else _review_outcome(gate, serial_number)
            )
            if outcome != "Pass":
                passed = False
                break
        if passed:
            active.append(tenderer)
    return active


def _render_assessment(
    stage_number: int,
    stage_key: str,
    title: str,
    run_button: str,
    button_label: str,
    candidates: list[dict],
    packages: dict,
    reference_documents: list[dict],
    reference_hash: str,
    proposal_hash: str,
    display_result,
) -> None:
    st.title(title)
    if st.button(
        "Back",
        key=f"workflow_back_{stage_number}",
    ):
        st.session_state["workflow_stage"] = stage_number - 1
        st.rerun()
    if not candidates:
        st.info("No tenderer passed the previous stage.")
        if st.button(
            "Continue",
            type="primary",
            key=f"workflow_continue_empty_{stage_number}",
        ):
            st.session_state["workflow_stage"] = stage_number + 1
            st.rerun()
        return

    assessment_state = _assessment_is_current(
        stage_key,
        reference_hash,
        proposal_hash,
    )
    if st.button(
        run_button,
        type="primary",
        key=f"workflow_run_{stage_number}_{proposal_hash[:10]}",
    ):
        settings = _secret_section("openai")
        api_key = str(settings.get("api_key", "")).strip()
        model = str(settings.get("model", "gpt-4o-mini")).strip()
        if not api_key:
            st.error("AI assessment is not configured. Add an [openai] API key.")
        else:
            try:
                _gate_decisions().pop(stage_key, None)
                if stage_key == "workflow_full_compliance":
                    for tenderer in candidates:
                        st.session_state.pop(
                            "workflow_full_compliance_remarks_"
                            f'{tenderer["S/N"]}',
                            None,
                        )
                client = OpenAI(api_key=api_key)
                reference_texts = (
                    _get_reference_texts(
                        reference_documents,
                        reference_hash,
                        client,
                        model,
                    )
                    if stage_key in {
                        "workflow_full_compliance",
                        "workflow_innovation",
                    }
                    else []
                )
                assessments = {}
                errors = {}
                with st.spinner(button_label):
                    for tenderer in candidates:
                        serial_number = str(tenderer["S/N"])
                        package = packages[tenderer["S/N"]]
                        try:
                            if stage_key == "workflow_full_compliance":
                                result = assess_full_compliance(
                                    reference_documents,
                                    package["documents"],
                                    client,
                                    model,
                                    reference_texts,
                                )
                            elif stage_key == "workflow_option_term":
                                result = assess_option_term_worksheet(
                                    package["documents"],
                                    client,
                                    model,
                                )
                            else:
                                result = assess_development_and_innovation(
                                    reference_texts,
                                    package["documents"],
                                    client,
                                    model,
                                )
                            assessments[serial_number] = result
                        except (OpenAIError, ValueError) as error:
                            errors[serial_number] = str(error)
                assessment_state = {
                    "reference_hash": reference_hash,
                    "proposal_hash": proposal_hash,
                    "schema_version": _ASSESSMENT_SCHEMA_VERSIONS.get(
                        stage_key,
                        1,
                    ),
                    "assessments": assessments,
                    "errors": errors,
                }
                st.session_state[stage_key] = assessment_state
            except (OpenAIError, ValueError) as error:
                st.error(f"Unable to run this assessment: {error}")

    if not isinstance(assessment_state, dict):
        st.warning("Run this assessment to evaluate tenderers who passed the prior gate.")
        return

    outcomes = []
    for tenderer in candidates:
        serial_number = str(tenderer["S/N"])
        name = tenderer["Tenderers Name"]
        with st.expander(f"{name} — assessment details", expanded=True):
            if serial_number in assessment_state["errors"]:
                st.error(
                    "Unable to assess this proposal: "
                    + assessment_state["errors"][serial_number]
                )
                outcome = (
                    "Unable to determine"
                    if stage_key == "workflow_option_term"
                    else "Assessment error"
                )
                outcomes.append(outcome)
                if stage_key == "workflow_option_term":
                    st.write(f"**Gate outcome:** {outcome}")
                continue
            result = assessment_state["assessments"].get(serial_number)
            if not isinstance(result, dict):
                st.error("No current assessment is available.")
                outcome = (
                    "Unable to determine"
                    if stage_key == "workflow_option_term"
                    else "Assessment missing"
                )
                outcomes.append(outcome)
                if stage_key == "workflow_option_term":
                    st.write(f"**Gate outcome:** {outcome}")
                continue
            if stage_key == "workflow_full_compliance":
                display_result(
                    {
                        **result,
                        "reviewer_remark_widget_key": (
                            "workflow_full_compliance_remarks_"
                            f"{serial_number}"
                        ),
                    }
                )
            else:
                display_result(result)
            if stage_key == "workflow_innovation":
                annex_assessments = result.get("annex_assessments", [])
                ai_status = (
                    annex_assessments[0].get("status")
                    if annex_assessments and isinstance(annex_assessments[0], dict)
                    else "Unable to determine"
                )
            else:
                ai_status = result.get("status", "Unable to determine")
            if stage_key == "workflow_option_term":
                outcome = (
                    ai_status
                    if ai_status in {"Pass", "Fail"}
                    else "Unable to determine"
                )
            else:
                _render_gate_review(stage_key, name, serial_number, ai_status)
                outcome = _review_outcome(stage_key, serial_number)
            outcomes.append(outcome)
            st.write(f"**Gate outcome:** {outcome}")

    terminal_outcomes = {"Pass", "Fail"}
    if stage_key == "workflow_option_term":
        terminal_outcomes.add("Unable to determine")
    complete = len(outcomes) == len(candidates) and all(
        outcome in terminal_outcomes for outcome in outcomes
    )
    if st.button(
        "Continue",
        type="primary",
        disabled=not complete,
        key=f"workflow_continue_{stage_number}_{proposal_hash[:10]}",
    ):
        st.session_state["workflow_stage"] = stage_number + 1
        st.rerun()


def _second_sentence(text: str) -> str:
    sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    return sentences[1] if len(sentences) > 1 else ""


def _substantive_finding_for_display(text: str) -> str:
    warning = "The positive finding lacks verifiable proposal evidence."
    stripped = text.strip()
    if stripped.casefold().startswith(warning.casefold()):
        return stripped[len(warning):].strip()
    return stripped


def _display_full_compliance(result: dict) -> None:
    st.write(result["summary"])
    st.data_editor(
        [
            {
                "Submission": check["submission"],
                "Section": check["section"],
                "Submission Status": {
                    "submitted": "Submitted",
                    "not submitted": "Not Submitted",
                }.get(
                    str(check.get("submission_status", "")).strip().casefold(),
                    "To be Verify",
                ),
                "Substantive findings": _substantive_finding_for_display(
                    check["substantive_finding"]
                ),
                "Reviewer Remark": "",
            }
            for check in result["checks"]
        ],
        disabled=[
            "Submission",
            "Section",
            "Submission Status",
            "Substantive findings",
        ],
        hide_index=True,
        use_container_width=True,
        num_rows="fixed",
        key=result.get(
            "reviewer_remark_widget_key",
            "workflow_full_compliance_remarks",
        ),
    )
    if result["issues"]:
        st.warning("\n".join(result["issues"]))


def _display_option_term(result: dict) -> None:
    st.write(result["finding"])
    if result["evidence_quote"]:
        st.caption(
            f"Evidence: “{result['evidence_quote']}” "
            f"(Source: {result['source_document']})"
        )
    worksheets = result.get("worksheets_found", [])
    if worksheets:
        st.caption("Worksheet tabs found in the submitted spreadsheets")
        st.dataframe(
            worksheets,
            hide_index=True,
            use_container_width=True,
        )
    elif str(result.get("source_document", "")).casefold().endswith(".pdf"):
        st.caption("Option Term evidence verified from the submitted PDF.")
    else:
        st.info("No readable Excel worksheet tabs were found in the submission.")
    if result["issues"]:
        st.warning("\n".join(result["issues"]))


def _display_innovation(result: dict) -> None:
    st.write(result["summary"])
    for annex in result["annex_assessments"]:
        st.markdown(f"**{annex['annex']}: {annex['status']}**")
        st.write(annex["finding"])
        if annex["evidence_quote"]:
            st.caption(
                f"Evidence: “{annex['evidence_quote']}” "
                f"(Source: {annex['source_document']})"
            )
    if result["issues"]:
        st.warning("\n".join(result["issues"]))


def _run_quality_assessment(
    candidates: list[dict],
    packages: dict,
    reference_documents: list[dict],
    reference_hash: str,
    proposal_hash: str,
) -> None:
    settings = _secret_section("openai")
    api_key = str(settings.get("api_key", "")).strip()
    model = str(settings.get("model", "gpt-4o-mini")).strip()
    assessments = {}
    errors = {}
    matrix_verified = False
    try:
        if not api_key:
            raise ValueError(
                "AI assessment is not configured. Add an [openai] API key."
            )
        client = OpenAI(api_key=api_key)
        reference_texts = _get_reference_texts(
            reference_documents,
            reference_hash,
            client,
            model,
        )
        validate_quality_matrix(reference_texts)
        matrix_verified = True
        with st.spinner("Scoring the 15 matrix criteria against Tables 8, 9, and 10..."):
            for tenderer in candidates:
                serial_number = str(tenderer["S/N"])
                try:
                    assessments[serial_number] = assess_tender_quality(
                        reference_texts,
                        packages[tenderer["S/N"]]["documents"],
                        client,
                        model,
                    )
                except (OpenAIError, ValueError) as error:
                    errors[serial_number] = str(error)
    except (OpenAIError, ValueError) as error:
        st.error(f"Unable to run Quality Criteria scoring: {error}")
        errors = {
            str(tenderer["S/N"]): str(error)
            for tenderer in candidates
        }
    st.session_state["workflow_quality"] = {
        "reference_hash": reference_hash,
        "proposal_hash": proposal_hash,
        "schema_version": _ASSESSMENT_SCHEMA_VERSIONS["workflow_quality"],
        "assessments": assessments,
        "errors": errors,
        "matrix_verified": matrix_verified,
    }


def _validate_quality_review(
    rows: list[dict],
    recommendations: dict[str, float | None],
    review_required: set[str] | None = None,
) -> tuple[dict[str, float], dict[str, str]]:
    if len(rows) != len(QUALITY_CRITERIA_RUBRIC):
        raise ValueError("The reviewer score table must contain all 15 criteria.")
    scores = {}
    remarks = {}
    for row, rubric in zip(rows, QUALITY_CRITERIA_RUBRIC):
        criterion = rubric["criterion"]
        if row.get("Criterion") != criterion:
            raise ValueError("The reviewer score table has invalid criteria.")
        selected = row.get("Reviewer score")
        allowed = {f"{score:g}": score for score, _ in rubric["score_bands"]}
        if selected not in allowed:
            raise ValueError(
                f"{criterion}: select a score from its permitted matrix bands."
            )
        score = allowed[selected]
        remark = row.get("Reviewer remark")
        if not isinstance(remark, str):
            raise ValueError(f"{criterion}: the reviewer remark must be text.")
        remark = remark.strip()
        if (
            score != recommendations.get(criterion)
            or criterion in (review_required or set())
        ) and not remark:
            raise ValueError(
                f"{criterion}: provide a remark for a changed, unavailable, "
                "or unverified AI recommendation."
            )
        scores[criterion] = score
        remarks[criterion] = remark
    return scores, remarks


def _render_quality_stage(
    candidates: list[dict],
    packages: dict,
    reference_documents: list[dict],
    reference_hash: str,
    proposal_hash: str,
) -> None:
    st.title("Step 6 - Quality Score")
    st.caption(
        "On entry, AI scores each tenderer who passed the preceding gates using "
        "that tenderer's uploaded submission and the Step 1 evaluation matrix. "
        "Reviewers can adjust scores and add remarks for each criterion."
    )
    if st.button("Back", key="workflow_back_8"):
        st.session_state["workflow_stage"] = 7
        st.rerun()
    if not candidates:
        st.info("No tenderer passed the previous gate.")
        if st.button("Continue", type="primary", key="workflow_continue_empty_8"):
            st.session_state["workflow_stage"] = 9
            st.rerun()
        return

    quality_state = _assessment_is_current(
        "workflow_quality",
        reference_hash,
        proposal_hash,
    )
    rerun_requested = st.button(
        "Re-run AI Quality Scores",
        key=f"workflow_run_quality_{proposal_hash[:10]}",
    )
    if rerun_requested or not isinstance(quality_state, dict):
        _run_quality_assessment(
            candidates,
            packages,
            reference_documents,
            reference_hash,
            proposal_hash,
        )
        quality_state = _assessment_is_current(
            "workflow_quality",
            reference_hash,
            proposal_hash,
        )
    if not isinstance(quality_state, dict):
        st.warning("Quality scoring could not be started for eligible tenderers.")
        return
    if quality_state.get("matrix_verified") is not True:
        for error in dict.fromkeys(quality_state.get("errors", {}).values()):
            st.error(f"Quality scoring cannot proceed: {error}")
        st.warning(
            "The Step 1 evaluation matrix must be readable and verified before "
            "AI or reviewer scores can be used."
        )
        return

    manual_scores = st.session_state.setdefault("workflow_quality_manual_scores", {})
    quality_version = _ASSESSMENT_SCHEMA_VERSIONS["workflow_quality"]
    for serial_number, manual in list(manual_scores.items()):
        if (
            isinstance(manual, dict)
            and manual.get("schema_version") in {1, 2, 3, 4}
            and manual.get("reference_hash") == reference_hash
            and manual.get("proposal_hash") == proposal_hash
        ):
            if manual.get("schema_version") == 1:
                manual["remarks"] = {
                    criterion: manual.get("reason", "")
                    for criterion in manual.get("category_scores", {})
                }
            manual["schema_version"] = quality_version
        if (
            not isinstance(manual, dict)
            or manual.get("schema_version") != quality_version
            or manual.get("reference_hash") != reference_hash
            or manual.get("proposal_hash") != proposal_hash
        ):
            manual_scores.pop(serial_number, None)
    outcomes = []
    comparison_rows = []
    for tenderer in candidates:
        serial_number = str(tenderer["S/N"])
        name = tenderer["Tenderers Name"]
        manual = manual_scores.get(serial_number)
        reviewed_total = (
            manual.get("total_score") if isinstance(manual, dict) else None
        )
        comparison_rows.append({
            "Tenderer": name,
            "Reviewer quality score (/60)": reviewed_total,
            "Quality outcome": (
                "Pending reviewer scores" if reviewed_total is None
                else "Pass" if reviewed_total >= QUALITY_SCORE_THRESHOLD
                else "Fail"
            ),
        })
        assessment = quality_state["assessments"].get(serial_number)
        if not isinstance(assessment, dict):
            assessment_error = quality_state["errors"].get(serial_number)
            if not assessment_error:
                st.error(f"{name}: No current quality assessment is available.")
                outcomes.append("Assessment missing")
                continue
            st.error(
                f"{name}: Unable to score automatically: {assessment_error}"
            )
            assessment = {
                "summary": (
                    "The automatic quality assessment failed. Enter reviewed "
                    "matrix criterion scores to continue."
                ),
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
        with st.expander(f"{name} — AI quality assessment", expanded=True):
            st.write(assessment["summary"])
            if assessment.get("requires_review"):
                st.warning(
                    "Some recommendations are provisional because proposal "
                    "material or supporting evidence could not be verified. "
                    "Review the issues and save reviewer scores before continuing."
                )
            manual = manual_scores.get(serial_number)
            if isinstance(manual, dict) and st.button(
                "Clear saved reviewer scores",
                key=f"workflow_clear_quality_review_{serial_number}",
            ):
                manual_scores.pop(serial_number, None)
                st.session_state.pop("workflow_combined_scores", None)
                st.session_state.pop(
                    f"workflow_quality_review_{serial_number}", None
                )
                st.rerun()
            reviewed_scores = (
                manual.get("category_scores", {})
                if isinstance(manual, dict)
                else {}
            )
            remarks = manual.get("remarks", {}) if isinstance(manual, dict) else {}
            recommendations = {
                item["criterion"]: item["score"]
                for item in assessment["category_scores"]
            }
            review_required = {
                item["criterion"]
                for item in assessment["category_scores"]
                if item.get("status") == "Review required"
            }
            bands_by_criterion = {
                item["criterion"]: item["score_bands"]
                for item in QUALITY_CRITERIA_RUBRIC
            }
            rows = []
            for item in assessment["category_scores"]:
                criterion = item["criterion"]
                recommended = item["score"]
                reviewed = reviewed_scores.get(criterion, recommended)
                rows.append({
                    "Group": item["group"],
                    "Criterion": criterion,
                    "AI recommended score": (
                        f"{recommended:g} / {item['maximum_score']:g}"
                        + (" (verify)" if criterion in review_required else "")
                        if recommended is not None
                        else f"Unable to determine / {item['maximum_score']:g}"
                    ),
                    "Permitted scores": ", ".join(
                        f"{score:g}" for score, _ in bands_by_criterion[criterion]
                    ),
                    "Reviewer score": (
                        f"{reviewed:g}" if reviewed is not None else "Select score"
                    ),
                    "Reviewer remark": remarks.get(criterion, ""),
                    "AI finding": item["finding"],
                    "Evidence": item["evidence_quote"],
                    "Source": item["source_document"],
                })
            score_options = ["Select score"] + [
                f"{score:g}"
                for score in sorted({
                    score
                    for item in QUALITY_CRITERIA_RUBRIC
                    for score, _ in item["score_bands"]
                })
            ]
            st.caption(
                "The reviewer score column is prefilled from available AI "
                "recommendations. Save to apply reviewer scores; a remark is "
                "required for changed, unavailable, or unverified recommendations."
            )
            save_key = f"workflow_quality_save_{serial_number}"
            if reviewed_total is not None and reviewed_total < QUALITY_SCORE_THRESHOLD:
                st.html(
                    f"<style>.st-key-{save_key} button {{"
                    "background-color: #b91c1c; color: white; "
                    "border-color: #b91c1c;}</style>"
                )
            with st.form(f"workflow_manual_quality_{serial_number}"):
                edited_rows = st.data_editor(
                    rows,
                    column_config={
                        "Reviewer score": st.column_config.SelectboxColumn(
                            "Reviewer score",
                            options=score_options,
                            required=True,
                        ),
                        "Reviewer remark": st.column_config.TextColumn(
                            "Reviewer remark"
                        ),
                    },
                    disabled=[
                        "Group", "Criterion", "AI recommended score", "Permitted scores",
                        "AI finding", "Evidence", "Source",
                    ],
                    hide_index=True,
                    use_container_width=True,
                    num_rows="fixed",
                    key=f"workflow_quality_review_{serial_number}",
                )
                submitted = st.form_submit_button(
                    "Save reviewer quality scores", key=save_key
                )
            if submitted:
                try:
                    entered_scores, entered_remarks = _validate_quality_review(
                        edited_rows, recommendations, review_required
                    )
                except ValueError as error:
                    st.error(str(error))
                else:
                    manual_scores[serial_number] = {
                        "category_scores": entered_scores,
                        "remarks": entered_remarks,
                        "total_score": round(sum(entered_scores.values()), 2),
                        "reference_hash": reference_hash,
                        "proposal_hash": proposal_hash,
                        "schema_version": quality_version,
                    }
                    st.session_state.pop("workflow_combined_scores", None)
                    st.rerun()
            group_scores = {}
            for item in assessment["category_scores"]:
                group = item["group"]
                group_result = group_scores.setdefault(
                    group,
                    {"score": 0.0, "maximum": 0.0, "complete": True},
                )
                group_result["maximum"] += item["maximum_score"]
                if item["score"] is None or item.get("status") == "Review required":
                    group_result["complete"] = False
                else:
                    group_result["score"] += item["score"]
            st.caption(
                "AI recommended group subtotals: "
                + " · ".join(
                    (
                        f"{group}: {result['score']:g} / {result['maximum']:g}"
                        if result["complete"]
                        else f"{group}: incomplete / {result['maximum']:g}"
                    )
                    for group, result in group_scores.items()
                )
            )
            if isinstance(manual, dict):
                st.caption(
                    "Reviewer group subtotals: "
                    + " · ".join(
                        f"{group}: "
                        f"{sum(reviewed_scores[item['criterion']] for item in QUALITY_CRITERIA_RUBRIC if item['group'] == group):g}"
                        f" / {result['maximum']:g}"
                        for group, result in group_scores.items()
                    )
                )
            if assessment["issues"]:
                st.warning("\n".join(assessment["issues"]))
            total_score = reviewed_total
            if total_score is None:
                st.warning(
                    "Select reviewer scores for all criteria and save them to "
                    "finalize the quality score."
                )
                outcomes.append("Pending quality score")
                continue
            gate_outcome = (
                "Pass"
                if total_score >= QUALITY_SCORE_THRESHOLD
                else "Fail"
            )
            if gate_outcome == "Fail":
                st.error(
                    f"Saved reviewer quality score: {total_score:.2f} / 60 — "
                    "Fail (below 30/60)."
                )
            else:
                st.success(
                    f"Saved reviewer quality score: {total_score:.2f} / 60 — "
                    "Pass."
                )
            st.caption("The saved reviewer scores determine this quality total.")
            outcomes.append(gate_outcome)

    st.subheader("Consolidated reviewer quality scores")
    st.caption(
        "Tenderers meeting the 30/60 quality threshold are highlighted. "
        "Save reviewer scores for every tenderer before continuing."
    )
    comparison = pd.DataFrame(comparison_rows)
    styled_comparison = comparison.style.apply(
        lambda row: [
            "background-color: #d7f0dc; color: #163d20"
            if row["Quality outcome"] == "Pass" else ""
        ] * len(row),
        axis=1,
    ).format({"Reviewer quality score (/60)": "{:.2f}"}, na_rep="Pending")
    st.dataframe(styled_comparison, hide_index=True, use_container_width=True)
    complete = len(outcomes) == len(candidates) and all(
        outcome in {"Pass", "Fail"} for outcome in outcomes
    )
    if st.button(
        "Continue to total price + quality score",
        type="primary",
        disabled=not complete,
        key=f"workflow_continue_quality_{proposal_hash[:10]}",
    ):
        st.session_state["workflow_stage"] = 9
        st.rerun()


def _parse_manual_amount(value: str, label: str, tenderer_name: str) -> Decimal:
    amount_text = re.sub(r"(?i)\bSGD\b|S\$|\$", "", value).strip()
    if not re.fullmatch(
        r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{1,2})?",
        amount_text,
    ):
        raise ValueError(
            f"{tenderer_name}: enter a valid {label} amount with up to two decimals."
        )
    amount_text = amount_text.replace(",", "")
    try:
        amount = Decimal(amount_text)
    except InvalidOperation as error:
        raise ValueError(f"{tenderer_name}: enter a valid {label} amount.") from error
    if not amount.is_finite() or amount < 0:
        raise ValueError(f"{tenderer_name}: {label} must be non-negative.")
    return amount


def _render_price_and_results(
    tenderers: list[dict],
    packages: dict,
    reference_hash: str,
    proposal_hash: str,
) -> None:
    st.title("Price scoring and final results")
    if st.button("Back", key="workflow_back_9"):
        st.session_state["workflow_stage"] = 8
        st.rerun()

    eligible = _tenderers_after_gates(tenderers, "commercial")
    debarment = st.session_state.get("workflow_debarment", {})
    full_state = st.session_state.get("workflow_full_compliance", {})
    option_state = st.session_state.get("workflow_option_term", {})
    innovation_state = st.session_state.get("workflow_innovation", {})
    quality_state = st.session_state.get("workflow_quality", {})
    quality_manual = st.session_state.get("workflow_quality_manual_scores", {})
    outcome_rows = []
    for tenderer in tenderers:
        serial_number = str(tenderer["S/N"])

        def display_gate(state, gate):
            if gate == "debarment":
                return debarment.get(serial_number, "Not assessed")
            if not isinstance(state, dict):
                return "Not assessed"
            result = state.get("assessments", {}).get(serial_number)
            if not isinstance(result, dict):
                return "Not assessed"
            if gate == "option_term":
                return result.get("status", "Unable to determine")
            return _review_outcome(gate, serial_number)

        quality_total = _reviewed_quality_total(
            serial_number, quality_state, quality_manual
        )
        outcome_rows.append(
            {
                "Tenderer": tenderer["Tenderers Name"],
                "Debarment": display_gate({}, "debarment"),
                "Full Compliance": display_gate(full_state, "full_compliance"),
                "Option Term check": display_gate(option_state, "option_term"),
                "Annex C2": display_gate(innovation_state, "innovation"),
                "Quality /60": (
                    f"{quality_total:.2f}"
                    if quality_total is not None
                    else "Not scored"
                ),
                "Final eligibility": (
                    "Eligible" if tenderer in eligible else "Stopped at a gate"
                ),
                "Full Compliance reviewer reason": (
                    _gate_decisions()
                    .get("full_compliance", {})
                    .get(serial_number, {})
                    .get("reason", "")
                ),
                "Annex C2 reviewer reason": (
                    _gate_decisions()
                    .get("innovation", {})
                    .get(serial_number, {})
                    .get("reason", "")
                ),
            }
        )
    st.subheader("Tenderer gate outcomes")
    st.dataframe(outcome_rows, hide_index=True, use_container_width=True)
    if not eligible:
        st.warning("No tenderer passed all gates; no price scores can be calculated.")
        return

    commercial_state = _assessment_is_current(
        "workflow_commercial",
        reference_hash,
        proposal_hash,
    )
    if not isinstance(commercial_state, dict):
        st.warning(
            "Complete Step 1 BCT scoring and Step 2 Option Term SOR scoring "
            "before final ranking."
        )
        return

    manual_values = st.session_state.setdefault(
        "workflow_commercial_manual_values",
        {},
    )
    price_inputs: list[TendererPriceInput] = []
    missing_amounts = False
    for tenderer in eligible:
        serial_number = str(tenderer["S/N"])
        name = tenderer["Tenderers Name"]
        with st.container(border=True):
            st.markdown(f"**{name}**")
            if serial_number in commercial_state["errors"]:
                st.error(
                    "Automatic extraction failed: "
                    + commercial_state["errors"][serial_number]
                )
            extracted = commercial_state["assessments"].get(
                serial_number,
                {},
            )
            if extracted:
                for label, prefix in (
                    ("BCT tendered amount", "tendered"),
                    ("Option Term SOR total", "sor"),
                ):
                    amount = extracted.get(f"{prefix}_amount")
                    quote = extracted.get(f"{prefix}_evidence_quote", "")
                    source = extracted.get(f"{prefix}_source_document", "")
                    st.write(
                        f"**{label}:** "
                        f"{amount:,.2f}" if amount is not None else
                        f"**{label}:** Needs manual entry"
                    )
                    if quote:
                        st.caption(f"“{quote}” — {source}")
                if extracted.get("issues"):
                    st.warning("\n".join(extracted["issues"]))

            manual = manual_values.get(serial_number, {})
            if isinstance(manual, dict) and manual.get("reason"):
                st.caption(f"Manual amount reason: {manual['reason']}")
                if st.button(
                    "Edit manual amount(s)",
                    key=f"workflow_price_edit_{serial_number}",
                ):
                    manual_values.pop(serial_number, None)
                    st.rerun()
            tendered_amount = extracted.get("tendered_amount")
            sor_amount = extracted.get("sor_amount")
            if isinstance(manual, dict):
                if tendered_amount is None:
                    tendered_amount = manual.get("tendered_amount")
                if sor_amount is None:
                    sor_amount = manual.get("sor_amount")

            if tendered_amount is None or sor_amount is None:
                missing_amounts = True
                st.warning(
                    "Enter only the amount(s) the AI could not verify. A reason "
                    "is required for manual price data."
                )
                with st.form(f"workflow_manual_price_{serial_number}"):
                    tendered_text = (
                        st.text_input("BCT tendered amount")
                        if tendered_amount is None
                        else ""
                    )
                    sor_text = (
                        st.text_input("Option Term SOR total")
                        if sor_amount is None
                        else ""
                    )
                    reason = st.text_input("Manual amount reason")
                    submitted = st.form_submit_button(
                        "Save manual amount(s)",
                        disabled=not reason.strip(),
                    )
                if submitted:
                    try:
                        manual_entry = dict(manual) if isinstance(manual, dict) else {}
                        if tendered_amount is None:
                            manual_entry["tendered_amount"] = _parse_manual_amount(
                                tendered_text,
                                "BCT tendered",
                                name,
                            )
                        if sor_amount is None:
                            manual_entry["sor_amount"] = _parse_manual_amount(
                                sor_text,
                                "SOR",
                                name,
                            )
                        manual_entry["reason"] = reason.strip()
                        manual_values[serial_number] = manual_entry
                        st.rerun()
                    except ValueError as error:
                        st.error(str(error))
                if tendered_amount is None or sor_amount is None:
                    continue

            quality_total = _reviewed_quality_total(
                serial_number, quality_state, quality_manual
            )
            if quality_total is None:
                st.error("No final quality score is available for this tenderer.")
                continue
            price_inputs.append(
                {
                    "serial_number": int(serial_number),
                    "tenderer_name": name,
                    "tendered_amount": Decimal(tendered_amount),
                    "sor_amount": Decimal(sor_amount),
                }
            )

    if missing_amounts or len(price_inputs) != len(eligible):
        st.info("Resolve all missing price or quality values before final ranking.")
        return
    quality_scores = {}
    for tenderer in eligible:
        serial_number = str(tenderer["S/N"])
        quality_scores[int(serial_number)] = Decimal(
            str(_reviewed_quality_total(serial_number, quality_state, quality_manual))
        )
    try:
        scores = calculate_combined_tender_scores(price_inputs, quality_scores)
    except ValueError as error:
        st.error(f"Unable to calculate final scores: {error}")
        return

    st.session_state["workflow_combined_scores"] = {
        "reference_hash": reference_hash,
        "proposal_hash": proposal_hash,
        "scores": scores,
    }
    st.subheader("Final combined ranking")
    bct_ranked = sorted(
        scores,
        key=lambda score: (
            score["tendered_amount"],
            score["serial_number"],
        ),
    )
    bct_ranks = {}
    previous_amount = None
    current_rank = 0
    for position, score in enumerate(bct_ranked, start=1):
        if score["tendered_amount"] != previous_amount:
            current_rank = position
            previous_amount = score["tendered_amount"]
        bct_ranks[score["serial_number"]] = current_rank
    st.dataframe(
        [
            {
                "Combined Rank": score["rank"],
                "BCT Rank": bct_ranks[score["serial_number"]],
                "Tenderer": score["tenderer_name"],
                "Quality (/60)": f'{score["quality_score"]:.2f}',
                "BCT tendered amount (SGD)": f'{score["tendered_amount"]:,.2f}',
                "Tendered price score (/30)": (
                    f'{score["tendered_price_score"]:.2f}'
                ),
                "SOR total — 4.SOR-Option Term (SGD)": (
                    f'{score["sor_amount"]:,.2f}'
                ),
                "SOR score (/10)": f'{score["sor_score"]:.2f}',
                "Price subtotal (/40)": f'{score["total_score"]:.2f}',
                "Combined score (/100)": f'{score["final_score"]:.2f}',
            }
            for score in sorted(
                scores,
                key=lambda item: (
                    -item["final_score"],
                    item["serial_number"],
                ),
            )
        ],
        hide_index=True,
        use_container_width=True,
    )
    st.caption(
        "Price score is calculated from eligible tenderers only. Combined score "
        "is Quality /60 plus Price /40, ordered from highest to lowest. "
        "Equal combined scores share a competition rank."
    )


def render_tender_workflow() -> None:
    stage = int(st.session_state.setdefault("workflow_stage", 1))
    st.progress((stage - 1) / 8)
    st.caption(f"Stage {stage} of 9")

    if stage == 1:
        st.header("Step 1 — Upload published GeBIZ tender documents")
        if st.button(
            "Start a new tender evaluation",
            key="workflow_restart",
        ):
            clear_tender_workflow_state()
            st.rerun()
        st.write(
            "Upload the Invitation to Tender, GeBIZ templates, Technical "
            "Requirements, and evaluation matrix. The AI uses these references "
            "for completeness, format, substantive compliance, Annex C2, and "
            "quality checks."
        )
        uploaded = st.file_uploader(
            "Published tender documents",
            type=_REFERENCE_FILE_TYPES,
            accept_multiple_files=True,
            key="workflow_published_tender_upload",
        )
        documents = _uploaded_documents(uploaded)
        if not documents:
            documents = st.session_state.get("workflow_reference_documents", [])
        if documents:
            st.caption(
                f"{len(documents)} document(s): "
                + ", ".join(item["file_name"] for item in documents)
            )
        if st.button(
            "Continue to tenderer submissions",
            type="primary",
            disabled=not documents,
        ):
            old_hash = st.session_state.get("workflow_reference_hash")
            reference_hash = _bundle_hash(documents)
            if old_hash != reference_hash:
                _clear_assessments()
                st.session_state.pop("workflow_debarment", None)
                st.session_state.pop("workflow_proposal_files", None)
                st.session_state.pop("workflow_proposal_files_layout", None)
                st.session_state.pop("workflow_proposal_batch_number", None)
                st.session_state.pop("workflow_proposal_packages", None)
                st.session_state.pop("workflow_confirmed_tenderers", None)
                st.session_state.pop("workflow_proposal_hash", None)
            st.session_state["workflow_reference_documents"] = documents
            st.session_state["workflow_reference_hash"] = reference_hash
            st.session_state["workflow_stage"] = 2
            st.rerun()
        return

    reference_documents = st.session_state.get(
        "workflow_reference_documents",
        [],
    )
    if not reference_documents:
        st.error("Upload the published GeBIZ tender documents first.")
        st.session_state["workflow_stage"] = 1
        st.rerun()
        return
    reference_hash = _bundle_hash(reference_documents)
    if st.session_state.get("workflow_reference_hash") != reference_hash:
        _clear_assessments()
        st.session_state["workflow_reference_hash"] = reference_hash

    if stage == 2:
        st.header("Step 2 — Upload tenderer submissions")
        st.write(
            "Upload one tenderer's proposal at a time. Review the files in the "
            "tenderer folder, confirm that the submission is complete, then add "
            "the next tenderer or complete all uploads."
        )
        tenderers = st.session_state.setdefault(
            "workflow_confirmed_tenderers",
            [],
        )
        packages = st.session_state.setdefault("workflow_proposal_packages", {})
        batch_number = int(
            st.session_state.get("workflow_proposal_batch_number", len(tenderers))
        )
        overall_summary_rows = [
            {
                "Tenderer": tenderer["Tenderers Name"],
                "Submission files": ", ".join(
                    document["file_name"]
                    for document in packages.get(
                        tenderer["S/N"],
                        {},
                    ).get("documents", [])
                ),
                "Status": "Confirmed complete",
            }
            for tenderer in tenderers
        ]
        if tenderers:
            st.caption(
                f"{len(tenderers)} tenderer(s) already added. The summary below "
                "includes prior submissions and the current batch."
            )
        upload_layout = st.radio(
            "How are submissions being uploaded?",
            (
                "Files named by tenderer",
                "One folder per tenderer",
                "Parent folder containing tenderer folders",
            ),
            help=(
                "Loose files are grouped automatically using a tenderer name "
                "read locally from text in a Form of Tender PDF, a filename "
                "prefix, or a shared distinctive filename prefix. Folder "
                "uploads use their folder names."
            ),
            key="workflow_proposal_upload_layout",
        )
        uploaded_files = st.file_uploader(
            (
                "Tenderer submission files"
                if upload_layout == "Files named by tenderer"
                else "Tenderer submission folders"
            ),
            type=_REFERENCE_FILE_TYPES,
            accept_multiple_files=(
                True
                if upload_layout == "Files named by tenderer"
                else "directory"
            ),
            key=f"workflow_proposal_upload_{upload_layout}_{batch_number}",
        )
        file_rows = _uploaded_documents(uploaded_files) if uploaded_files else []
        tenderer_folders = []
        if file_rows:
            st.caption(
                f"{len(file_rows)} file(s) selected: "
                + ", ".join(item["file_name"] for item in file_rows[:8])
                + (" …" if len(file_rows) > 8 else "")
            )
            try:
                tenderer_folders = _group_proposal_files(
                    file_rows,
                    upload_layout,
                )
                for folder in tenderer_folders:
                    overall_summary_rows.append(
                        {
                            "Tenderer": folder["name"],
                            "Submission files": ", ".join(
                                document["file_name"]
                                for document in folder["documents"]
                            ),
                            "Status": (
                                "Current batch — verify completeness"
                            ),
                        }
                    )
                if len(tenderer_folders) > 1:
                    st.error(
                        "Upload one tenderer per batch. This batch contains "
                        f"{len(tenderer_folders)} tenderers."
                    )
                    tenderer_folders = []
            except ValueError as error:
                st.error(str(error))
        st.subheader("Overall tenderer submission summary")
        if overall_summary_rows:
            st.dataframe(
                overall_summary_rows,
                hide_index=True,
                use_container_width=True,
            )
        else:
            st.info("Upload a tenderer's files to begin the submission summary.")
        if st.button("Back", key="workflow_back_2"):
            st.session_state["workflow_stage"] = 1
            st.rerun()
        batch_complete = False
        if tenderer_folders:
            batch_complete = st.checkbox(
                f"I verified the {tenderer_folders[0]['name']} folder is complete.",
                key=f"workflow_batch_complete_{batch_number}",
            )
        can_confirm_batch = (
            len(tenderer_folders) == 1 and batch_complete
        )
        can_finish_without_batch = bool(tenderers) and not file_rows
        add_column, finish_column = st.columns(2)
        with add_column:
            add_another = st.button(
                "Confirm this tenderer and upload next",
                disabled=not can_confirm_batch,
                key=f"workflow_add_tenderer_{batch_number}",
            )
        with finish_column:
            complete_uploads = st.button(
                "Complete upload all proposals",
                type="primary",
                disabled=not (can_confirm_batch or can_finish_without_batch),
                key=f"workflow_complete_uploads_{batch_number}",
            )
        if add_another or complete_uploads:
            if can_confirm_batch:
                try:
                    tenderers, packages = _append_tenderer_submission(
                        tenderers,
                        packages,
                        tenderer_folders[0],
                    )
                except ValueError as error:
                    st.error(str(error))
                    return
                st.session_state["workflow_confirmed_tenderers"] = tenderers
                st.session_state["workflow_proposal_packages"] = packages
                st.session_state["workflow_proposal_batch_number"] = (
                    batch_number + 1
                )
            elif not can_finish_without_batch:
                st.error(
                    "Verify the current tenderer folder before proceeding."
                )
                return

            if complete_uploads:
                if not packages:
                    st.error("Upload at least one tenderer proposal.")
                    return
                proposal_hash = _proposal_hash(tenderers, packages)
                st.session_state["workflow_proposal_hash"] = proposal_hash
                st.session_state["workflow_stage"] = 3
            st.rerun()
        return

    tenderers = st.session_state.get("workflow_confirmed_tenderers", [])
    packages = st.session_state.get("workflow_proposal_packages", {})
    if not tenderers or not packages:
        st.error("Upload tenderer submissions before continuing.")
        st.session_state["workflow_stage"] = 2
        st.rerun()
        return
    proposal_hash = _proposal_hash(tenderers, packages)
    if st.session_state.get("workflow_proposal_hash") != proposal_hash:
        _clear_assessments()
        st.session_state["workflow_proposal_hash"] = proposal_hash

    if stage == 3:
        st.header("Step 3 - Price Scoring of Confirmed Tenderers")
        st.write(
            "Review the tenderer labels derived from folder names or filename "
            "prefixes. Complete commercial evaluation in two steps: score BCT "
            "first, then extract and score Option Term SOR."
        )
        if st.button("Back", key="workflow_back_3"):
            st.session_state["workflow_stage"] = 2
            st.rerun()
        commercial_state = _assessment_is_current(
            "workflow_commercial",
            reference_hash,
            proposal_hash,
        )
        price_order = None
        if isinstance(commercial_state, dict):
            try:
                price_order = _sort_tenderers_by_bct_price(
                    tenderers,
                    commercial_state["assessments"],
                )
            except ValueError:
                price_order = None
        st.subheader("Price Score (BCT only)")
        st.caption(
            "Step 1 scores BCT using lowest BCT price ÷ tenderer's BCT price × "
            f"{TENDERED_PRICE_WEIGHT} "
            "(e.g. H3: 250,000 ÷ 250,000 × 30 = 30; VEBITS: 250,000 ÷ "
            "300,000 × 30 = 25). Step 2 extracts Mobilisation, Subscription of "
            "Developed Solution, and Demobilisation from the "
            f"`{SOR_OPTION_TERM_WORKSHEET_NAME}` worksheet, sums them, and scores "
            "the total using lowest verified SOR total ÷ tenderer's SOR total × "
            f"{SOR_PRICE_WEIGHT}. Scores are provisional until evaluation gates "
            "are complete."
        )
        st.dataframe(
            _bct_price_summary_rows(tenderers, commercial_state),
            hide_index=True,
            use_container_width=True,
        )
        if (
            isinstance(commercial_state, dict)
            and commercial_state.get("sor_reextract_required")
        ):
            st.warning(
                "Existing BCT extraction and scoring have been preserved. "
                "Complete Step 2 to re-extract Option Term components and the "
                "SOR score."
            )
        if isinstance(commercial_state, dict) and price_order is None:
            for item in tenderers:
                serial_number = str(item["S/N"])
                if serial_number in commercial_state["errors"]:
                    st.error(
                        f'{item["Tenderers Name"]}: '
                        f'{commercial_state["errors"][serial_number]}'
                    )
                else:
                    assessment = commercial_state["assessments"].get(
                        serial_number,
                        {},
                    )
                    if not isinstance(assessment, dict) or assessment.get(
                        "tendered_amount"
                    ) is None:
                        issue_text = (
                            "\n".join(assessment.get("issues", []))
                            if isinstance(assessment, dict)
                            else ""
                        )
                        st.error(
                            f'{item["Tenderers Name"]}: BCT price could not '
                            "be verified. "
                            + issue_text
                        )

        def confirmed_names() -> list[dict] | None:
            names = [
                item.get("Tenderers Name", "").strip()
                if isinstance(item.get("Tenderers Name"), str)
                else ""
                for item in tenderers
            ]
            if (
                len(names) != len(tenderers)
                or any(not name for name in names)
                or len({name.casefold() for name in names}) != len(names)
            ):
                st.error("Tenderer names must be non-empty and unique.")
                return None
            return [
                {
                    "S/N": item["S/N"],
                    "Tenderers Name": item["Tenderers Name"].strip(),
                }
                for item in tenderers
            ]

        sor_extraction_complete = (
            isinstance(commercial_state, dict)
            and commercial_state.get("sor_extraction_complete") is True
        )
        if not sor_extraction_complete and isinstance(commercial_state, dict):
            sor_extraction_complete = all(
                isinstance(
                    commercial_state.get("assessments", {}).get(
                        str(item["S/N"]),
                        {},
                    ),
                    dict,
                )
                and commercial_state["assessments"]
                .get(str(item["S/N"]), {})
                .get("sor_extraction_attempted")
                is True
                for item in tenderers
            )
        sor_assessments = (
            commercial_state.get("assessments", {})
            if isinstance(commercial_state, dict)
            else {}
        )
        if not isinstance(sor_assessments, dict):
            sor_assessments = {}
        sor_results_pending = _sor_results_pending(tenderers, sor_assessments)
        sor_extraction_needed = (
            not sor_extraction_complete or sor_results_pending
        )
        option_term_tenderers = _option_term_eligible_tenderers(
            tenderers,
            sor_assessments,
        )
        ineligible_option_term_tenderers = [
            item
            for item in tenderers
            if item not in option_term_tenderers
        ]
        if sor_extraction_complete:
            st.subheader("Price Score (Option Term)")
            st.dataframe(
                _sor_price_summary_rows(tenderers, commercial_state),
                hide_index=True,
                use_container_width=True,
            )
            st.caption(
                "Only tenderers with a verified Option Term total and a "
                "calculated /10 price score can proceed to Critical Criteria "
                "Assessment."
            )
            if ineligible_option_term_tenderers:
                st.warning(
                    "Tenderers without a valid Option Term price score will "
                    "not proceed: "
                    + ", ".join(
                        item["Tenderers Name"]
                        for item in ineligible_option_term_tenderers
                    )
                )
            st.subheader("Combined Price Score (BCT + Option Term)")
            st.caption(
                "Combined price score is BCT score (/30) plus Option Term "
                "score (/10), out of 40. Tenderers are ranked by combined "
                "score from highest to lowest."
            )
            st.dataframe(
                _combined_price_summary_rows(tenderers, commercial_state),
                hide_index=True,
                use_container_width=True,
            )
            for item in tenderers:
                assessment = commercial_state.get("assessments", {}).get(
                    str(item["S/N"]),
                    {},
                )
                if not isinstance(assessment, dict):
                    continue
                assessment_issues = assessment.get("issues", [])
                if not isinstance(assessment_issues, list):
                    continue
                sor_issues = [
                    issue
                    for issue in assessment_issues
                    if isinstance(issue, str) and "Option Term SOR" in issue
                ]
                if sor_issues:
                    st.warning(
                        f'{item["Tenderers Name"]}: '
                        + " ".join(sor_issues)
                    )
        if isinstance(commercial_state, dict):
            for serial_number, error in commercial_state.get(
                "sor_errors",
                {},
            ).items():
                tenderer = next(
                    (
                        item
                        for item in tenderers
                        if str(item["S/N"]) == serial_number
                    ),
                    None,
                )
                if tenderer is not None:
                    st.error(
                        f'{tenderer["Tenderers Name"]}: SOR extraction failed: '
                        f"{error}"
                    )

        if price_order is None:
            st.subheader("Step 1 — Breakdown Cost of Tender scoring")
            if st.button(
                "Extract BCT prices and calculate /30 scores",
                type="primary",
                key=f"workflow_extract_bct_{proposal_hash[:10]}",
            ):
                confirmed = confirmed_names()
                if confirmed is None:
                    return
                new_hash = _proposal_hash(confirmed, packages)
                existing_state = _assessment_is_current(
                    "workflow_commercial",
                    reference_hash,
                    new_hash,
                )
                if new_hash != proposal_hash:
                    _clear_assessments()
                    st.session_state.pop("workflow_debarment", None)
                    existing_state = None
                st.session_state["workflow_confirmed_tenderers"] = confirmed
                st.session_state["workflow_proposal_hash"] = new_hash
                settings = _secret_section("openai")
                api_key = str(settings.get("api_key", "")).strip()
                model = str(settings.get("model", "gpt-4o-mini")).strip()
                if not api_key:
                    st.error(
                        "AI extraction is not configured. Add an [openai] API key."
                    )
                    return

                existing_assessments = (
                    existing_state.get("assessments", {})
                    if isinstance(existing_state, dict)
                    else {}
                )
                assessments = {}
                errors = {}
                with st.spinner("Extracting BCT prices and calculating scores..."):
                    client = OpenAI(api_key=api_key)
                    for tenderer in confirmed:
                        serial_number = str(tenderer["S/N"])
                        prior = existing_assessments.get(serial_number, {})
                        try:
                            bct_result = extract_bct_submission_values(
                                packages[tenderer["S/N"]]["documents"],
                                client,
                                model,
                            )
                            assessment = (
                                dict(prior) if isinstance(prior, dict) else {}
                            )
                            for field in (
                                "tendered_amount",
                                "tendered_evidence_quote",
                                "tendered_source_document",
                                "bct_extraction_attempted",
                            ):
                                assessment[field] = bct_result[field]
                            assessment["issues"] = bct_result["issues"]
                            assessment.update(
                                {
                                    "sor_amount": None,
                                    "sor_evidence_quote": "",
                                    "sor_source_document": "",
                                    "sor_extraction_attempted": False,
                                    "sor_mobilisation_amount": None,
                                    "sor_subscription_amount": None,
                                    "sor_demobilisation_amount": None,
                                    "sor_components": {},
                                }
                            )
                            assessments[serial_number] = assessment
                        except (OpenAIError, ValueError) as error:
                            errors[serial_number] = str(error)

                commercial_state = {
                    "reference_hash": reference_hash,
                    "proposal_hash": new_hash,
                    "schema_version": _ASSESSMENT_SCHEMA_VERSIONS[
                        "workflow_commercial"
                    ],
                    "assessments": assessments,
                    "errors": errors,
                    "sor_errors": {},
                    "sor_extraction_complete": False,
                    "sor_reextract_required": False,
                }
                st.session_state["workflow_commercial"] = commercial_state
                try:
                    sorted_tenderers = _sort_tenderers_by_bct_price(
                        confirmed,
                        assessments,
                    )
                except ValueError:
                    st.rerun()
                    return
                sorted_hash = _proposal_hash(sorted_tenderers, packages)
                st.session_state["workflow_confirmed_tenderers"] = sorted_tenderers
                st.session_state["workflow_proposal_hash"] = sorted_hash
                commercial_state["proposal_hash"] = sorted_hash
                st.session_state["workflow_commercial"] = commercial_state
                st.rerun()
            return

        st.success(
            "Step 1 complete: BCT prices are scored out of 30 and tenderers "
            "are ordered from highest price to lowest."
        )
        if sor_extraction_needed:
            st.subheader("Step 2 — Option Term SOR extraction and scoring")
            if st.button(
                (
                    "Retry Option Term extraction and calculate /10 scores"
                    if sor_extraction_complete
                    else "Extract Option Term components and calculate /10 scores"
                ),
                type="primary",
                key=f"workflow_extract_sor_{proposal_hash[:10]}",
            ):
                confirmed = confirmed_names()
                if confirmed is None:
                    return
                new_hash = _proposal_hash(confirmed, packages)
                if new_hash != proposal_hash:
                    _clear_assessments()
                    st.session_state.pop("workflow_debarment", None)
                    st.session_state["workflow_confirmed_tenderers"] = confirmed
                    st.session_state["workflow_proposal_hash"] = new_hash
                    st.warning("Tenderer names changed; complete BCT scoring again.")
                    st.rerun()
                    return
                settings = _secret_section("openai")
                api_key = str(settings.get("api_key", "")).strip()
                model = str(settings.get("model", "gpt-4o-mini")).strip()
                if not api_key:
                    st.error(
                        "AI extraction is not configured. Add an [openai] API key."
                    )
                    return
                assessments = dict(commercial_state["assessments"])
                sor_errors = {}
                with st.spinner("Extracting and scoring Option Term SOR components..."):
                    client = OpenAI(api_key=api_key)
                    for tenderer in tenderers:
                        serial_number = str(tenderer["S/N"])
                        try:
                            sor_result = extract_option_term_sor_values(
                                packages[tenderer["S/N"]]["documents"],
                                client,
                                model,
                            )
                            assessment = dict(assessments[serial_number])
                            for field in (
                                "sor_amount",
                                "sor_evidence_quote",
                                "sor_source_document",
                                "sor_extraction_attempted",
                                "sor_mobilisation_amount",
                                "sor_subscription_amount",
                                "sor_demobilisation_amount",
                                "sor_components",
                            ):
                                assessment[field] = sor_result[field]
                            previous_issues = assessment.get("issues", [])
                            if not isinstance(previous_issues, list):
                                previous_issues = []
                            assessment["issues"] = [
                                issue
                                for issue in previous_issues
                                if not (
                                    isinstance(issue, str)
                                    and "Option Term SOR" in issue
                                )
                            ] + sor_result["issues"]
                            assessments[serial_number] = assessment
                        except (OpenAIError, ValueError) as error:
                            sor_errors[serial_number] = str(error)

                commercial_state["assessments"] = assessments
                commercial_state["sor_errors"] = sor_errors
                commercial_state["sor_extraction_complete"] = True
                commercial_state["sor_reextract_required"] = False
                st.session_state["workflow_commercial"] = commercial_state
                st.rerun()
                return
            if not sor_extraction_complete:
                return

        if not option_term_tenderers:
            st.error(
                "No tenderer has a valid Option Term price score. No further "
                "assessment can proceed until at least one valid score is "
                "available."
            )
            return

        if st.button(
            "Proceed to Critical Criteria Assessment",
            type="primary",
            key=f"workflow_proceed_to_debarment_{proposal_hash[:10]}",
        ):
            confirmed = confirmed_names()
            if confirmed is None:
                return
            if _proposal_hash(confirmed, packages) != proposal_hash:
                st.error(
                    "Tenderer names changed. Complete BCT scoring again before "
                    "continuing."
                )
                return
            st.session_state["workflow_confirmed_tenderers"] = confirmed
            st.session_state["workflow_stage"] = 4
            st.rerun()
        return

    debarment_statuses = st.session_state.get("workflow_debarment", {})
    option_term_tenderers = _current_option_term_tenderers(tenderers)
    if stage == 4:
        st.header("Step 4a - Debarment Status Confirmation")
        st.write(
            "Select one status for each tenderer. A tenderer marked Debarred "
            "stops here; only Not Debarred tenderers proceed."
        )
        if st.button("Back", key="workflow_back_4"):
            st.session_state["workflow_stage"] = 3
            st.rerun()
        if not option_term_tenderers:
            st.error(
                "No tenderer has a valid Option Term price score. No further "
                "assessment can proceed."
            )
            return
        st.subheader("Tenderers with a Valid Option Term Price Score")
        st.dataframe(
            _option_term_eligibility_summary_rows(
                option_term_tenderers,
                st.session_state.get("workflow_commercial"),
            ),
            hide_index=True,
            use_container_width=True,
        )
        statuses = st.session_state.setdefault("workflow_debarment", {})
        for tenderer in option_term_tenderers:
            serial_number = str(tenderer["S/N"])
            with st.container(border=True):
                st.markdown(f"**{tenderer['Tenderers Name']}**")
                left, right = st.columns(2)
                for column, option in (
                    (left, "Debarred"),
                    (right, "Not Debarred"),
                ):
                    option_key = (
                        "debarred" if option == "Debarred" else "notdebarred"
                    )
                    if column.button(
                        option,
                        key=f"workflow_debarment_{serial_number}_{option_key}",
                        type=(
                            "primary"
                            if statuses.get(serial_number) == option
                            else "secondary"
                        ),
                        use_container_width=True,
                    ):
                        if statuses.get(serial_number) != option:
                            _clear_assessments(preserve_commercial=True)
                            statuses[serial_number] = option
                            st.rerun()
                if serial_number in statuses:
                    st.caption(f"Selected: {statuses[serial_number]}")
        complete = all(
            str(item["S/N"]) in statuses
            for item in option_term_tenderers
        )
        if not complete:
            st.warning("Select a Debarment status for every tenderer.")
        if st.button(
            "Continue to Full Compliance",
            type="primary",
            disabled=not complete,
        ):
            st.session_state["workflow_stage"] = 5
            st.rerun()
        return

    if not option_term_tenderers:
        st.error(
            "No tenderer has a valid Option Term price score. No further "
            "assessment can proceed."
        )
        st.session_state["workflow_stage"] = 3
        st.rerun()
        return
    if any(
        str(item["S/N"]) not in debarment_statuses
        for item in option_term_tenderers
    ):
        st.error("Complete the manual Debarment Status step first.")
        st.session_state["workflow_stage"] = 4
        st.rerun()
        return

    if stage == 5:
        candidates = _tenderers_after_gates(tenderers, "debarment")
        if candidates:
            st.subheader("Tenderers proceeding to Full Compliance")
            st.dataframe(
                [
                    {"Tenderer": item["Tenderers Name"]}
                    for item in candidates
                ],
                hide_index=True,
                use_container_width=True,
            )
        _render_assessment(
            5,
            "workflow_full_compliance",
            "Step 4b - Full Compliance Checks",
            "Assess Full Compliance",
            "Checking submission completeness, format, and substantive compliance...",
            candidates,
            packages,
            reference_documents,
            reference_hash,
            proposal_hash,
            _display_full_compliance,
        )
        return

    full_compliance_candidates = _tenderers_after_gates(
        tenderers,
        "full_compliance",
    )
    if stage == 6:
        _render_assessment(
            6,
            "workflow_option_term",
            "Step 4c — Option Term check",
            "Assess Option Term submission",
            "Assessing the Option Term submission...",
            full_compliance_candidates,
            packages,
            reference_documents,
            reference_hash,
            proposal_hash,
            _display_option_term,
        )
        return

    option_candidates = _tenderers_after_gates(
        tenderers,
        "option_term",
    )
    if stage == 7:
        _render_assessment(
            7,
            "workflow_innovation",
            "Step 5 - Innovation and Development Requirement",
            "Assess Annex C2",
            "Assessing genuine innovation and development evidence in Annex C2...",
            option_candidates,
            packages,
            reference_documents,
            reference_hash,
            proposal_hash,
            _display_innovation,
        )
        return

    innovation_candidates = _tenderers_after_gates(
        tenderers,
        "innovation",
    )
    if stage == 8:
        _render_quality_stage(
            innovation_candidates,
            packages,
            reference_documents,
            reference_hash,
            proposal_hash,
        )
        return
    if stage == 9:
        _render_price_and_results(
            tenderers,
            packages,
            reference_hash,
            proposal_hash,
        )
