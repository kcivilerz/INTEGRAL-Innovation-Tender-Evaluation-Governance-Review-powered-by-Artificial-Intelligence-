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
username and password:

```toml
[auth]
username = "your_username"
password = "choose_a_private_password"
```

Keep the real credentials private. `.streamlit/secrets.toml` is excluded from
Git. For a deployed Streamlit app, configure the same `[auth]` values using the
deployment's secrets settings instead of committing the local secrets file.

Open the local URL printed by Streamlit (normally
`http://localhost:8501`). Stop the app with `Ctrl+C`.

## Project layout

```text
.
├── app.py                 # Streamlit entry point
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
