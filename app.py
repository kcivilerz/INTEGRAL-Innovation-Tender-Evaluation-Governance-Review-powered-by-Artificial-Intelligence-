import hmac
from pathlib import Path

import streamlit as st
from streamlit.errors import StreamlitSecretNotFoundError
from tender_workflow_ui import (
    clear_tender_workflow_state,
    render_tender_workflow,
)


def _get_secret_section(section: str):
    try:
        return st.secrets.get(section, {})
    except StreamlitSecretNotFoundError:
        return {}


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
    div[class*="_debarred"]:not([class*="_notdebarred"]) button[kind="primary"],
    div[class*="_debarred"]:not([class*="_notdebarred"]) button[data-testid="stBaseButton-primary"] {
        background: #c62828 !important;
        border-color: #c62828 !important;
        color: white !important;
    }
    div[class*="_debarred"]:not([class*="_notdebarred"]) button[kind="primary"]:hover,
    div[class*="_debarred"]:not([class*="_notdebarred"]) button[data-testid="stBaseButton-primary"]:hover {
        background: #b71c1c !important;
        border-color: #b71c1c !important;
        color: white !important;
    }
    div[class*="_notdebarred"] button[kind="primary"],
    div[class*="_notdebarred"] button[data-testid="stBaseButton-primary"] {
        background: #1976d2 !important;
        border-color: #1976d2 !important;
        color: white !important;
    }
    div[class*="_notdebarred"] button[kind="primary"]:hover,
    div[class*="_notdebarred"] button[data-testid="stBaseButton-primary"]:hover {
        background: #1565c0 !important;
        border-color: #1565c0 !important;
        color: white !important;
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


def render_workspace() -> None:
    """Render the app content available after a successful demo login."""
    header, logout = st.columns([5, 1])
    with header:
        st.markdown('<div class="brand">INTEGRAL</div>', unsafe_allow_html=True)
    with logout:
        if st.button("Log out", use_container_width=True):
            clear_tender_workflow_state()
            st.session_state.pop("authenticated", None)
            st.session_state.pop("username", None)
            st.rerun()
    render_tender_workflow()


if st.session_state.get("authenticated", False):
    render_workspace()
    st.stop()

auth_settings = _get_secret_section("auth")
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
