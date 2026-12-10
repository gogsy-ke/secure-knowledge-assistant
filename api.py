"""POST /ask: the question-answering API in front of the agent.

  python3 api.py     -> http://127.0.0.1:8001  (API_HOST / API_PORT to change)

  curl -s http://127.0.0.1:8001/ask -H "X-API-Key: $HR_KEY" \
       -H "Content-Type: application/json" -d '{"question": "How many days of annual leave do employees get?"}'

Same key store (auth.verify), same KnowledgeService and same audit log as the MCP server.
"""
from __future__ import annotations

import os
import time
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

import audit
from agent import MAX_QUESTION_CHARS, LLMUnavailable, ask, service
from auth import verify

UNAUTHORIZED = {"error": "unauthorized"}  # one body for missing, wrong and revoked keys
PUBLIC_PATHS = {"/health"}


@asynccontextmanager
async def lifespan(app):
    service.warm_up()  # load models before the first request, not during it
    yield


# No /docs or /openapi.json: behind the key check they would only return 401 anyway.
app = FastAPI(title="Secure Knowledge Assistant", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)


class AskRequest(BaseModel):
    question: str = Field(max_length=MAX_QUESTION_CHARS)


class Citation(BaseModel):
    doc_id: str
    doc_title: str
    section: str
    section_id: str
    version: str


class AskResponse(BaseModel):
    status: Literal["answered", "not_found"]
    answer: str
    citations: list[Citation]


@app.middleware("http")
async def require_api_key(request: Request, call_next):
    """Authenticate before anything else runs, including body parsing and validation.

    Done as middleware rather than a FastAPI dependency: FastAPI parses the JSON body before
    dependencies run, so a request with no key and a malformed body would get a 422 that
    reveals the endpoint's schema instead of a 401.
    """
    if request.url.path in PUBLIC_PATHS:
        return await call_next(request)
    start = time.perf_counter()
    principal = verify(request.headers.get("x-api-key"))
    if principal is None:
        tool = "ask" if request.url.path == "/ask" else f"http {request.method} {request.url.path}"
        audit.record(tool, None, None, "unauthorized", 0, (time.perf_counter() - start) * 1000)
        return JSONResponse(UNAUTHORIZED, status_code=401)
    request.state.principal = principal  # set only here, from the key record
    return await call_next(request)


@app.post("/ask", response_model=AskResponse)
def ask_endpoint(body: AskRequest, request: Request):
    # A sync endpoint: FastAPI runs it in a worker thread, so the several LLM calls of one
    # question do not block other requests.
    principal = request.state.principal
    start = time.perf_counter()
    outcome, n = "error", 0
    try:
        result = ask(principal, body.question)
        outcome = "ok" if result["status"] == "answered" else "not_found"
        n = len(result["citations"])
        return result
    except LLMUnavailable:
        raise HTTPException(status_code=503, detail="service temporarily unavailable") from None
    finally:
        # Question and counts only: never the answer or any passage text.
        audit.record("ask", principal, body.question, outcome, n, (time.perf_counter() - start) * 1000)


@app.get("/health")
def health():
    return {"status": "ok"}  # no auth, no data: for load balancers and uptime checks


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=os.environ.get("API_HOST", "127.0.0.1"), port=int(os.environ.get("API_PORT", "8001")),
                log_level="warning")
