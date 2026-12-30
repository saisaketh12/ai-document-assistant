import logging
import re
import time

from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.logging_config import (
    configure_logging,
    request_id_context,
)

# Initialize logging before importing the agent.
configure_logging()

from app.agent import (
    OUTPUT_DIR,
    chat_with_agent,
    generate_document_from_conversation,
    list_conversations,
    conversation_history as get_agent_conversation_history,
    get_history,
    get_latest_draft,
    get_document_versions,
    get_document_record,
    delete_conversation
)



# =========================================================
# APPLICATION INITIALIZATION
# =========================================================

logger = logging.getLogger(__name__)

app = FastAPI(
    title="AI Document Assistant",
    version="2.1.0"
)


@app.middleware("http")
async def log_requests(request, call_next):
    """
    Log every HTTP request with a unique request ID and duration.
    """

    request_id = str(uuid4())

    # Make the request ID available to all application loggers.
    token = request_id_context.set(request_id)

    request.state.request_id = request_id

    start_time = time.perf_counter()

    logger.info(
        "HTTP request started. method=%s path=%s",
        request.method,
        request.url.path
    )

    try:
        response = await call_next(request)

        duration_ms = (
            time.perf_counter() - start_time
        ) * 1000

        response.headers["X-Request-ID"] = request_id

        logger.info(
            "HTTP request completed. method=%s path=%s "
            "status_code=%s duration_ms=%.2f",
            request.method,
            request.url.path,
            response.status_code,
            duration_ms
        )

        return response

    except Exception:
        duration_ms = (
            time.perf_counter() - start_time
        ) * 1000

        logger.exception(
            "HTTP request failed. method=%s path=%s "
            "duration_ms=%.2f",
            request.method,
            request.url.path,
            duration_ms
        )

        raise

    finally:
        request_id_context.reset(token)


# =========================================================
# REQUEST MODELS
# =========================================================

class ChatRequest(BaseModel):

    message: str = Field(
        ...,
        min_length=1,
        max_length=6000,
        description="User message for the AI conversation"
    )

    conversation_id: str = Field(
        ...,
        min_length=8,
        max_length=80
    )


class GenerateDocumentRequest(BaseModel):

    conversation_id: str = Field(
        ...,
        min_length=8,
        max_length=80
    )
    
# =========================================================
# HEALTH CHECK
# =========================================================

@app.get("/health")
def health():

    return {
        "status": "ok"
    }


# =========================================================
# CONVERSATION ENDPOINTS
# =========================================================

@app.post("/conversations")
def create_conversation():
    """
    Create a new conversation.
    """

    conversation_id = str(uuid4())

    get_history(conversation_id)

    return {
        "conversation_id": conversation_id,
        "message": "New conversation created."
    }


@app.get("/conversations")
def conversations():
    """
    Retrieve all conversations.
    """

    return {
        "conversations": list_conversations()
    }


@app.get("/conversations/{conversation_id}")
def conversation_history(conversation_id: str):
    """
    Retrieve conversation messages and its latest saved draft.
    """

    try:

        turns = get_agent_conversation_history(
            conversation_id
        )

        if not turns:
            raise HTTPException(
                status_code=404,
                detail="Conversation not found"
            )

        draft = get_latest_draft(
            conversation_id
        )

        return {
            "conversation_id": conversation_id,
            "turns": turns,
            "draft": draft
        }

    except ValueError as exc:

        raise HTTPException(
            status_code=400,
            detail=str(exc)
        )


# =========================================================
# DELETE CONVERSATION
# =========================================================

@app.delete("/conversations/{conversation_id}")
def remove_conversation(conversation_id: str):
    """
    Permanently delete a conversation and all associated data,
    including generated Word documents.
    """

    try:

        result = delete_conversation(
            conversation_id
        )

        return result

    except ValueError as exc:

        raise HTTPException(
            status_code=404,
            detail=str(exc)
        )

    except Exception:

        logger.exception(
            "Conversation deletion failed."
        )

        raise HTTPException(
            status_code=500,
            detail="Could not delete the conversation."
        )


# =========================================================
# LATEST DRAFT ENDPOINT
# =========================================================

@app.get("/conversations/{conversation_id}/draft")
def retrieve_draft(conversation_id: str):
    """
    Retrieve the latest saved document draft.
    """

    try:

        draft = get_latest_draft(
            conversation_id
        )

        if draft is None:

            raise HTTPException(
                status_code=404,
                detail="No saved draft found for this conversation."
            )

        return {
            "conversation_id": conversation_id,
            "draft": draft
        }

    except ValueError as exc:

        raise HTTPException(
            status_code=400,
            detail=str(exc)
        )


# =========================================================
# CHAT ENDPOINT
# =========================================================

@app.post("/chat")
def chat(payload: ChatRequest):
    """
    Process a chat message.
    """

    try:

        result = chat_with_agent(
            payload.message,
            payload.conversation_id
        )

        return result

    except ValueError as exc:

        raise HTTPException(
            status_code=422,
            detail=str(exc)
        )

    except Exception:

        logger.exception(
            "Chat processing failed."
        )

        raise HTTPException(
            status_code=500,
            detail=(
                "The AI could not process your message. "
                "Please check the server logs and retry."
            )
        )


# =========================================================
# DOCUMENT GENERATION ENDPOINT
# =========================================================

@app.post("/generate-document")
def generate_document(payload: GenerateDocumentRequest):
    """
    Generate a Word document from the latest saved draft.
    """

    try:

        result = generate_document_from_conversation(
            payload.conversation_id
        )

        return result

    except ValueError as exc:

        raise HTTPException(
            status_code=422,
            detail=str(exc)
        )

    except Exception:

        logger.exception(
            "Document generation failed."
        )

        raise HTTPException(
            status_code=500,
            detail=(
                "Document generation failed. "
                "Please check the server logs."
            )
        )


# =========================================================
# DOCUMENT VERSION HISTORY
# =========================================================

@app.get("/conversations/{conversation_id}/documents")
def document_versions(conversation_id: str):
    """
    Retrieve all generated document versions.
    """

    try:

        versions = get_document_versions(
            conversation_id
        )

        return {
            "conversation_id": conversation_id,
            "documents": versions
        }

    except ValueError as exc:

        raise HTTPException(
            status_code=400,
            detail=str(exc)
        )


# =========================================================
# DOCUMENT DOWNLOAD
# =========================================================

@app.get("/documents/{document_id}")
def download_document(document_id: str):
    """
    Download a previously generated Word document.
    """

    if not re.fullmatch(
        r"[0-9a-fA-F-]{36}",
        document_id
    ):

        raise HTTPException(
            status_code=400,
            detail="Invalid document identifier"
        )

    record = get_document_record(
        document_id
    )

    if record is None:

        raise HTTPException(
            status_code=404,
            detail="Document not found"
        )

    path = OUTPUT_DIR / f"{document_id}.docx"

    if (
        path.resolve().parent != OUTPUT_DIR.resolve()
        or not path.is_file()
    ):

        raise HTTPException(
            status_code=404,
            detail="Document file not found"
        )

    return FileResponse(
        path,
        media_type=(
            "application/vnd.openxmlformats-officedocument."
            "wordprocessingml.document"
        ),
        filename=path.name
    )
