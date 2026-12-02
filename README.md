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
py -m pip install --user -r requirements.txt
py -m streamlit run app.py
```

To enable sign-in and AI extraction, create `.streamlit\secrets.toml` and enter
a private username and password, plus an OpenAI API key. The app can start
without this file, but those features remain disabled and setup guidance is
shown:

```toml
[auth]
username = "your_username"
password = "choose_a_private_password"

[openai]
api_key = "your_openai_api_key"
model = "gpt-4o-mini"
```

## Run with Docker (Windows PowerShell)

With Docker Desktop running, build and start the app from the project directory:

```powershell
docker build -t integral .
docker run --rm -p 127.0.0.1:8501:8501 integral
```

Open `http://localhost:8501`. To enable sign-in and AI extraction, create the
secrets file described above and mount it read-only instead:

```powershell
docker run --rm -p 127.0.0.1:8501:8501 --mount "type=bind,source=$(Join-Path $PWD '.streamlit\secrets.toml'),target=/app/.streamlit/secrets.toml,readonly" integral
```

The secrets file is excluded from the build context and image. Stop the
container with `Ctrl+C`.

## Application workflow

Keep the real credentials private. `.streamlit/secrets.toml` is excluded from
Git. For a deployed Streamlit app, configure both `[auth]` and `[openai]` in
the deployment's secrets settings instead of committing the local secrets file.
The evaluation workspace now follows a staged tender workflow. AI assessment
requests send extracted tender and proposal text to OpenAI; scanned or
text-poor PDF pages may also be sent as rendered images to the configured
vision-capable model. Uploads and assessment results are retained in the
current app session.

1. **Published tender documents:** Upload the Invitation to Tender, GeBIZ
   templates, Technical Requirements, and evaluation matrix.
2. **Tenderer submissions:** Upload one tenderer's proposal at a time using
   loose files or a folder. For loose files, the app identifies the tenderer
   locally from text in a Form of Tender PDF, a filename prefix, or a shared
   distinctive filename prefix, then groups the other files in that batch
   under the same tenderer. Scanned PDFs without selectable text cannot
   provide a name this way. If the files do not provide a clear identity,
   upload them inside a folder named for the tenderer. Review the listed files
   and confirm that the folder is complete. Add the next tenderer and repeat,
   or select **Complete upload all proposals** when finished. ZIP files are
   not accepted. Limits are 25 MB per file, 100 MB total per tenderer, and
   200 files per tenderer.
3. **Price scoring:** Step 3 uses the tenderer names confirmed during upload
   and performs commercial evaluation in two explicit steps. Its summary is
   headed **Price Score (BCT only)**. **Step 1** extracts Breakdown Cost of Tender (BCT) prices
   from Excel or PDF submissions, orders proposals from highest to lowest, and
   scores BCT out of 30 using
   `lowest BCT price / tenderer's BCT price * 30`. Review this result before
   continuing. The **Price Score (BCT only)** table contains BCT Order,
   Tenderer, Breakdown Cost Tender (SGD), and BCT price score (/30), sorted by
   highest score first. **Step 2** extracts Mobilisation, Subscription of Developed
   Solution, and De-Mobilisation from the `4.SOR-Option Term` worksheet (or
   matching PDF section). For Excel, it reads a populated Cost column and
   calculates Quantity × Unit Rate when Cost is blank. For PDFs, it reads the
   Cost column from the Option Term table. It sums the verified amounts and
   scores the Option Term total out of 10 using
   `lowest Option Term total / tenderer's Option Term total * 10`. The
   **Price Score (Option Term)** table shows its component amounts, total, and
   score. The final **Combined Price Score (BCT + Option Term)** table adds the
   BCT and Option Term scores out of 40 and orders tenderers by highest combined
   score first; tenderers without valid Option Term scores are marked
   **Not eligible**.
   Only tenderers with a verified Option Term total and calculated /10 score
   proceed to Critical Criteria Assessment; other tenderers are excluded.
   BCT scores use all uploaded tenderers; Option Term scores use only tenderers
   with verified totals. Final scores are recalculated for tenderers who pass
   the evaluation gates. Unverified BCT prices must be resolved before
   proceeding.
4. **Debarment gate:** Manually select **Debarred** or **Not Debarred** for
   every tenderer. A Debarred tenderer stops here; only tenderers marked
   **Not Debarred** are listed for and assessed in Full Compliance. Step 4a
   shows a summary of tenderers with valid Option Term scores; only these
   tenderers receive a debarment decision. Selected **Debarred** and
   **Not Debarred** buttons are highlighted red and blue, respectively.
5. **Full Compliance gate:** AI checks the BCT, SOR, Annexes A1–A2, B1–B5, and
   C1–C4 against the uploaded tender documents. The result table shows
   Submission, Section, Submission Status, Substantive findings, and Reviewer
   Remark, which reviewers can edit for each row. Submission Status is
   Submitted, Not Submitted, or To be Verify.
   If a proposal file cannot be read, the failure is reported and the other
   readable files are still assessed; conclusions affected by unreadable
   evidence remain unconfirmed. If the AI omits its summary, the app displays
   an overall summary calculated from the validated checks and flags the
   omission. Invalid response formats are retried once.
   For every tenderer, a reviewer must select Pass or Fail and record a reason
   before continuing. Only reviewer-Pass tenderers proceed to Step 4c,
   including when the decision differs from the AI finding.
6. **Step 4c — Option Term check:** The submitted SOR is automatically checked for the
   **Option Term: One-Time Deployment** section. Excel worksheet names and
   cell contents are extracted for assessment; PDF submissions are checked
   directly for the Option Term Schedule of Rates section and its cost items.
   The worksheet tab or PDF evidence is shown. Only tenderers automatically
   assessed as Pass proceed to Development and Innovation; Fail or Unable to
   determine results do not proceed.
7. **Step 5 - Innovation and Development Requirement:** AI reviews Annex C2 and
   relevant evidence elsewhere in the technical proposal. It verifies that the
   tenderer explains what requires development, the innovative technologies or
   approaches employed, and how the proposal advances beyond existing market
   offerings. All three elements require proposal evidence. A reviewer must
   select Pass or Fail and record a reason for every tenderer before continuing.
8. **Step 6 - Quality Score:** Only tenderers who pass the preceding critical
   criteria are assessed. On entry, AI scores each eligible tenderer's uploaded
   submission against all 15 criteria and their discrete matrix bands:
   Organisation Chart (4), Key Team Personnel (6), Project Delivery Approach
   (20), and Technical Proposal (30). Tenderers must score at least **30/60** to
   proceed. The uploaded matrix must match the supported 15 criteria and score
   bands; other matrices are not scored with this fixed rubric. AI recommendations,
   reviewer scores, and reviewer remarks appear together for each criterion.
   Reviewer scores must use that criterion's matrix bands, and changes or scores
   entered when AI cannot score require a remark. Permitted AI recommendations
   without verifiable evidence are marked "verify" and require a reviewer remark;
   they cannot determine the quality gate without reviewer confirmation. Save
   reviewer scores for every tenderer to finalize the quality totals and
   continue. The consolidated table compares these totals and highlights all
   tenderers meeting the 30/60 threshold. A saved score below 30 is marked
   as failed and its save button is red. The next screen calculates the
   combined price and quality scores. The AI assessment retries unresolved
   recommendations. If some proposal files cannot
   be read, it scores the readable material provisionally and lists the unreadable
   files; a reviewer must save scores before the quality gate can be completed.
   If all criteria score zero or the AI's narrative conflicts with the calculated
   total, the app requests a separate assessment for each criterion group. This
   uses additional AI calls. The AI assessment can also be explicitly re-run
   when needed; saved reviewer scores remain in place until cleared by the reviewer.
9. **Price and final ranking:** The app extracts the BCT tendered total and the
   Mobilisation, Subscription of Developed Solution, and Demobilisation
   amounts from the Option Term SOR worksheet. The app verifies each amount
   against its source row/table and sums the three amounts to calculate the SOR
   total. If an amount cannot be verified, a reviewer may enter the missing
   total and record a reason. The tendered-price component is scored out of 30
   and SOR out of 10; each uses lowest verified price ÷ tenderer's price ×
   weight. The final score is Quality /60 plus Price /40,
   for a total out of 100; only tenderers passing every gate are ranked, in
   descending combined-score order.

All automated findings include source evidence where available. A tenderer
with missing or unreadable evidence is not silently passed. Scores and reviewer
decisions remain in the current app session.

Open the local URL printed by Streamlit (normally
`http://localhost:8501`). Stop the app with `Ctrl+C`.

## Project layout

```text
.
├── app.py                 # Streamlit entry point
├── tender_summary_rag.py  # PDF retrieval and multimodal tender extraction
├── evaluation_criteria_rag.py  # Evidence-based submission and quality assessment
├── tender_price_scoring.py # Weighted price and combined quality-price scoring
├── tender_workflow_ui.py   # Ordered tender evaluation stages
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
