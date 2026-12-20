import base64
import mimetypes
import urllib.parse
from datetime import datetime, timezone

import requests
import streamlit as st

API_URL = "http://localhost:8000"

st.set_page_config(page_title="Simple Social", page_icon="🚀", layout="centered")

# Initialize session state
for key, default in {"token": None, "user": None, "flash": None}.items():
    if key not in st.session_state:
        st.session_state[key] = default


# ---------- Helpers ----------

def get_headers():
    """Get authorization headers with token"""
    if st.session_state.token:
        return {"Authorization": f"Bearer {st.session_state.token}"}
    return {}


def logout():
    st.session_state.user = None
    st.session_state.token = None


def flash(message, icon="✅"):
    """Queue a toast that survives st.rerun()."""
    st.session_state.flash = (message, icon)


def show_flash():
    if st.session_state.flash:
        message, icon = st.session_state.flash
        st.toast(message, icon=icon)
        st.session_state.flash = None


def api(method, path, **kwargs):
    """Call the backend; show a friendly message instead of a traceback if it's down."""
    try:
        response = requests.request(
            method, f"{API_URL}{path}", headers=get_headers(), timeout=60, **kwargs
        )
    except requests.ConnectionError:
        st.error(
            f"Can't reach the backend at {API_URL}. "
            "Start it in another terminal with `uv run main.py`."
        )
        st.stop()
    except requests.Timeout:
        st.error("The backend took too long to respond. Please try again.")
        st.stop()

    # Token expired (JWT lifetime is 1 hour) -> back to login
    if response.status_code == 401 and st.session_state.token:
        logout()
        flash("Your session expired. Please log in again.", "🔒")
        st.rerun()
    return response


def error_detail(response, fallback="Something went wrong"):
    try:
        detail = response.json().get("detail", fallback)
    except ValueError:
        return fallback
    # fastapi-users returns codes like "REGISTER_USER_ALREADY_EXISTS"
    friendly = {
        "REGISTER_USER_ALREADY_EXISTS": "An account with this email already exists.",
        "LOGIN_BAD_CREDENTIALS": "Invalid email or password.",
        "LOGIN_USER_NOT_VERIFIED": "Please verify your email first.",
    }
    if isinstance(detail, dict):  # e.g. REGISTER_INVALID_PASSWORD
        return detail.get("reason", fallback)
    if isinstance(detail, list):  # pydantic validation errors
        return "; ".join(err.get("msg", "") for err in detail)
    return friendly.get(detail, detail)


def time_ago(iso_string):
    """Turn '2026-12-13T16:24:13.945' (stored as UTC) into '5m ago'."""
    try:
        created = datetime.fromisoformat(iso_string)
    except ValueError:
        return iso_string[:10]
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    seconds = int((datetime.now(timezone.utc) - created).total_seconds())
    if seconds < 60:
        return "just now"
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            value = seconds // size
            return f"{value}{unit} ago" if unit != "d" or value < 7 else created.strftime("%b %d, %Y")
    return "just now"


# ---------- ImageKit URL helpers ----------

def encode_text_for_overlay(text):
    """Encode text for ImageKit overlay - base64 then URL encode"""
    if not text:
        return ""
    base64_text = base64.b64encode(text.encode("utf-8")).decode("utf-8")
    return urllib.parse.quote(base64_text)


def create_transformed_url(original_url, transformation_params, caption=None):
    if caption:
        encoded_caption = encode_text_for_overlay(caption)
        # Add text overlay at bottom with semi-transparent background
        text_overlay = f"l-text,ie-{encoded_caption},ly-N20,lx-20,fs-100,co-white,bg-000000A0,l-end"
        transformation_params = text_overlay

    parts = original_url.split("/")
    # Only transform ImageKit URLs shaped like https://ik.imagekit.io/<id>/<path>
    if not transformation_params or len(parts) < 5 or "imagekit.io" not in parts[2]:
        return original_url

    file_path = "/".join(parts[4:])
    base_url = "/".join(parts[:4])
    return f"{base_url}/tr:{transformation_params}/{file_path}"


# ---------- Pages ----------

def login_page():
    st.title("🚀 Welcome to Simple Social")
    st.caption("Share photos and videos with everyone.")

    login_tab, signup_tab = st.tabs(["Login", "Sign Up"])

    with login_tab:
        # A form lets the user press Enter to submit
        with st.form("login_form"):
            email = st.text_input("Email", placeholder="you@example.com")
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Login", type="primary", width="stretch")

        if submitted:
            if not email or not password:
                st.warning("Enter your email and password.")
                return
            # FastAPI Users JWT login expects form data with "username"
            response = api("POST", "/auth/jwt/login", data={"username": email, "password": password})
            if response.status_code != 200:
                st.error(error_detail(response, "Invalid email or password."))
                return

            st.session_state.token = response.json()["access_token"]
            user_response = api("GET", "/users/me")
            if user_response.status_code == 200:
                st.session_state.user = user_response.json()
                flash(f"Welcome back, {email}!", "👋")
                st.rerun()
            else:
                logout()
                st.error("Logged in, but failed to load your profile.")

    with signup_tab:
        with st.form("signup_form", clear_on_submit=False):
            email = st.text_input("Email", placeholder="you@example.com", key="signup_email")
            password = st.text_input("Password", type="password", key="signup_password")
            confirm = st.text_input("Confirm password", type="password", key="signup_confirm")
            submitted = st.form_submit_button("Create account", type="primary", width="stretch")

        if submitted:
            if not email or not password:
                st.warning("Enter an email and password.")
            elif password != confirm:
                st.error("Passwords don't match.")
            else:
                response = api("POST", "/auth/register", json={"email": email, "password": password})
                if response.status_code == 201:
                    st.success("Account created! Switch to the Login tab to sign in.")
                else:
                    st.error(f"Registration failed: {error_detail(response)}")


def upload_page():
    st.title("📸 Share Something")

    uploaded_file = st.file_uploader(
        "Choose media",
        type=["png", "jpg", "jpeg", "gif", "webp", "mp4", "mov", "mkv", "webm", "avi"],
    )

    if uploaded_file:
        mime_type = (
            uploaded_file.type
            or mimetypes.guess_type(uploaded_file.name)[0]
            or "application/octet-stream"
        )
        # Preview before posting
        if mime_type.startswith("video/"):
            st.video(uploaded_file)
        else:
            st.image(uploaded_file, width="stretch")

    caption = st.text_area("Caption", placeholder="What's on your mind?", max_chars=300)

    if st.button("Share", type="primary", disabled=uploaded_file is None, width="stretch"):
        with st.spinner("Uploading..."):
            files = {"file": (uploaded_file.name, uploaded_file.getvalue(), mime_type)}
            response = api("POST", "/upload", files=files, data={"caption": caption})

        if response.status_code == 200:
            flash("Posted!", "🎉")
            st.session_state.next_page = "🏠 Feed"  # jump to the feed to see the new post
            st.rerun()
        else:
            st.error(f"Upload failed: {error_detail(response)}")


@st.dialog("Delete post?")
def confirm_delete(post_id):
    st.write("This can't be undone.")
    col1, col2 = st.columns(2)
    if col1.button("Cancel", width="stretch"):
        st.rerun()
    if col2.button("Delete", type="primary", width="stretch"):
        response = api("DELETE", f"/posts/{post_id}")
        if response.status_code == 200:
            flash("Post deleted.", "🗑️")
            st.rerun()
        else:
            st.error(f"Failed to delete post: {error_detail(response)}")


def render_post(post):
    with st.container(border=True):
        header, actions = st.columns([5, 1], vertical_alignment="center")
        with header:
            you = " (you)" if post.get("is_owner") else ""
            st.markdown(f"**{post['email']}**{you} · :gray[{time_ago(post['created_at'])}]")
        with actions:
            if post.get("is_owner"):
                if st.button("🗑️", key=f"delete_{post['id']}", help="Delete post"):
                    confirm_delete(post["id"])

        caption = post.get("caption") or ""
        if post["file_type"] == "image":
            st.image(post["url"], width="stretch")
        else:
            st.video(create_transformed_url(post["url"], "w-400,h-200,cm-pad_resize,bg-blurred"))
        if caption:
            st.write(caption)


def feed_page():
    title, refresh = st.columns([5, 1], vertical_alignment="center")
    title.title("🏠 Feed")
    if refresh.button("🔄", help="Refresh feed"):
        st.rerun()

    response = api("GET", "/feed")
    if response.status_code != 200:
        st.error(f"Failed to load feed: {error_detail(response)}")
        return

    posts = response.json()["posts"]
    if not posts:
        st.info("No posts yet! Be the first to share something.")
        return

    only_mine = st.toggle("Show only my posts")
    if only_mine:
        posts = [p for p in posts if p.get("is_owner")]
        if not posts:
            st.info("You haven't posted anything yet.")
            return

    for post in posts:
        render_post(post)


# ---------- Main app logic ----------

show_flash()

if st.session_state.user is None:
    login_page()
else:
    # A widget's value can only be changed before it is drawn, so apply queued navigation here
    if st.session_state.get("next_page"):
        st.session_state.page = st.session_state.pop("next_page")

    with st.sidebar:
        st.title(f"👋 Hi {st.session_state.user['email']}!")
        page = st.radio("Navigate:", ["🏠 Feed", "📸 Upload"], key="page")
        st.divider()
        if st.button("Logout", width="stretch"):
            logout()
            st.rerun()

    if page == "🏠 Feed":
        feed_page()
    else:
        upload_page()
