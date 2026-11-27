"""OpenAI-compatible HTTP API on localhost. Streaming is sent after the full answer is ready."""

from __future__ import annotations

import json
import logging
import time
import uuid
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import asynccontextmanager
from typing import Any, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict

from .config import Settings
from .prompt import UnsupportedMessageError, build_prompt, message_text
from .studio import StudioError
from .worker import StudioWorker

log = logging.getLogger("studio_bridge.server")

MODEL_ID = "aistudio-web"


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="allow")
    role: str
    content: Any = None


class ChatCompletionRequest(BaseModel):
    model_config = ConfigDict(extra="allow")
    model: str = MODEL_ID
    messages: list[ChatMessage]
    stream: bool = False


def _error(status: int, message: str, err_type: str, code: Optional[str] = None) -> JSONResponse:
    body = {"error": {"message": message, "type": err_type, "param": None, "code": code}}
    return JSONResponse(body, status_code=status)


def _sse_events(completion_id: str, created: int, model: str, answer: str):
    """Server-sent events in the OpenAI chat.completion.chunk format."""

    def event(delta: dict, finish_reason: Optional[str]) -> str:
        chunk = {
            "id": completion_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
        }
        return f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"

    yield event({"role": "assistant", "content": answer}, None)
    yield event({}, "stop")
    yield "data: [DONE]\n\n"


def create_app(settings: Settings) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        worker = StudioWorker(settings)
        worker.start()
        app.state.worker = worker
        log.info("Bridge listening on http://%s:%d/v1", settings.host, settings.port)
        yield
        worker.stop()

    app = FastAPI(title="AI Studio Bridge", lifespan=lifespan)

    @app.get("/health")
    def health(request: Request) -> dict:
        worker: StudioWorker = request.app.state.worker
        return {"status": worker.status, "last_error": worker.last_error}

    @app.get("/v1/models")
    def list_models() -> dict:
        return {
            "object": "list",
            "data": [{"id": MODEL_ID, "object": "model", "created": 0, "owned_by": "local"}],
        }

    @app.post("/v1/chat/completions", response_model=None)
    def chat_completions(body: ChatCompletionRequest, request: Request):
        try:
            pairs = [(m.role, message_text(m.content)) for m in body.messages]
            prompt = build_prompt(pairs)
        except UnsupportedMessageError as exc:
            return _error(400, str(exc), "invalid_request_error")

        worker: StudioWorker = request.app.state.worker
        future = worker.submit(prompt)
        log.info("Request queued (%d characters).", len(prompt))  # never log prompt text
        max_wait = settings.login_timeout_s + settings.response_timeout_s
        try:
            answer = future.result(timeout=max_wait)
        except FutureTimeout:
            future.cancel()
            log.error("Request failed: timed out waiting for AI Studio.")
            return _error(504, "Timed out waiting for AI Studio.", "timeout_error", "timeout")
        except StudioError as exc:
            log.error("Request failed: %s", exc)
            if "rate limit" in str(exc).lower():
                return _error(429, str(exc), "rate_limit_error", "rate_limit_exceeded")
            return _error(502, str(exc), "upstream_error", "aistudio_error")
        except Exception:  # noqa: BLE001 - keep internals out of the response body
            log.exception("Unexpected error while processing a prompt.")
            return _error(500, "Bridge failed to process the request. See the bridge log.", "server_error")

        log.info("Answer returned (%d characters).", len(answer))
        completion_id = f"chatcmpl-{uuid.uuid4().hex}"
        created = int(time.time())
        if body.stream:
            # AI Studio answers only when finished, so the whole answer is sent as one
            # streamed chunk, followed by the stop chunk and [DONE].
            return StreamingResponse(
                _sse_events(completion_id, created, body.model, answer),
                media_type="text/event-stream",
            )
        return {
            "id": completion_id,
            "object": "chat.completion",
            "created": created,
            "model": body.model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": answer},
                    "finish_reason": "stop",
                }
            ],
            # AI Studio does not report token counts through the browser.
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        }

    return app
