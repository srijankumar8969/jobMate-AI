# JobMate AI

JobMate AI is a web application that helps users search for jobs and prepare tailored application materials. It combines a FastAPI backend, a LangGraph multi-agent workflow, Groq-hosted language models, PostgreSQL workflow checkpoints, and an MCP job-search service.

## Architecture

```mermaid
flowchart TD
    Browser[Browser UI<br/>HTML, CSS, JavaScript] -->|HTTP and JSON| API[FastAPI<br/>app.py]
    API -->|Start or resume workflow| Graph[LangGraph<br/>backend.py]
    Graph --> Supervisor[Supervisor and input guardrail]
    Supervisor -->|Selected agents, in order| Search[Job-search agent]
    Search --> Match[Resume-matcher agent]
    Search --> Letter[Cover-letter agent]
    Search --> Format[Formatter agent]
    Match --> Letter
    Match --> Format
    Letter --> Format
    Format --> Approval[Human approval interrupt]
    Approval --> Final[Final-response agent]
    Graph -->|LLM requests| Groq[Groq API]
    Graph -->|Persist thread state| Postgres[(PostgreSQL)]
    Search -->|MCP tools over stdio| MCPClient[job_mcp_client.py]
    MCPClient --> MCPServer[custom_job_mcp_server.py]
    MCPServer -->|HTTPS| Remotive[Remotive API]
    MCPServer -->|HTTPS| RemoteOK[Remote OK API]
    MCPServer -->|Optional HTTPS, API key| JSearch[JSearch API]
```

### Main components

- **Web UI** — `templates/index.html`, `static/style.css`, and `static/script.js` render the form, upload resumes, display returned job postings as cards with application links, send requests, and submit draft approvals.
- **HTTP API** — `app.py` serves the page and exposes resume extraction, application, approval, and health endpoints.
- **Workflow** — `backend.py` defines the shared `CareerState` and LangGraph nodes. The supervisor selects work; specialist agents search jobs, compare a resume, and draft a cover letter; the formatter creates a draft for human review; and the final agent produces the reviewed response.
- **Job-search integration** — `job_mcp_client.py` starts and calls the MCP server in `custom_job_mcp_server.py`. The server merges and deduplicates listings from Remotive and Remote OK. JSearch is queried when its API key is configured. The workflow requests up to 20 results; the MCP tool supports up to 50. Results depend on provider availability, query matching, credentials, and each provider's coverage.
- **External services** — Groq provides model completions, and PostgreSQL stores LangGraph checkpoints. A thread ID connects a draft to its later approval or revision.

### Typical request flow

1. The browser optionally uploads a PDF, DOCX, or TXT resume. The API extracts text and returns it to the form; scanned PDFs without extractable text are not OCR-processed.
2. The browser posts the request, resume text, and optional job description to `POST /api/apply`.
3. The supervisor checks the request and routes the workflow through the selected agents.
4. The formatter creates a draft. LangGraph pauses at the human-approval step and saves the thread state in PostgreSQL.
5. The user approves or requests revisions through `POST /api/apply/approve`. The workflow resumes from the saved checkpoint and returns the final response.

## Requirements

- Python 3.10 or newer
- A Groq API key
- A PostgreSQL database accessible to the application
- Internet access for Groq and job-board API requests

## Setup (Windows PowerShell)

Run these commands from the project directory:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Create a `.env` file in the project directory and set the required configuration:

```dotenv
GROQ_API_KEY=your_groq_api_key
DATABASE_URL=postgresql://username:password@host:5432/database
```

JSearch (RapidAPI, `/search-v2`) and Adzuna can be enabled with these settings:

```dotenv
JSEARCH_API_KEY=your_rapidapi_key
JSEARCH_COUNTRY=in
# Adzuna: App ID is the short (8-char) value, App Key is the long (32-char) one
ADZUNA_APP_ID=your_adzuna_app_id
ADZUNA_APP_KEY=your_adzuna_app_key
ADZUNA_COUNTRY=in
```

Remotive and Remote OK are queried without credentials. JSearch and Adzuna are each skipped unless their credentials are configured. Adzuna only searches within `ADZUNA_COUNTRY`, so set it to the country your users search in. Keep keys in `.env` and do not commit them.

On Vercel (or when `JOB_SEARCH_TRANSPORT=inprocess`), the job-search tools are called in-process instead of starting the MCP server as a stdio subprocess, because serverless functions can't reliably spawn one. Set `JOB_SEARCH_TRANSPORT=stdio` to force the MCP subprocess.

Do not commit `.env` or share API keys. The application adds `sslmode=require` to `DATABASE_URL` if it is not already specified.

Start the development server:

```powershell
uvicorn app:app --reload --host 127.0.0.1 --port 8000
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). The MCP job-search server is launched automatically by the client when a job-search tool is needed; it does not need a separate terminal.

## API

### `POST /api/resume/extract`

Accepts a multipart form field named `file`. Supported extensions are `.pdf`, `.docx`, and `.txt`; the maximum file size is 5 MB. Returns the extracted text and filename.

### `POST /api/apply`

Starts an application workflow. `thread_id` is optional; if omitted, the server creates one.

```json
{
  "message": "Find data science roles in Bengaluru",
  "resume_text": "Optional extracted or pasted resume text",
  "job_description": "Optional job description",
  "thread_id": null
}
```

The response includes the thread ID, workflow result, selected agents, and whether approval is required. When job search is selected, `job_listings` contains the structured postings used by the UI, including each posting's title, company, location, and application URL where available. Provider names and provider errors are kept in backend workflow state and logs rather than included in the user-facing response.

### `POST /api/apply/approve`

Resumes a draft's workflow. Revisions require non-empty feedback.

```json
{
  "thread_id": "thread-id-from-the-application-response",
  "approved": false,
  "feedback": "Emphasize my Python and analytics experience."
}
```

### `GET /health`

Returns the API status and a list of workflow features.

## Project files

```text
app.py                    FastAPI routes and resume extraction
backend.py                LangGraph state, agents, routing, and checkpoints
job_mcp_client.py         Groq client and MCP client configuration
custom_job_mcp_server.py  MCP tools backed by the Remotive API
templates/index.html      Web application markup
static/script.js          Browser interactions and API requests
static/style.css          Web application styles
requirements.txt          Python dependencies
Dockerfile                Container image configuration
```

## Notes

- PostgreSQL connectivity is required during application startup because the LangGraph checkpointer is initialized when `backend.py` loads.
- Resume matching and cover-letter generation require resume text. A supplied job description is used for more tailored analysis.
- Remote OK listings retain a source link for attribution. All enabled job-board results are normalized and deduplicated before the workflow summarizes them.
