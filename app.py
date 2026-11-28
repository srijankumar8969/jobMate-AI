from pathlib import Path
from io import BytesIO
from contextlib import asynccontextmanager
import logging

import uvicorn
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from backend import (
    resume_career_agent,
    run_career_agent,
    verify_database_connection,
)

# NOTE: nest_asyncio was removed. It monkey-patches asyncio.run and breaks
# Vercel's runtime (uvicorn calls asyncio.run(..., loop_factory=...)).
# The agent endpoints below are plain `def`, so FastAPI runs them in a worker
# thread where backend's asyncio.run(...) works without patching.

logger = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parent


@asynccontextmanager
async def lifespan(_app: FastAPI):
    logger.info("Application startup: checking PostgreSQL connection.")
    verify_database_connection()
    yield


#initialize the app the description is required for documentation
app = FastAPI(
    title="JobMate AI",
    description=(
        "LangGraph Multi-Agent Career/Job Application Assistant with "
        "job-search, resume-matcher, cover-letter, and formatter agents, "
        "a Supervisor, input Guardrails, Human-in-the-Loop review, and a "
        "FastAPI frontend."
    ),
    version="2.0.0",
    lifespan=lifespan,
)

app.mount(
    "/static",
    StaticFiles(directory=str(BASE_DIR / "static")),
    name="static",
)
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

#schema for request 
class ApplicationRequest(BaseModel): #basemodel is used to define the structure of the request data for the application endpoint
    message: str
    resume_text: str = ""
    job_description: str = ""
    thread_id: str | None = None

#schema for approval request
class ApprovalRequest(BaseModel):
    thread_id: str = Field(min_length=1)
    approved: bool
    feedback: str = ""


@app.post("/api/resume/extract")
async def extract_resume(file: UploadFile = File(...)):
    filename = (file.filename or "").lower()
    extension = Path(filename).suffix
    if extension not in {".txt", ".pdf", ".docx"}:
        raise HTTPException(
            status_code=400,
            detail="Upload a PDF, DOCX, or TXT resume.",
        )

    content = await file.read(5 * 1024 * 1024 + 1)
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Resume file must be 5 MB or smaller.")

    try:
        if extension == ".txt":
            resume_text = content.decode("utf-8-sig")
        elif extension == ".pdf":
            from pypdf import PdfReader

            reader = PdfReader(BytesIO(content))
            if reader.is_encrypted:
                raise ValueError("Password-protected PDFs are not supported.")
            resume_text = "\n".join(page.extract_text() or "" for page in reader.pages)
        else:
            from docx import Document

            document = Document(BytesIO(content))
            resume_text = "\n".join(paragraph.text for paragraph in document.paragraphs)
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Could not read this resume file: {exc}",
        ) from exc
    finally:
        await file.close()

    resume_text = resume_text.strip()
    if not resume_text:
        raise HTTPException(
            status_code=400,
            detail="No readable text was found. For scanned PDFs, paste the resume text instead.",
        )
    return {"resume_text": resume_text, "filename": file.filename}


@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={},
    )


@app.post("/api/apply")
def apply(request_data: ApplicationRequest):
    try:
        user_message = request_data.message.strip()
        if not user_message:
            return JSONResponse(
                status_code=400,
                content={
                    "success": False,
                    "error": "Message cannot be empty.",
                },
            )

        result = run_career_agent(
            user_input=user_message,
            resume_text=request_data.resume_text,
            job_description=request_data.job_description,
            thread_id=request_data.thread_id,
        )
        return JSONResponse(
            content={
                "success": True,
                **result,
            }
        )
    except Exception:
        logger.exception("Application workflow failed")
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "error": "We couldn't complete your request. Please try again.",
            },
        )


@app.post("/api/apply/approve")
def approve_application(request_data: ApprovalRequest):
    try:
        if not request_data.approved and not request_data.feedback.strip():
            return JSONResponse(
                status_code=400,
                content={
                    "success": False,
                    "error": "Please provide revision feedback when rejecting the draft.",
                },
            )

        result = resume_career_agent(
            thread_id=request_data.thread_id,
            approved=request_data.approved,
            feedback=request_data.feedback,
        )
        return JSONResponse(
            content={
                "success": True,
                **result,
            }
        )
    except Exception:
        logger.exception("Application approval workflow failed")
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "error": "We couldn't update your application. Please try again.",
            },
        )


@app.get("/health")
async def health_check():
    return {
        "status": "ok",
        "message": "JobMate AI API is running",
        "features": [
            "supervisor_agent",
            "input_guardrail",
            "job_search_agent",
            "resume_matcher_agent",
            "cover_letter_agent",
            "formatter_agent",
            "human_in_the_loop",
        ],
    }


@app.get("/favicon.ico")
async def favicon():
    return JSONResponse(content={})


if __name__ == "__main__":
    uvicorn.run(
        "app:app",
        host="127.0.0.1",
        port=8000,
        reload=True,
    )
