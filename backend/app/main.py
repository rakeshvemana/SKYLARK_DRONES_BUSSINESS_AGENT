from __future__ import annotations

import os
import uuid

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.config import settings
from app.services import analytics
from app.services.agent import chat as agent_chat

app = FastAPI(title="Skylark Drones BI Agent", version="1.0.0")

origins = ["*"] if settings.ALLOWED_ORIGINS.strip() == "*" else [
    o.strip() for o in settings.ALLOWED_ORIGINS.split(",") if o.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ChatRequest(BaseModel):
    message: str
    session_id: str | None = None


class ChatResponse(BaseModel):
    session_id: str
    reply: str
    tool_calls: list


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "monday_configured": settings.is_monday_configured(),
        "llm_configured": settings.is_llm_configured(),
    }


@app.post("/api/chat", response_model=ChatResponse)
def chat(req: ChatRequest):
    if not settings.is_monday_configured():
        raise HTTPException(
            status_code=503,
            detail="monday.com is not configured on the server yet (missing MONDAY_API_TOKEN / board IDs).",
        )
    if not settings.is_llm_configured():
        raise HTTPException(
            status_code=503,
            detail="The LLM is not configured on the server yet (missing GROQ_API_KEY).",
        )
    if not req.message or not req.message.strip():
        raise HTTPException(status_code=400, detail="message must not be empty.")

    session_id = req.session_id or str(uuid.uuid4())
    try:
        result = agent_chat(session_id, req.message.strip())
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"Agent error: {exc}") from exc

    return ChatResponse(session_id=session_id, reply=result["reply"], tool_calls=result["tool_calls"])


@app.get("/api/data-quality")
def data_quality():
    if not settings.is_monday_configured():
        raise HTTPException(status_code=503, detail="monday.com is not configured on the server yet.")
    try:
        return analytics.data_quality_overview()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)) from exc


# --- static frontend ------------------------------------------------------
# backend/app/main.py -> project_root/static, independent of the process's cwd.
static_dir = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", "static"))
app.mount("/assets", StaticFiles(directory=static_dir), name="assets")


@app.get("/")
def index():
    return FileResponse(os.path.join(static_dir, "index.html"))
