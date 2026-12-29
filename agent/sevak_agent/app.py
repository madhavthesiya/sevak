"""The HTTP side: who may call, what goes in and out, and how problems look."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, StringConstraints
from pydantic.alias_generators import to_camel

from sevak_agent.chat import DEFAULT, ChatProblem, ChatService, Setup
from sevak_agent.config import Settings
from sevak_agent.model import Model, from_settings
from sevak_agent.sevak import SevakApi, SevakError, SevakUnreachable
from sevak_agent.store import Store

bearer = HTTPBearer(auto_error=False)


class ChatRequest(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, extra="forbid")

    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    conversation_id: UUID | None = None


def login_token(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> str:
    if credentials is None:
        raise ChatProblem(401, "login-required", "Please log in to use the support chat.")
    return credentials.credentials


Token = Annotated[str, Depends(login_token)]


def create_app(
    settings: Settings | None = None,
    model: Model | None = None,
    sevak_transport: httpx.BaseTransport | None = None,
    setup: Setup = DEFAULT,
) -> FastAPI:
    """Tests pass their own settings, a scripted model and a transport that can fail on purpose."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    settings = settings or Settings.from_environment()
    store = Store(settings.database_url)
    sevak = SevakApi(settings.sevak_api_url, settings.agent_secret, sevak_transport)
    chat = ChatService(settings, store, sevak, model or from_settings(settings), setup)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        store.close()

    app = FastAPI(title="SEVAK support agent", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.allowed_origins),
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type"],
        max_age=3600,
    )

    # Plain functions, not async ones: FastAPI runs them in threads, so waiting for the AI blocks nobody else.

    @app.get("/health")
    def health() -> JSONResponse:
        up = store.is_up()
        return JSONResponse({"status": "UP" if up else "DOWN"}, 200 if up else 503)

    @app.post("/chat")
    def send(body: ChatRequest, token: Token) -> dict:
        return chat.send(token, body.conversation_id, body.message)

    @app.get("/conversations/{conversation_id}")
    def read(conversation_id: UUID, token: Token) -> dict:
        return chat.read(token, conversation_id)

    @app.post("/actions/{action_id}/confirm")
    def confirm(action_id: UUID, token: Token) -> dict:
        return chat.confirm(token, action_id)

    @app.post("/actions/{action_id}/dismiss")
    def dismiss(action_id: UUID, token: Token) -> dict:
        return chat.dismiss(token, action_id)

    # The same shape of error as the SEVAK API, so the web app handles both alike.

    @app.exception_handler(ChatProblem)
    def chat_problem(_: Request, problem: ChatProblem) -> JSONResponse:
        return _problem(problem.status, problem.kind, problem.detail)

    @app.exception_handler(SevakError)
    def sevak_refused(_: Request, error: SevakError) -> JSONResponse:
        if error.status == 401:
            return _problem(401, "login-required", "Your login has expired. Please log in again.")
        return _problem(502, "sevak-refused", "SEVAK couldn't answer that. Please try again.")

    @app.exception_handler(SevakUnreachable)
    def sevak_unreachable(_: Request, error: SevakUnreachable) -> JSONResponse:
        return _problem(503, "sevak-unreachable", "SEVAK isn't answering right now. Please try again shortly.")

    @app.exception_handler(RequestValidationError)
    def invalid(_: Request, error: RequestValidationError) -> JSONResponse:
        return _problem(400, "validation-error", "Write a message of up to 1,000 characters.")

    return app


def _problem(status: int, kind: str, detail: str) -> JSONResponse:
    body = {"type": f"urn:sevak:error:{kind}", "status": status, "detail": detail}
    return JSONResponse(body, status, media_type="application/problem+json")
