"""Tiny OpenAI-compatible mock LLM for gateway load tests. Returns a fixed
response after a fixed artificial delay. Also implements a minimal Anthropic
/v1/messages variant so Claude-flavoured clients can hit it too.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from typing import Any, AsyncIterator

from fastapi import FastAPI
from fastapi.responses import StreamingResponse, JSONResponse
from pydantic import BaseModel

FIXED_DELAY_MS = int(os.environ.get("FIXED_DELAY_MS", "20"))
FIXED_REPLY = "ok."

app = FastAPI(title="mock-llm", version="0.1.0")


class ChatMessage(BaseModel):
    role: str
    content: Any = ""


class ChatCompletionReq(BaseModel):
    model: str = "mock-small"
    messages: list[ChatMessage] = []
    stream: bool = False
    max_tokens: int | None = None


@app.get("/v1/models")
def models() -> dict:
    return {"object": "list", "data": [{"id": "mock-small"}, {"id": "mock-large"}]}


async def _sleep() -> None:
    await asyncio.sleep(FIXED_DELAY_MS / 1000.0)


def _usage() -> dict:
    return {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13}


@app.post("/v1/chat/completions")
async def chat_completions(req: ChatCompletionReq):
    await _sleep()
    rid = f"chatcmpl-{uuid.uuid4().hex[:8]}"
    created = int(time.time())
    if not req.stream:
        return {
            "id": rid, "object": "chat.completion", "created": created, "model": req.model,
            "choices": [{
                "index": 0, "message": {"role": "assistant", "content": FIXED_REPLY},
                "finish_reason": "stop",
            }],
            "usage": _usage(),
        }

    async def gen() -> AsyncIterator[bytes]:
        head = {"id": rid, "object": "chat.completion.chunk", "created": created, "model": req.model,
                "choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}, "finish_reason": None}]}
        yield f"data: {json.dumps(head)}\n\n".encode()
        chunk = {"id": rid, "object": "chat.completion.chunk", "created": created, "model": req.model,
                 "choices": [{"index": 0, "delta": {"content": FIXED_REPLY}, "finish_reason": None}]}
        yield f"data: {json.dumps(chunk)}\n\n".encode()
        tail = {"id": rid, "object": "chat.completion.chunk", "created": created, "model": req.model,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
        yield f"data: {json.dumps(tail)}\n\n".encode()
        yield b"data: [DONE]\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream")


class AnthropicReq(BaseModel):
    model: str = "mock-small"
    messages: list[ChatMessage] = []
    max_tokens: int = 50
    stream: bool = False


@app.post("/v1/messages")
async def anthropic_messages(req: AnthropicReq):
    await _sleep()
    rid = f"msg_{uuid.uuid4().hex[:12]}"
    if not req.stream:
        return {
            "id": rid, "type": "message", "role": "assistant", "model": req.model,
            "content": [{"type": "text", "text": FIXED_REPLY}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 10, "output_tokens": 3},
        }

    async def gen() -> AsyncIterator[bytes]:
        yield b'event: message_start\ndata: {"type":"message_start","message":{"id":"' + rid.encode() + b'","type":"message","role":"assistant","content":[],"model":"mock","usage":{"input_tokens":10}}}\n\n'
        yield b'event: content_block_start\ndata: {"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}}\n\n'
        yield f'event: content_block_delta\ndata: {{"type":"content_block_delta","index":0,"delta":{{"type":"text_delta","text":"{FIXED_REPLY}"}}}}\n\n'.encode()
        yield b'event: content_block_stop\ndata: {"type":"content_block_stop","index":0}\n\n'
        yield b'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":3}}\n\n'
        yield b'event: message_stop\ndata: {"type":"message_stop"}\n\n'

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True, "delay_ms": FIXED_DELAY_MS}
