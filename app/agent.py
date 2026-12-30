
import logging
import os
import re
import sqlite3
import uuid
import time
from contextlib import contextmanager
from pathlib import Path


from docx import Document
from sqlalchemy import create_engine

from langfuse import get_client, propagate_attributes
from langfuse.langchain import CallbackHandler
from langchain_ollama import ChatOllama
from langchain_core.messages import HumanMessage, AIMessage
from langchain_community.chat_message_histories import SQLChatMessageHistory


# =========================================================
# 1. CONFIGURATION
# =========================================================

MODEL_NAME = "llama3.2"

BASE_DIR = Path(__file__).resolve().parent.parent
OUTPUT_DIR = BASE_DIR / "generated"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = BASE_DIR / "conversations.db"
DATABASE_URL = f"sqlite:///{DB_PATH.as_posix()}"

HISTORY_TOKEN_BUDGET = 4000
SUMMARY_TRIGGER_RATIO = 0.70
SUMMARY_TRIGGER_TOKENS = int(
    HISTORY_TOKEN_BUDGET * SUMMARY_TRIGGER_RATIO
)

RECENT_TURNS = 3
RECENT_MESSAGES = RECENT_TURNS * 2
SUMMARY_TARGET_TOKENS = 600

logger = logging.getLogger(__name__)

langfuse_client = None

langfuse_tracing_enabled = (
    os.getenv("LANGFUSE_TRACING_ENABLED", "true").lower() != "false"
)

langfuse_credentials_configured = all((
    os.getenv("LANGFUSE_PUBLIC_KEY"),
    os.getenv("LANGFUSE_SECRET_KEY"),
))

if langfuse_tracing_enabled and langfuse_credentials_configured:
    try:
        langfuse_client = get_client()
        logger.info("Langfuse tracing initialized successfully.")
    except Exception:
        logger.exception(
            "Langfuse initialization failed. "
            "Continuing without Langfuse tracing."
        )
elif langfuse_tracing_enabled:
    logger.info(
        "Langfuse credentials are not configured. "
        "Continuing without Langfuse tracing."
    )
else:
    logger.info("Langfuse tracing is disabled.")


# =========================================================
# 2. LLM INITIALIZATION
# =========================================================

llm = ChatOllama(
    model=MODEL_NAME,
    temperature=0.0
)


# =========================================================
# 3. DATABASE CONNECTION
# =========================================================

@contextmanager
def get_db_connection():
    connection = sqlite3.connect(
        DB_PATH,
        timeout=30
    )
    connection.row_factory = sqlite3.Row

    try:
        yield connection
        connection.commit()

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


engine = create_engine(
    DATABASE_URL,
    connect_args={"timeout": 30}
)


def initialize_database():
    """
    Create missing tables without deleting existing data.
    """

    with get_db_connection() as connection:

        connection.execute("""
            CREATE TABLE IF NOT EXISTS conversations (
                conversation_id TEXT PRIMARY KEY,
                title TEXT DEFAULT 'New Conversation',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS conversation_summaries (
                conversation_id TEXT PRIMARY KEY,
                summary TEXT DEFAULT '',
                summarized_message_count INTEGER DEFAULT 0,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (conversation_id)
                    REFERENCES conversations(conversation_id)
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS documents (
                document_id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                title TEXT,
                file_path TEXT NOT NULL,
                version INTEGER,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (conversation_id)
                    REFERENCES conversations(conversation_id)
            )
        """)

        # New table: stores the latest editable draft.
        connection.execute("""
            CREATE TABLE IF NOT EXISTS conversation_drafts (
                conversation_id TEXT PRIMARY KEY,
                title TEXT,
                content TEXT NOT NULL,
                revision INTEGER DEFAULT 1,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (conversation_id)
                    REFERENCES conversations(conversation_id)
            )
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_documents_conversation
            ON documents(conversation_id)
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_conversations_updated
            ON conversations(updated_at)
        """)


initialize_database()


# =========================================================
# 4. CONVERSATION MANAGEMENT
# =========================================================

def validate_conversation_id(conversation_id):

    try:
        return str(uuid.UUID(conversation_id))

    except (ValueError, TypeError, AttributeError):
        raise ValueError("Invalid conversation ID.")


def get_history(conversation_id):

    conversation_id = validate_conversation_id(
        conversation_id
    )

    with get_db_connection() as connection:

        connection.execute("""
            INSERT OR IGNORE INTO conversations
            (conversation_id, title)
            VALUES (?, ?)
        """, (
            conversation_id,
            "New Conversation"
        ))

        connection.execute("""
            INSERT OR IGNORE INTO conversation_summaries
            (conversation_id, summary, summarized_message_count)
            VALUES (?, ?, ?)
        """, (
            conversation_id,
            "",
            0
        ))

    return SQLChatMessageHistory(
        session_id=conversation_id,
        table_name="message_store",
        connection=engine
    )


def conversation_exists(conversation_id):

    with get_db_connection() as connection:

        row = connection.execute("""
            SELECT 1
            FROM conversations
            WHERE conversation_id = ?
        """, (conversation_id,)).fetchone()

    return row is not None


def conversation_history(conversation_id):

    conversation_id = validate_conversation_id(
        conversation_id
    )

    if not conversation_exists(conversation_id):
        return []

    history = get_history(conversation_id)

    return [
        {
            "role": (
                "user"
                if isinstance(message, HumanMessage)
                else "assistant"
            ),
            "content": message.content
        }
        for message in history.messages
    ]


def list_conversations():

    with get_db_connection() as connection:

        rows = connection.execute("""
            SELECT conversation_id, title
            FROM conversations
            ORDER BY updated_at DESC
        """).fetchall()

    conversations = []

    for row in rows:

        history = get_history(
            row["conversation_id"]
        )

        turn_count = sum(
            isinstance(message, HumanMessage)
            for message in history.messages
        )

        conversations.append({
            "conversation_id": row["conversation_id"],
            "title": row["title"],
            "turn_count": turn_count
        })

    return conversations


def delete_conversation(conversation_id):
    """Permanently delete a conversation and its associated data/files."""
    conversation_id = validate_conversation_id(conversation_id)

    # Read document paths before removing their database records.
    with get_db_connection() as connection:
        conversation = connection.execute(
            "SELECT conversation_id FROM conversations WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchone()

        if conversation is None:
            raise ValueError("Conversation not found.")

        documents = connection.execute(
            "SELECT document_id, file_path FROM documents WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchall()

        # SQLChatMessageHistory creates this table when history is first used.
        message_table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'message_store'"
        ).fetchone()

        if message_table:
            connection.execute(
                "DELETE FROM message_store WHERE session_id = ?",
                (conversation_id,),
            )

        connection.execute(
            "DELETE FROM documents WHERE conversation_id = ?",
            (conversation_id,),
        )
        connection.execute(
            "DELETE FROM conversation_drafts WHERE conversation_id = ?",
            (conversation_id,),
        )
        connection.execute(
            "DELETE FROM conversation_summaries WHERE conversation_id = ?",
            (conversation_id,),
        )
        connection.execute(
            "DELETE FROM conversations WHERE conversation_id = ?",
            (conversation_id,),
        )

    # Only remove DOCX files located directly inside this app's generated folder.
    generated_dir = OUTPUT_DIR.resolve()
    files_to_delete = set()

    for document in documents:
        candidates = [
            Path(document["file_path"]),
            generated_dir / f"{document['document_id']}.docx",
        ]
        for candidate in candidates:
            try:
                resolved = candidate.resolve()
                if (
                    resolved.parent == generated_dir
                    and resolved.suffix.lower() == ".docx"
                ):
                    files_to_delete.add(resolved)
            except (OSError, ValueError):
                logger.warning("Could not resolve document path: %s", candidate)

    deleted_files = 0
    failed_files = []
    for file_path in files_to_delete:
        try:
            if file_path.is_file():
                file_path.unlink()
                deleted_files += 1
        except OSError:
            logger.exception("Could not delete generated document: %s", file_path)
            failed_files.append(file_path.name)

    logger.info(
        "Deleted conversation %s; removed %s DOCX file(s).",
        conversation_id,
        deleted_files,
    )
    return {
        "conversation_id": conversation_id,
        "deleted_documents": deleted_files,
        "file_deletion_warnings": failed_files,
        "message": "Conversation and associated database data deleted.",
    }


def update_conversation_title(conversation_id, title):

    with get_db_connection() as connection:

        connection.execute("""
            UPDATE conversations
            SET
                title = CASE
                    WHEN title = 'New Conversation' THEN ?
                    ELSE title
                END,
                updated_at = CURRENT_TIMESTAMP
            WHERE conversation_id = ?
        """, (
            title[:50],
            conversation_id
        ))


# =========================================================
# 5. LLM RESPONSE HANDLING
# =========================================================

def extract_response_text(content):

    if isinstance(content, str):
        return content.strip()

    if isinstance(content, list):

        text_parts = []

        for item in content:

            if isinstance(item, str):
                text_parts.append(item)

            elif isinstance(item, dict):
                if isinstance(item.get("text"), str):
                    text_parts.append(item["text"])

        return "\n".join(text_parts).strip()

    raise TypeError(
        f"Unexpected LLM response type: {type(content)}"
    )


def invoke_llm(prompt, operation_name="generate-response"):
    start_time = time.perf_counter()

    logger.info("LLM invocation started. operation=%s", operation_name)

    try:
        if langfuse_client is None:
            response = llm.invoke(prompt)
        else:
            response = llm.invoke(
                prompt,
                config={
                    "callbacks": [CallbackHandler()],
                    "run_name": operation_name,
                }
            )

        result = extract_response_text(response.content)

        duration_ms = (time.perf_counter() - start_time) * 1000

        logger.info(
            "LLM invocation completed. operation=%s duration_ms=%.2f",
            operation_name,
            duration_ms,
        )

        return result

    except Exception:
        duration_ms = (time.perf_counter() - start_time) * 1000

        logger.exception(
            "LLM invocation failed. operation=%s duration_ms=%.2f",
            operation_name,
            duration_ms,
        )

        raise

# =========================================================
# 6. TOKEN ESTIMATION
# =========================================================

def estimate_tokens(text):
    """
    Approximate token count.
    This is not an exact tokenizer.
    """

    return max(1, len(text) // 4)


# =========================================================
# 7. DRAFT STORAGE
# =========================================================

def get_latest_draft(conversation_id):
    """
    Retrieve the latest saved draft from SQLite.
    """

    conversation_id = validate_conversation_id(
        conversation_id
    )

    with get_db_connection() as connection:

        row = connection.execute("""
            SELECT
                conversation_id,
                title,
                content,
                revision,
                updated_at
            FROM conversation_drafts
            WHERE conversation_id = ?
        """, (conversation_id,)).fetchone()

    if row is None:
        return None

    return dict(row)


def save_latest_draft(conversation_id, content):
    """
    Insert a new draft or update the existing draft.
    Every update increments the revision number.
    """

    conversation_id = validate_conversation_id(
        conversation_id
    )

    if not isinstance(content, str) or not content.strip():
        raise ValueError("Draft content cannot be empty.")

    title = extract_document_title(content)

    with get_db_connection() as connection:

        connection.execute("""
            INSERT INTO conversation_drafts (
                conversation_id,
                title,
                content,
                revision,
                updated_at
            )
            VALUES (?, ?, ?, 1, CURRENT_TIMESTAMP)

            ON CONFLICT(conversation_id)
            DO UPDATE SET
                title = excluded.title,
                content = excluded.content,
                revision = conversation_drafts.revision + 1,
                updated_at = CURRENT_TIMESTAMP
        """, (
            conversation_id,
            title,
            content.strip()
        ))

    return get_latest_draft(conversation_id)


def extract_document_title(content):

    for line in content.splitlines():

        line = line.strip()

        if line:
            return line.lstrip("# ").strip()[:200]

    return "Generated Document"


# =========================================================
# 8. CONVERSATION SUMMARY MANAGEMENT
# =========================================================

def get_conversation_summary(conversation_id):

    with get_db_connection() as connection:

        row = connection.execute("""
            SELECT summary, summarized_message_count
            FROM conversation_summaries
            WHERE conversation_id = ?
        """, (conversation_id,)).fetchone()

    if row is None:
        return "", 0

    return (
        row["summary"],
        row["summarized_message_count"]
    )


def message_to_text(message):

    return f"{message.type}: {message.content}"


def summarize_conversation(existing_summary, messages):

    new_messages = "\n".join(
        message_to_text(message)
        for message in messages
    )

    prompt = f"""
You are a conversation summarization assistant.

Update the existing conversation summary using the new messages.

EXISTING SUMMARY:
{existing_summary or "No previous summary."}

NEW CONVERSATION MESSAGES:
{new_messages}

Preserve:

1. Original user objective.
2. Important requirements and constraints.
3. Decisions made by the user.
4. Changes and modifications requested.
5. Important document details.
6. Unresolved requirements.
7. Relevant document references and versions.

Instructions:

- Combine the existing summary with new information.
- Do not repeat information unnecessarily.
- Do not invent facts.
- Do not discard important user instructions.
- Keep the summary concise and structured.
- Aim for approximately {SUMMARY_TARGET_TOKENS} tokens.
- Return only the updated summary.
"""

    summary = invoke_llm(
        prompt,
        operation_name="summarize-conversation"
    )

    if not summary:
        raise ValueError("The LLM generated an empty summary.")

    return summary


def update_conversation_summary(conversation_id):
    """
    Summarize older messages when the token threshold is reached.
    Original messages are never deleted.
    """

    history = get_history(conversation_id)
    messages = history.messages

    existing_summary, summarized_count = (
        get_conversation_summary(conversation_id)
    )

    unsummarized_messages = messages[summarized_count:]

    context_text = (
        existing_summary
        + "\n"
        + "\n".join(
            message_to_text(message)
            for message in unsummarized_messages
        )
    )

    current_tokens = estimate_tokens(context_text)

    if current_tokens < SUMMARY_TRIGGER_TOKENS:
        return False

    # Preserve the latest three complete turns.
    end_index = max(
        0,
        len(messages) - RECENT_MESSAGES
    )

    if end_index <= summarized_count:
        return False

    messages_to_summarize = messages[
        summarized_count:end_index
    ]

    if not messages_to_summarize:
        return False

    logger.info(
        "Summarizing conversation %s. Estimated tokens: %s",
        conversation_id,
        current_tokens
    )

    updated_summary = summarize_conversation(
        existing_summary,
        messages_to_summarize
    )

    with get_db_connection() as connection:

        connection.execute("""
            UPDATE conversation_summaries
            SET
                summary = ?,
                summarized_message_count = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE conversation_id = ?
        """, (
            updated_summary,
            end_index,
            conversation_id
        ))

    logger.info(
        "Summary updated. Covered messages: %s",
        end_index
    )

    return True


def get_llm_context(conversation_id):
    """
    Before first summary:
        Use complete conversation history.

    After summary:
        Use summary + latest three turns.
    """

    history = get_history(conversation_id)
    messages = history.messages

    summary, _ = get_conversation_summary(
        conversation_id
    )

    if summary:
        recent_messages = messages[-RECENT_MESSAGES:]
    else:
        recent_messages = messages

    return {
        "summary": summary,
        "recent_messages": [
            {
                "role": (
                    "user"
                    if isinstance(message, HumanMessage)
                    else "assistant"
                ),
                "content": message.content
            }
            for message in recent_messages
        ]
    }


# =========================================================
# 9. CHAT AND DRAFT GENERATION
# =========================================================



def parse_ai_output(raw_response):
    """
    Detect complete documents even when the model
    mistakenly wraps them in CHAT_REPLY markers.
    """

    raw_response = raw_response.strip()

    # 1. Explicit document marker
    draft_match = re.search(
        r"<<<DOCUMENT_DRAFT>>>(.*?)<<<END_DOCUMENT_DRAFT>>>",
        raw_response,
        flags=re.DOTALL
    )

    if draft_match:
        return "draft", draft_match.group(1).strip()

    # 2. Extract content inside chat markers, if present
    chat_match = re.search(
        r"<<<CHAT_REPLY>>>(.*?)<<<END_CHAT_REPLY>>>",
        raw_response,
        flags=re.DOTALL
    )

    if chat_match:
        content = chat_match.group(1).strip()
    else:
        content = raw_response

    # Remove any remaining markers
    content = re.sub(
        r"<<<(?:CHAT_REPLY|END_CHAT_REPLY|DOCUMENT_DRAFT|END_DOCUMENT_DRAFT)>>>",
        "",
        content
    ).strip()

    # 3. Detect Markdown-style documents
    headings = re.findall(
        r"(?m)^#{1,3}\s+.+$",
        content
    )

    if len(headings) >= 2 and len(content) > 250:
        return "draft", content

    # 4. Detect day-wise travel itineraries
    day_matches = list(re.finditer(
        r"(?im)^\s*(?:#{1,3}\s*)?Day\s+\d+\s*[:\-–]",
        content
    ))

    if len(day_matches) >= 3 and len(content) > 500:
        # Start the draft from the first itinerary day,
        # removing conversational introduction.
        itinerary = content[day_matches[0].start():].strip()

        if not itinerary.startswith("#"):
            itinerary = "# Travel Itinerary\n\n" + itinerary

        return "draft", itinerary

    # 5. Detect other substantial structured documents
    if (
        len(content) > 700
        and (
            content.count("\n- ") >= 3
            or content.count("\n1. ") >= 2
        )
    ):
        return "draft", content

    return "chat", content

def chat_with_agent(user_message, conversation_id):
    """
    Normal chat operation.

    The AI can create or revise a draft.
    Drafts are stored in SQLite.
    No Word document is created here.
    """
    logger.info(
    "Chat processing started. conversation_id=%s",
    conversation_id)

    if (
        not isinstance(user_message, str)
        or not user_message.strip()
    ):
        raise ValueError("Please enter a valid message.")

    user_message = user_message.strip()

    if len(user_message) > 6000:
        raise ValueError("The message is too long.")

    conversation_id = validate_conversation_id(
        conversation_id
    )

    if langfuse_client is None:
        return _chat_with_agent(user_message, conversation_id)

    with langfuse_client.start_as_current_observation(
        as_type="span",
        name="chat-response",
        input={"message": user_message},
    ) as trace:
        with propagate_attributes(
            session_id=conversation_id,
            trace_name="chat-response",
            metadata={"feature": "document-assistant"},
        ):
            result = _chat_with_agent(
                user_message,
                conversation_id
            )

        trace.update(
            output={"response": result["response"]}
        )
        return result


def _chat_with_agent(user_message, conversation_id):

    history = get_history(conversation_id)

    # Retrieve context before saving the latest user message.
    context = get_llm_context(conversation_id)

    current_draft = get_latest_draft(conversation_id)
    logger.info(
    "Conversation context retrieved. conversation_id=%s has_existing_draft=%s",
    conversation_id,
    bool(current_draft))

    recent_context = "\n".join(
        f"{message['role']}: {message['content']}"
        for message in context["recent_messages"]
    )

    if current_draft:
        draft_context = current_draft["content"]
        draft_instruction = """
The user already has a saved document draft.

You are now operating in DOCUMENT REVISION MODE.
Your primary responsibility is to modify the EXISTING SAVED DRAFT
according to the user's LATEST MESSAGE.

REVISION RULES:
1. Read the entire current saved document and the latest user instruction.
2. Identify every specific change requested by the user.
3. Apply every requested change to the document.
4. Do not merely repeat the previous draft.
5. Do not ignore, overlook, or reinterpret explicit instructions.
6. Preserve all existing content the user did not ask to change.
7. Do not unnecessarily rewrite unrelated sections.
8. Return the COMPLETE revised document, not just changed paragraphs.

EDIT OPERATIONS:
- MOVE: Remove the specified content from its original location and place it
  in the requested destination. It must not remain in the original location.
- ADD: Add the requested content to the specified location.
- REMOVE: Completely remove the specified content.
- REPLACE: Replace the old content with the requested content.
- REORDER: Change the order while preserving the specified content.

EXAMPLE:
If the user says "put water sports and the local market in Day 3":
- Remove water sports from Day 2.
- Remove the local market from Day 2.
- Add both activities to Day 3.
- Preserve all other activities and days unchanged.

Before responding, internally verify that every requested change is present,
that moved content is absent from its original location, and that unrelated
content has been preserved.

If the user requests a modification, return the COMPLETE revised document
using DOCUMENT_DRAFT markers.
If the user only asks a question without requesting a change, answer using
CHAT_REPLY markers and do not modify the draft.
If the user requests a completely different document, create a new complete
 document using DOCUMENT_DRAFT markers.
"""
    else:
        draft_context = "No draft exists yet."
        draft_instruction = """
There is no existing document draft.

MANDATORY BEHAVIOUR:

- If the user requests a document, itinerary, travel plan,
  report, proposal, or any other written deliverable,
  GENERATE THE COMPLETE FIRST DRAFT IMMEDIATELY.
- Never ask the user questions before generating the first draft.
- Never ask for dates, budget, preferences, interests,
  audience, or other optional details before drafting.
- When information is missing, make sensible and reasonable
  assumptions.
- Clearly mention important assumptions in the document.
- For travel itineraries, include major attractions,
  sightseeing locations, activities, food suggestions,
  and a practical day-wise schedule.
- For other documents, choose an appropriate structure
  based on the user's request.
- Do not return an explanation of what you plan to generate.
- Do not return a list of questions.
- Always return the complete document using
  DOCUMENT_DRAFT markers.
- If the user asks a modification or refinement, apply the changes and return the entire updated draft, 
  and make sure to preserve previously agreed requirements unless explicitly changed, make sure the modifications are applied as per the user's request.

Only respond conversationally if the user is asking
a general question and is NOT requesting a document.
"""


    prompt = f"""
You are an intelligent AI document assistant.

Help users prepare, review, and refine professional documents.

PREVIOUS CONVERSATION SUMMARY:
{context["summary"] or "No previous summary."}

RECENT CONVERSATION:
{recent_context or "No previous messages."}

CURRENT SAVED DOCUMENT DRAFT:
{draft_context}

==================================================
LATEST USER INSTRUCTION - HIGHEST PRIORITY
==================================================
{user_message}

Apply this instruction directly to the current saved draft.
Do not return the old draft without applying the requested changes.

==================================================
REVISION INSTRUCTIONS
==================================================
{draft_instruction}

IMPORTANT OUTPUT FORMAT:

For a complete new or revised document, return exactly:

<<<DOCUMENT_DRAFT>>>
# Document Title

Complete document content here.
<<<END_DOCUMENT_DRAFT>>>

For a normal conversational answer, return exactly:

<<<CHAT_REPLY>>>
Your conversational response here.
<<<END_CHAT_REPLY>>>


Additional rules:
- Generate the complete document or itinerary immediately, before asking about preferences.
- Return only one of the two specified output formats; never place a complete document inside `CHAT_REPLY` markers.
- Use sensible default assumptions, stating them clearly when necessary. Never invent facts.
- Ask for preferences only after generating the first draft. Do not ask if the user prefers suggestions or says they do not know.
- When revising, always return the entire updated draft and preserve previously agreed requirements unless changed.
- Treat explicit user edit instructions as mandatory; verify that each requested move, addition, removal, replacement, or reorder is reflected in the returned draft.
- For a MOVE instruction, remove the content from its original location; do not duplicate it in both locations.
- If the user approves the draft, asks to download it, or requests a Word file, proceed without asking them to repeat the request.
- Never let missing optional details or previous unanswered questions prevent document generation.
- Never claim a Word document has been generated unless it actually has been created.

"""
    logger.info(
    "Preparing to generate AI response. conversation_id=%s",
    conversation_id)

    # Generate the AI response before saving the new messages.
    raw_response = invoke_llm(
        prompt,
        operation_name="generate-document-response"
    )


    if not raw_response:
        raise ValueError("The AI returned an empty response.")

    response_type, assistant_message = parse_ai_output(
        raw_response
    )

    logger.info(
    "AI response parsed. conversation_id=%s response_type=%s",conversation_id,response_type)

    if not assistant_message:
        raise ValueError("The AI returned an empty response.")

    draft_updated = False
    saved_draft = current_draft

    if response_type == "draft":

        saved_draft = save_latest_draft(
            conversation_id,
            assistant_message
        )

        draft_updated = True

        logger.info(
    "Document draft saved. conversation_id=%s",
    conversation_id)

        # Display the complete generated draft in the chat.
        assistant_message = assistant_message
     
    # Save the conversation only after successful AI response.
    history.add_user_message(user_message)
    history.add_ai_message(assistant_message)

    logger.info(
    "Conversation messages saved. conversation_id=%s",
    conversation_id)

    update_conversation_title(
        conversation_id,
        user_message.split("\n")[0]
    )

    # Summarization failure must not affect chat success.
    try:
        summary_updated = update_conversation_summary(
            conversation_id
        )

    except Exception:
        logger.exception(
            "Conversation summarization failed."
        )
        summary_updated = False

    logger.info(
    "Chat processing completed. conversation_id=%s draft_updated=%s summary_updated=%s",
    conversation_id,draft_updated,summary_updated)

    return {
        "conversation_id": conversation_id,
        "response": assistant_message,
        "draft": saved_draft,
        "draft_updated": draft_updated,
        "summary_updated": summary_updated
    }


# =========================================================
# 10. WORD DOCUMENT CREATION
# =========================================================

def write_docx(content):
    """
    Create a new Word document using a unique UUID.
    Existing document files are never overwritten.
    """

    document = Document()


    lines = [
        line.strip()
        for line in content.splitlines()
        if line.strip()
    ]

    for index, line in enumerate(lines):

        if index == 0:
            document.add_heading(
                line.lstrip("# ").strip(),
                level=0
            )

        elif line.startswith("### "):
            document.add_heading(
                line[4:],
                level=2
            )

        elif line.startswith("## "):
            document.add_heading(
                line[3:],
                level=1
            )

        elif line.startswith("# "):
            document.add_heading(
                line[2:],
                level=1
            )

        elif line.startswith(("- ", "* ")):
            document.add_paragraph(
                line[2:],
                style="List Bullet"
            )

        elif (
            len(line) > 2
            and line[0].isdigit()
            and line[1:3] in (". ", ") ")
        ):
            document.add_paragraph(
                line[3:],
                style="List Number"
            )

        else:
            document.add_paragraph(line)

    document_id = str(uuid.uuid4())

    document_path = (
        OUTPUT_DIR / f"{document_id}.docx"
    ).resolve()

    document.save(str(document_path))

    return document_id, str(document_path)


# =========================================================
# 11. DOCUMENT METADATA AND VERSIONING
# =========================================================

def save_document_metadata(
    document_id,
    conversation_id,
    title,
    document_path
):
    """
    Save a new document version.
    Version numbering is maintained per conversation.
    """

    with get_db_connection() as connection:

        version = connection.execute("""
            SELECT COALESCE(MAX(version), 0) + 1
            FROM documents
            WHERE conversation_id = ?
        """, (
            conversation_id,
        )).fetchone()[0]

        connection.execute("""
            INSERT INTO documents (
                document_id,
                conversation_id,
                title,
                file_path,
                version
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            document_id,
            conversation_id,
            title,
            document_path,
            version
        ))

    return version


def get_document_versions(conversation_id):
    """
    Retrieve all document versions for a conversation.
    """

    conversation_id = validate_conversation_id(
        conversation_id
    )

    with get_db_connection() as connection:

        rows = connection.execute("""
            SELECT
                document_id,
                title,
                version,
                created_at
            FROM documents
            WHERE conversation_id = ?
            ORDER BY version DESC
        """, (
            conversation_id,
        )).fetchall()

    return [
        {
            "document_id": row["document_id"],
            "title": row["title"],
            "version": row["version"],
            "created_at": row["created_at"]
        }
        for row in rows
    ]


def get_document_record(document_id):
    """
    Retrieve document metadata by document ID.
    """

    with get_db_connection() as connection:

        row = connection.execute("""
            SELECT *
            FROM documents
            WHERE document_id = ?
        """, (
            document_id,
        )).fetchone()

    if row is None:
        return None

    return dict(row)


# =========================================================
# 12. ON-DEMAND DOCUMENT GENERATION
# =========================================================

def generate_document_from_conversation(conversation_id):
    """
    Generate a Word document from the exact latest saved draft.

    No LLM call is made here.
    Every successful request creates a new DOCX version.
    """

    conversation_id = validate_conversation_id(
        conversation_id
    )

    if not conversation_exists(conversation_id):
        raise ValueError("Conversation not found.")

    saved_draft = get_latest_draft(conversation_id)

    if saved_draft is None:
        raise ValueError(
            "No document draft is available. "
            "Please ask the AI to create a document first."
        )

    content = saved_draft["content"]

    if not content.strip():
        raise ValueError("The saved document draft is empty.")

    title = extract_document_title(content)

    # Create a unique DOCX file using the saved draft.
    document_id, document_path = write_docx(content)

    logger.info(
    "Word document file created successfully. document_id=%s path=%s",document_id,document_path)

    try:
        version = save_document_metadata(
            document_id,
            conversation_id,
            title,
            document_path
        )

    except Exception:
        # Remove an unregistered file if metadata saving fails.
        Path(document_path).unlink(missing_ok=True)
        raise

    logger.info(
    "Document generation completed successfully. "
    "document_id=%s conversation_id=%s version=%s draft_revision=%s",
    document_id,
    conversation_id,
    version,
    saved_draft["revision"] )

    return {
        "conversation_id": conversation_id,
        "document_id": document_id,
        "document_path": document_path,
        "title": title,
        "version": version,
        "content": content,
        "draft_revision": saved_draft["revision"],
        "download_url": f"/documents/{document_id}"
    }
