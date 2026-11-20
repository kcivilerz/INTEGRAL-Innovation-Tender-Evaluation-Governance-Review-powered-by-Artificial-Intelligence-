# INTEGRAL

INTEGRAL is a Streamlit application foundation for **Innovation Tender
Evaluation, Governance & Review**.

The welcome page includes a demo username-and-password sign-in. Its credentials
are read from Streamlit secrets and are not stored in the source code.

## Requirements

- Python 3.10 or newer
- pip

## Run locally (Windows PowerShell)

From the project directory, install the dependencies for your current Python
installation and start Streamlit:

```powershell
python -m pip install --user -r requirements.txt
python -m streamlit run app.py
```

Before starting the app, create `.streamlit\secrets.toml` and enter a private
username and password, plus an OpenAI API key:

```toml
[auth]
username = "your_username"
password = "choose_a_private_password"

[openai]
api_key = "your_openai_api_key"
model = "gpt-4o-mini"
```

Keep the real credentials private. `.streamlit/secrets.toml` is excluded from
Git. For a deployed Streamlit app, configure both `[auth]` and `[openai]` in
the deployment's secrets settings instead of committing the local secrets
file. The PDF analysis sends extracted document text and rendered page images
to OpenAI. Image-heavy and text-poor pages are analyzed with the configured
vision-capable model (for example, `gpt-4o-mini`), which may increase API usage
and processing time.

Tender reference, title, tenderer names, and tendered amounts are all extracted
from the same boundary: document content before the `RESPONSE DETAILS` heading.
Content after that heading is excluded. Scanned/image-based pages are supported
through vision analysis. If text extraction finds no tenderers, the eligible
pages are retried with visual extraction before the app reports that none were
identified.
Extracted tenderer rows are editable in the app. Select **Confirm** to review
the updated values and upload one or more proposal files for each tenderer.
PDF, Word, Excel, PowerPoint, ZIP, and image files are accepted; uploaded files
are retained in the current app session for further processing.
Select **Continue** to upload the Tender Evaluation Criteria and Tender
Evaluation Matrix in separate sections, and add multiple Technical Requirement
Documents such as the Project Brief, Tender Specification, or technical
annexes. These documents are also held in the current app session and are not
processed yet. **Continue to Evaluate Tender Submissions** opens a placeholder
page for the next workflow step.
On the evaluation-documents page, click **Extract Criteria** after uploading
both the Tender Evaluation Criteria and Tender Evaluation Matrix. The Tender
Evaluation Matrix supplies the displayed table columns and rows; the Tender
Evaluation Criteria document is used to verify that the criteria match. Any
differences are reported for review rather than displayed as duplicate
criteria. Criteria are classified as critical only when explicitly labeled
critical, and the extracted Critical Criteria and Other Criteria are shown in
editable tables.
S/N values must remain unique positive whole numbers and tenderer names cannot
be blank. The editable **Tendered Amount (SGD)** field displays numbers with
thousand separators and two decimal places, without currency symbols. Enter
digits with optional correctly grouped thousand separators and up to two
decimal places.

Open the local URL printed by Streamlit (normally
`http://localhost:8501`). Stop the app with `Ctrl+C`.

## Project layout

```text
.
├── app.py                 # Streamlit entry point
├── tender_summary_rag.py  # PDF retrieval and multimodal tender extraction
├── evaluation_criteria_rag.py  # Evaluation criteria extraction
├── requirements.txt       # Python dependencies
├── .streamlit/
│   ├── config.toml        # Streamlit appearance defaults
│   └── secrets.toml       # Local demo credentials (create locally; not committed)
├── assets/
│   └── integral-evaluation.svg  # Welcome-page process infographic
└── src/
    └── integral/          # Application logic package
        └── __init__.py
```

The sign-in is a lightweight demo gate for a single configured account; it is
not production-grade identity management or authorization. Use an identity
provider for real users or sensitive information. The authenticated workspace
is a placeholder for tender intake, evaluation criteria, governance controls,
and review workflows.
