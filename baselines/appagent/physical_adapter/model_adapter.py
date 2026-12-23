"""OpenAI-compatible multimodal model boundary for AppAgent prompts."""

from __future__ import annotations

import asyncio
import base64
import re
from typing import Sequence

import aiohttp
import cv2
import numpy as np


class AppAgentModelError(RuntimeError):
    pass


class OpenAICompatibleVisionModel:
    def __init__(
        self,
        base_url: str,
        model_id: str,
        api_key: str,
        max_tokens: int = 512,
        temperature: float = 0.0,
        timeout_seconds: float = 90.0,
        thinking_type: str | None = None,
        session: aiohttp.ClientSession | None = None,
    ):
        if thinking_type not in {None, "enabled", "disabled", "auto"}:
            raise ValueError("thinking_type must be enabled, disabled, auto, or None")
        self.base_url = base_url.rstrip("/")
        self.model_id = model_id
        self.api_key = api_key
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.timeout_seconds = timeout_seconds
        self.thinking_type = thinking_type
        self._session = session
        self._owns_session = session is None
        self.last_response_metadata: dict = {}

    @property
    def endpoint(self) -> str:
        if self.base_url.endswith("/chat/completions"):
            return self.base_url
        if re.search(r"/v\d+$", self.base_url):
            return f"{self.base_url}/chat/completions"
        return f"{self.base_url}/v1/chat/completions"

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self.timeout_seconds)
            )
            self._owns_session = True
        return self._session

    @staticmethod
    def _image_url(image: np.ndarray) -> str:
        ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 92])
        if not ok:
            raise AppAgentModelError("could not encode AppAgent observation")
        value = base64.b64encode(encoded.tobytes()).decode("ascii")
        return f"data:image/jpeg;base64,{value}"

    async def respond(self, prompt: str, images: Sequence[np.ndarray]) -> str:
        self.last_response_metadata = {}
        content: list[dict] = [{"type": "text", "text": prompt}]
        content.extend(
            {
                "type": "image_url",
                "image_url": {"url": self._image_url(image), "detail": "high"},
            }
            for image in images
        )
        payload = {
            "model": self.model_id,
            "messages": [{"role": "user", "content": content}],
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
        }
        if self.thinking_type is not None:
            payload["thinking"] = {"type": self.thinking_type}
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        session = await self._get_session()
        try:
            async with session.post(self.endpoint, json=payload, headers=headers) as response:
                body = await response.text()
                if response.status >= 400:
                    raise AppAgentModelError(
                        f"AppAgent model returned HTTP {response.status}: {body[:500]}"
                    )
                data = await response.json()
        except AppAgentModelError:
            raise
        except asyncio.TimeoutError as exc:
            raise AppAgentModelError(
                f"AppAgent model request timed out after {self.timeout_seconds:g} seconds"
            ) from exc
        except Exception as exc:
            raise AppAgentModelError(f"AppAgent model request failed: {exc}") from exc
        try:
            choice = data["choices"][0]
            answer = choice["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise AppAgentModelError(f"invalid AppAgent model response: {data!r}") from exc
        usage = data.get("usage") if isinstance(data, dict) else None
        self.last_response_metadata = {
            "response_model": data.get("model") if isinstance(data, dict) else None,
            "finish_reason": choice.get("finish_reason") if isinstance(choice, dict) else None,
            "usage": usage if isinstance(usage, dict) else None,
            "request_max_tokens": self.max_tokens,
            "request_thinking_type": self.thinking_type,
        }
        if not isinstance(answer, str) or not answer.strip():
            raise AppAgentModelError("AppAgent model returned an empty answer")
        return answer.strip()

    async def close(self) -> None:
        if self._owns_session and self._session is not None and not self._session.closed:
            await self._session.close()

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        await self.close()
