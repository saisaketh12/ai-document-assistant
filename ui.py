
import os
import re
import requests
import streamlit as st


# =========================================================
# CONFIGURATION
# =========================================================

API_BASE = os.getenv(
    "AGENT_API_URL",
    "http://127.0.0.1:8000"
).rstrip("/")


st.set_page_config(
    page_title="AI Document Assistant",
    page_icon="📝",
    layout="wide"
)

st.title("AI Document Assistant")

st.markdown("""
<style>
    .block-container {
        padding-top: 2rem;
        padding-bottom: 3rem;
        max-width: 1150px;
    }

    h1, h2, h3 {
        letter-spacing: -0.4px;
    }

    [data-testid="stMarkdownContainer"] h1 {
        font-size: 1.8rem;
        margin-bottom: 1rem;
    }

    [data-testid="stMarkdownContainer"] h2 {
        font-size: 1.35rem;
        margin-top: 1.5rem;
        margin-bottom: 0.65rem;
    }

    [data-testid="stMarkdownContainer"] h3 {
        font-size: 1.12rem;
        margin-top: 1.1rem;
    }

    [data-testid="stMarkdownContainer"] p,
    [data-testid="stMarkdownContainer"] li {
        font-size: 1rem;
        line-height: 1.75;
    }

    div[data-testid="stVerticalBlockBorderWrapper"] {
        border-radius: 12px;
        padding: 1rem;
    }

    div.stButton > button[kind="primary"] {
        min-height: 3rem;
        font-size: 1.05rem;
        font-weight: 600;
        border-radius: 9px;
    }
</style>
""", unsafe_allow_html=True)

st.caption(
    "Discuss, refine and generate professional Word documents "
    "with AI assistance."
)


# =========================================================
# SESSION STATE
# =========================================================

DEFAULT_STATE = {
    "conversation_id": None,
    "turns": [],
    "versions": [],
    "latest_document": None,
    "latest_draft": None
}

for key, value in DEFAULT_STATE.items():
    if key not in st.session_state:
        st.session_state[key] = value


# =========================================================
# API HELPER FUNCTIONS
# =========================================================

def api_get(path, timeout=30):
    response = requests.get(
        f"{API_BASE}{path}",
        timeout=timeout
    )

    response.raise_for_status()
    return response.json()


def api_post(path, payload, timeout=600):
    response = requests.post(
        f"{API_BASE}{path}",
        json=payload,
        timeout=timeout
    )

    response.raise_for_status()
    return response.json()


def api_delete(path, timeout=60):
    response = requests.delete(
        f"{API_BASE}{path}",
        timeout=timeout
    )

    response.raise_for_status()
    return response.json()


def start_new_chat():
    result = api_post(
        "/conversations",
        {},
        timeout=30
    )

    st.session_state.conversation_id = result["conversation_id"]
    st.session_state.turns = []
    st.session_state.versions = []
    st.session_state.latest_document = None
    st.session_state.latest_draft = None


def load_conversation(conversation_id):
    history = api_get(
        f"/conversations/{conversation_id}"
    )

    versions_result = api_get(
        f"/conversations/{conversation_id}/documents"
    )

    st.session_state.conversation_id = conversation_id
    st.session_state.turns = history.get("turns", [])
    st.session_state.versions = versions_result.get(
        "documents", []
    )

    # Load the draft saved in SQLite.
    st.session_state.latest_draft = history.get("draft")

    # The previous generated document details are available
    # through the persistent version history.
    st.session_state.latest_document = None


def load_document_versions():
    conversation_id = st.session_state.conversation_id

    if not conversation_id:
        return

    result = api_get(
        f"/conversations/{conversation_id}/documents"
    )

    st.session_state.versions = result.get(
        "documents", []
    )


def refresh_conversation():
    conversation_id = st.session_state.conversation_id

    if not conversation_id:
        return

    history = api_get(
        f"/conversations/{conversation_id}"
    )

    st.session_state.turns = history.get("turns", [])
    st.session_state.latest_draft = history.get("draft")

    load_document_versions()


def normalize_content(content):
    if isinstance(content, str):
        return content

    if isinstance(content, list):
        parts = []

        for item in content:
            if isinstance(item, str):
                parts.append(item)

            elif isinstance(item, dict):
                parts.append(item.get("text", ""))

        return "\n".join(parts)

    return str(content)



def display_conversation(turns):
    for turn in turns:
        role = turn.get("role", "assistant")

        if role not in ("user", "assistant"):
            continue

        content = normalize_content(
            turn.get("content", "")
        )

        # Remove model output markers from older messages.
        content = re.sub(
            r"<<<(?:CHAT_REPLY|END_CHAT_REPLY|DOCUMENT_DRAFT|END_DOCUMENT_DRAFT)>>>",
            "",
            content
        ).strip()

        with st.chat_message(role):
            st.markdown(content)



def download_document(document_id):
    response = requests.get(
        f"{API_BASE}/documents/{document_id}",
        timeout=60
    )

    response.raise_for_status()
    return response.content


def safe_filename(title):
    filename = re.sub(
        r'[<>:"/\\|?*]',
        "",
        str(title)
    ).strip()

    return filename or "document"


def get_draft_content(draft):
    if not isinstance(draft, dict):
        return ""

    return normalize_content(
        draft.get("content", "")
    )


# =========================================================
# SIDEBAR - CONVERSATION HISTORY
# =========================================================

@st.dialog("Delete conversation?")
def show_delete_confirmation(conversation_id, conversation_title):

    st.write(
        f"Are you sure you want to delete "
        f"**{conversation_title}**?"
    )

    st.warning(
        "All associated data, including chat messages, "
        "summaries, saved drafts, and generated Word (.docx) "
        "documents, will be permanently deleted. "
        "This action cannot be undone."
    )

    col1, col2 = st.columns(2)

    with col1:
        if st.button(
            "Cancel",
            use_container_width=True
        ):
            st.rerun()

    with col2:
        if st.button(
            "Delete permanently",
            type="primary",
            use_container_width=True
        ):

            try:

                api_delete(
                    f"/conversations/{conversation_id}"
                )

                # Clear the current UI state only if
                # the deleted conversation is active.
                if (
                    st.session_state.conversation_id
                    == conversation_id
                ):

                    st.session_state.conversation_id = None
                    st.session_state.turns = []
                    st.session_state.versions = []
                    st.session_state.latest_document = None
                    st.session_state.latest_draft = None

                st.rerun()

            except requests.RequestException as exc:

                st.error(
                    f"Could not delete conversation: {exc}"
                )

with st.sidebar:

    st.header("Chats")

    if st.button(
        "＋ New chat",
        use_container_width=True
    ):
        try:
            start_new_chat()
            st.rerun()

        except requests.RequestException as exc:
            st.error(
                f"Could not create conversation: {exc}"
            )

    st.divider()

    try:
        chats = api_get("/conversations").get(
            "conversations", []
        )

        if not chats:
            st.caption(
                "Your conversations will appear here."
            )

       
        for chat in chats:

            conversation_id = chat.get("conversation_id")

            title = chat.get(
                "title",
                "Untitled conversation"
            )

            label = (
                f"{title} · "
                f"{chat.get('turn_count', 0)} turn(s)"
            )

            is_active = (
                conversation_id
                == st.session_state.conversation_id
            )

            chat_col, delete_col = st.columns(
                [0.85, 0.15]
            )

            with chat_col:

                if st.button(
                    f"{'● ' if is_active else ''}{label}",
                    key=f"chat_{conversation_id}",
                    use_container_width=True
                ):

                    try:

                        load_conversation(conversation_id)
                        st.rerun()

                    except requests.RequestException as exc:

                        st.error(
                            f"Could not reopen conversation: {exc}"
                        )

            with delete_col:

                if st.button(
                    "🗑️",
                    key=f"delete_{conversation_id}",
                    help="Delete this conversation permanently"
                ):

                    show_delete_confirmation(
                        conversation_id,
                        title
                    )


    except requests.RequestException:
        st.warning(
            "API is not connected. Start FastAPI to load chats."
        )


# =========================================================
# MAIN CONVERSATION AREA
# =========================================================

if st.session_state.conversation_id is None:

    st.info(
        "Start a new chat from the sidebar or send a message "
        "below to begin automatically."
    )

else:

    st.caption(
        f"Conversation ID: "
        f"`{st.session_state.conversation_id}`"
    )


# Display previous conversation messages.

display_conversation(
    st.session_state.turns
)


# =========================================================
# CHAT INPUT
# =========================================================

prompt = st.chat_input(
    "Describe your document or ask for changes..."
)

if prompt:

    try:

        # Automatically create a conversation if necessary.
        if st.session_state.conversation_id is None:
            start_new_chat()

        conversation_id = st.session_state.conversation_id

        with st.spinner(
            "AI is processing your request. "
            "This may take a few minutes..."
        ):

            result = api_post(
                "/chat",
                {
                    "message": prompt,
                    "conversation_id": conversation_id
                },
                timeout=600
            )

            # Reload the complete saved conversation and draft.
            refresh_conversation()

        st.rerun()

    except requests.Timeout:

        st.error(
            "The AI response timed out. "
            "Check the FastAPI terminal and Ollama."
        )

    except requests.HTTPError as exc:

        if exc.response is not None:
            st.error(
                f"API error: {exc.response.status_code} - "
                f"{exc.response.text}"
            )
        else:
            st.error(f"API request failed: {exc}")

    except requests.RequestException as exc:

        st.error(
            f"Could not connect to the API: {exc}"
        )


# =========================================================
# LATEST SAVED DRAFT AND DOCUMENT GENERATION
# =========================================================

draft = st.session_state.latest_draft
draft_content = get_draft_content(draft)

if draft_content:

    st.divider()

    st.subheader("Document Preview")

    if isinstance(draft, dict):
        revision = draft.get("revision")

        if revision is not None:
            st.caption(f"Draft revision: {revision}")

    with st.container(border=True):
        st.markdown(draft_content)

    st.caption(
        "Review the content above. You can request changes "
        "through chat before generating the Word document."
    )

    existing_versions = st.session_state.versions

    if existing_versions:
        button_label = "Generate New Document Version"
        st.caption(
            f"Previously generated versions: {len(existing_versions)}"
        )
    else:
        button_label = "Generate Document"

    if st.button(
        f"📄 {button_label}",
        type="primary",
        use_container_width=True
    ):

        try:
            conversation_id = st.session_state.conversation_id

            with st.spinner("Creating your Word document..."):

                result = api_post(
                    "/generate-document",
                    {
                        "conversation_id": conversation_id
                    },
                    timeout=600
                )

            st.session_state.latest_document = result
            load_document_versions()

            st.success(
                f"Document generated successfully! "
                f"Version {result['version']}."
            )

            st.rerun()

        except requests.Timeout:
            st.error(
                "Document generation timed out. "
                "Check the FastAPI terminal."
            )

        except requests.HTTPError as exc:
            if exc.response is not None:
                st.error(
                    f"Document generation failed: "
                    f"{exc.response.status_code} - "
                    f"{exc.response.text}"
                )
            else:
                st.error(f"API request failed: {exc}")

        except requests.RequestException as exc:
            st.error(f"Could not connect to the API: {exc}")

        except (KeyError, ValueError) as exc:
            st.error(f"Unexpected API response: {exc}")

elif st.session_state.conversation_id:

    st.info(
        "Your document preview will appear here after "
        "the AI creates the first draft."
    )


# =========================================================
# DOCUMENT VERSION HISTORY
# =========================================================

if st.session_state.versions:

    st.divider()

    st.subheader("Document Version History")

    st.caption(
        "Every generated version is stored separately. "
        "Previous versions are never overwritten."
    )

    for version in st.session_state.versions:

        document_id = version.get("document_id")
        version_number = version.get("version", "-")
        title = version.get("title", "Document")

        with st.container(border=True):

            col1, col2 = st.columns([3, 1])

            with col1:

                st.write(f"**{title}**")

                st.caption(
                    f"Version {version_number} · "
                    f"{version.get('created_at', '')}"
                )

            with col2:

                try:

                    file_data = download_document(
                        document_id
                    )

                    filename = (
                        f"{safe_filename(title)}"
                        f"_v{version_number}.docx"
                    )

                    st.download_button(
                        label="Download",
                        data=file_data,
                        file_name=filename,
                        mime=(
                            "application/vnd.openxmlformats-officedocument."
                            "wordprocessingml.document"
                        ),
                        key=f"version_download_{document_id}",
                        use_container_width=True
                    )

                except requests.RequestException:

                    st.caption(
                        "Download unavailable"
                    )
