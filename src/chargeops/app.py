"""Web app: chat page, JSON API, health check and Prometheus metrics."""

import os
import secrets
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Response
from fastapi.responses import HTMLResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from chargeops.agent import ChargeAgent

PAGE = Path(__file__).with_name("page.html")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with ChargeAgent() as agent:
        app.state.agent = agent
        yield


def check_password(x_app_password: Annotated[str, Header()] = "") -> None:
    """If APP_PASSWORD is set, require it, so strangers cannot use the LLM quota or approve."""
    expected = os.environ.get("APP_PASSWORD", "")
    if expected and not secrets.compare_digest(x_app_password.encode(), expected.encode()):
        raise HTTPException(401, "Wrong or missing password.")


app = FastAPI(title="ChargeOps Agent", lifespan=lifespan)
protected = [Depends(check_password)]


class Question(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    thread_id: str | None = Field(default=None, max_length=64)


class Decision(BaseModel):
    thread_id: str = Field(max_length=64)
    approved: bool


@app.post("/chat", dependencies=protected)
async def chat(body: Question) -> dict[str, Any]:
    thread_id = body.thread_id or uuid.uuid4().hex
    if await app.state.agent.pending(thread_id):
        raise HTTPException(409, "Approve or reject the waiting action first.")
    return {"thread_id": thread_id, **await app.state.agent.ask(body.message, thread_id)}


@app.post("/approve", dependencies=protected)
async def approve(body: Decision) -> dict[str, Any]:
    try:
        result = await app.state.agent.resume(body.approved, body.thread_id)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    return {"thread_id": body.thread_id, **result}


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/metrics", dependencies=protected)
async def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/", response_class=HTMLResponse)
async def page() -> str:
    return PAGE.read_text()
