# AI Document Assistant

An AI-powered conversational document assistant built using **Python, FastAPI, Streamlit, LangChain, Ollama, and SQLite**.

The application enables users to create documents using natural-language instructions, refine existing drafts through conversational interactions, maintain persistent conversation history, and generate downloadable Microsoft Word documents.

## Features

### 1. Conversational Document Creation
- Create documents using natural-language instructions.
- Generate complete document drafts.
- Modify existing documents through follow-up instructions.
- Preserve previously agreed requirements when revising documents.

### 2. Persistent Conversation Memory
- Store conversation messages using SQLite.
- Maintain separate conversations using conversation IDs.
- Generate and store conversation summaries.
- Retain recent conversation context for follow-up interactions.
- Reopen previous conversations after application restarts.

### 3. Document Draft Management
- Store the latest document draft in SQLite.
- Maintain draft revision information.
- Retrieve saved drafts when reopening conversations.
- Preview document content before generating a Word document.

### 4. On-Demand Word Document Generation
- Generate Microsoft Word documents from the latest saved draft.
- Avoid additional LLM calls during document generation.
- Create unique files for every generated document version.
- Preserve previous versions instead of overwriting them.
- Download previously generated documents.

### 5. Conversation and Document Management
- Create new conversations.
- Browse and reopen previous conversations.
- Delete conversations through a confirmation dialog.
- Delete associated conversation data and generated Word documents through the backend.

## Technology Stack

| Component | Technology |
|---|---|
| Programming Language | Python |
| Backend | FastAPI |
| Frontend | Streamlit |
| LLM Integration | LangChain |
| Local LLM | Ollama - Llama 3.2 |
| Database | SQLite |
| Database Integration | SQLAlchemy |
| Word Document Generation | python-docx |
| HTTP Communication | Requests |

## Project Structure

```text
ai-document-assistant/
│
├── app/
│   ├── __init__.py
│   ├── agent.py
│   └── main.py
│
├── generated/
├── ui.py
├── check_db.py
├── requirements.txt
├── test_inputs.json
├── README.md
└── .gitignore
```

The `generated/` directory and SQLite database files are maintained locally at runtime.

## Prerequisites

- Python 3.10 or later
- Git
- Ollama for local LLM execution

## Installation

Clone the repository:

```powershell
git clone https://github.com/YOUR_USERNAME/ai-document-assistant.git
cd ai-document-assistant
```

Create a virtual environment:

```powershell
python -m venv myenv
myenv\Scripts\activate
```

Install dependencies:

```powershell
pip install -r requirements.txt
```

## Ollama Setup

Install Ollama and download the Llama 3.2 model:

```powershell
ollama pull llama3.2
```

Ensure Ollama is running before starting the application.

## Running the Application

### Start the FastAPI Backend

```powershell
uvicorn app.main:app --reload
```

Access the interactive API documentation:

http://127.0.0.1:8000/docs

### Start the Streamlit Frontend

Open another terminal, activate the virtual environment, and run:

```powershell
myenv\Scripts\activate
streamlit run ui.py
```

Open the local URL displayed in the terminal, usually:

http://localhost:8501

## Application Workflow

1. Start a new conversation from the Streamlit interface.
2. Describe the document you want to create.
3. The AI generates a document draft.
4. Review the draft in the document preview.
5. Request modifications using natural-language instructions.
6. The updated draft is saved in SQLite.
7. Generate a Word document when the draft is ready.
8. Download the generated document.
9. Reopen previous conversations and access their document versions.

## API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| GET | `/health` | Check API status |
| POST | `/conversations` | Create a new conversation |
| GET | `/conversations` | Retrieve conversation list |
| GET | `/conversations/{conversation_id}` | Retrieve conversation history and latest draft |
| DELETE | `/conversations/{conversation_id}` | Delete a conversation and associated data |
| GET | `/conversations/{conversation_id}/draft` | Retrieve the latest saved draft |
| POST | `/chat` | Process messages and document modification requests |
| POST | `/generate-document` | Generate a Word document from the saved draft |
| GET | `/conversations/{conversation_id}/documents` | Retrieve document version history |
| GET | `/documents/{document_id}` | Download a generated Word document |

## Example Usage

**Initial document request:**

```json
{
  "message": "Create a three-day travel itinerary for Goa, including sightseeing, local markets and water sports.",
  "conversation_id": "paste-a-valid-uuid-here"
}
```

**Follow-up modification:**

```json
{
  "message": "Move the water sports and local market activities to Day 3.",
  "conversation_id": "paste-the-same-uuid-here"
}
```

Use the same conversation ID to continue an existing conversation. The application manages conversation IDs automatically through the Streamlit interface.

## Data Persistence

The application uses SQLite to persist:

- Conversation messages
- Conversation summaries
- Latest document drafts
- Document metadata and version information

Generated Word documents are stored in the local `generated/` directory.

Each generated document version is stored separately, allowing users to access earlier versions without overwriting them.

## Security Considerations

This project is intended for learning and development purposes.

Before production deployment, additional safeguards should be implemented, including:

- Authentication and authorization
- Rate limiting
- Secure configuration and secret management
- Stronger access controls for conversations and generated documents
- Appropriate database and file access protection

## Future Enhancements

- More reliable validation of requested document modifications.
- Improved LLM error handling and recovery.
- Support for additional document formats.
- Custom document templates.
- User authentication and authorization.
- Cloud deployment and scalable storage.