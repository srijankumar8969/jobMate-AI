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
    Search --> MCPClient[job_mcp_client.py]
    MCPClient -->|Local: MCP tools over stdio<br/>Vercel: direct in-process call| MCPServer[custom_job_mcp_server.py]
    MCPServer -->|HTTPS| Remotive[Remotive API]
    MCPServer -->|HTTPS| RemoteOK[Remote OK API]
    MCPServer -->|Optional, RapidAPI key| JSearch[JSearch API /search-v2]
    MCPServer -->|Optional, app ID + key| Adzuna[Adzuna API]
```

### Main components

- **Web UI** — `templates/index.html`, `static/style.css`, and `static/script.js` render the form, upload resumes, display returned job postings as cards with application links, send requests, and submit draft approvals.
- **HTTP API** — `app.py` serves the page and exposes resume extraction, application, approval, and health endpoints.
- **Workflow** — `backend.py` defines the shared `CareerState` and LangGraph nodes. The supervisor selects work; specialist agents search jobs, compare a resume, and draft a cover letter; the formatter creates a draft for human review; and the final agent produces the reviewed response.
- **Job-search integration** — `job_mcp_client.py` calls the `search_jobs` tool in `custom_job_mcp_server.py`. Locally it starts that file as an MCP server over stdio; on Vercel it calls the same function in-process, because serverless functions can't reliably spawn a subprocess. The tool queries all enabled providers in parallel: Remotive and Remote OK always, JSearch when `JSEARCH_API_KEY` is set, and Adzuna when `ADZUNA_APP_ID` and `ADZUNA_APP_KEY` are set. It then merges, deduplicates, and interleaves the results. If one provider fails, the others still return results, and the failure is recorded in `source_errors`. The workflow requests up to 20 results; the tool supports up to 50.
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

Create a `.env` file in the project directory:

```dotenv
# Required
GROQ_API_KEY=your_groq_api_key
DATABASE_URL=postgresql://username:password@host:5432/database

# Optional: JSearch (RapidAPI, endpoint /search-v2)
JSEARCH_API_KEY=your_rapidapi_key
JSEARCH_COUNTRY=in

# Optional: Adzuna (https://developer.adzuna.com)
ADZUNA_APP_ID=your_adzuna_app_id      # the short 8-character value
ADZUNA_APP_KEY=your_adzuna_app_key    # the long 32-character value
ADZUNA_COUNTRY=in

# Optional: LangSmith tracing
LANGSMITH_TRACING=true
LANGSMITH_API_KEY=your_langsmith_key
LANGSMITH_ENDPOINT=https://api.smith.langchain.com
LANGSMITH_PROJECT=jobmate-ai

# Optional: force how job search is called (default: stdio locally, inprocess on Vercel)
# JOB_SEARCH_TRANSPORT=stdio
```

| Variable | Required | Notes |
|---|---|---|
| `GROQ_API_KEY` | Yes | The app fails to start without it. |
| `DATABASE_URL` | Yes | Use the database's **external** URL. `sslmode=require` is added if missing. |
| `JSEARCH_API_KEY` | No | Without it, JSearch is skipped. |
| `JSEARCH_COUNTRY` | No | Lowercase ISO country code. Default: `us`. |
| `ADZUNA_APP_ID` / `ADZUNA_APP_KEY` | No | Adzuna is skipped unless both are set. Mixing up the two values returns `401 AUTH_FAIL`. |
| `ADZUNA_COUNTRY` | No | Adzuna only searches within this country, so set it to where your users search (`in`, `us`, `gb`, …). Default: `us`. |
| `JOB_SEARCH_TRANSPORT` | No | `stdio` runs the MCP subprocess; `inprocess` calls the tool directly. |

Remotive and Remote OK need no credentials. Do not commit `.env` or share API keys; `.env` is already in `.gitignore`.

Start the development server:

```powershell
uvicorn app:app --reload --host 127.0.0.1 --port 8000
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). The MCP job-search server is launched automatically by the client when a job-search tool is needed; it does not need a separate terminal.

Run the tests (no network, database, or API keys needed; all external calls are mocked):

```powershell
python -m unittest test_functionality
```

## Deploying to Vercel

Vercel detects `app.py` and runs the FastAPI `app` as a Python serverless function.

1. Push the repository to GitHub and import it in Vercel. Vercel builds from the repository, so local changes take effect only after you push.
2. Under **Project → Settings → Environment Variables**, add every variable from your `.env`. `.env` is not committed, so Vercel never sees it.
3. Redeploy after changing environment variables. Existing deployments keep their old values.

Things to know:

- **The database must be reachable at startup.** `backend.py` connects to PostgreSQL when it loads. If the database is down, expired, or blocks the connection, every request fails with `500 FUNCTION_INVOCATION_FAILED`, and the logs show `psycopg.OperationalError`. Render's free PostgreSQL databases expire after 30 days, so replace the URL when that happens. If the database has an IP allowlist, allow `0.0.0.0/0`, because Vercel's IP addresses change.
- **Don't use `nest_asyncio`.** It patches `asyncio.run` and crashes Vercel's runtime with `run() got an unexpected keyword argument 'loop_factory'`. Instead, the agent endpoints are plain `def` functions: FastAPI runs them in a worker thread, where the backend can call `asyncio.run(...)`.
- **Job search runs in-process on Vercel.** Detection uses the `VERCEL` environment variable, so no extra setup is needed.
- **Debugging:** open **Deployments → latest → Logs** and reload the page. The Python traceback shows the failing line.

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
job_mcp_client.py         Groq client, MCP client, and in-process fallback for Vercel
custom_job_mcp_server.py  MCP job-search tools (Remotive, Remote OK, JSearch, Adzuna)
test_functionality.py     Unit tests (run with python -m unittest test_functionality)
templates/index.html      Web application markup
static/script.js          Browser interactions and API requests
static/style.css          Web application styles
requirements.txt          Python dependencies
Dockerfile                Container image configuration
```

## Notes

- PostgreSQL connectivity is required during application startup because the LangGraph checkpointer is initialized when `backend.py` loads.
- JSearch and Adzuna already filter by location, so their results skip the app's own location-text check. Otherwise, a listing for "Bengaluru" would be dropped from a "Bangalore" search. Remotive and Remote OK results are still filtered locally.
- JSearch's `/search-v2` can be slow, so it has a 45-second timeout. The other providers use 20 seconds.
- Resume matching and cover-letter generation require resume text. A supplied job description is used for more tailored analysis.
- Remote OK listings retain a source link for attribution. All enabled job-board results are normalized and deduplicated before the workflow summarizes them.
