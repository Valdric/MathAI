"""
Client Streaming ke Ollama untuk MathAI (Module 13–16).
Mendukung payload teks dan multimodal/base64 image (.jpg, .png) dengan temperatur rendah (0.2).
"""

import json
import os
from typing import Any, Dict, Iterator, List, Optional
import httpx

DEFAULT_OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
DEFAULT_CHAT_MODEL = os.environ.get("OLLAMA_MODEL", "llama3.2:3b")
DEFAULT_FALLBACK_MODEL = os.environ.get("OLLAMA_FALLBACK_MODEL", "llama3.2:3b")
OLLAMA_NUM_CTX = int(os.environ.get("OLLAMA_NUM_CTX", "4096"))
OLLAMA_TIMEOUT = float(os.environ.get("OLLAMA_TIMEOUT", "240.0"))


class OllamaClient:
    """Client HTTP streaming ke endpoint /api/chat pada server Ollama (mendukung teks & base64 image)."""

    def __init__(
        self,
        base_url: str = DEFAULT_OLLAMA_BASE_URL,
        model: str = DEFAULT_CHAT_MODEL,
        temperature: float = 0.2,
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.temperature = temperature

    def generate(self, system_prompt: str, user_message: str) -> str:
        """Menghasilkan respons teks lengkap (non-streaming) untuk satu pasangan system + user prompt."""
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ]
        return "".join(self.chat_stream(messages))

    def chat(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """[Module 24] Memanggil /api/chat non-streaming dengan dukungan parameter tools; mengembalikan dict message utuh."""
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": self.temperature,
                "num_ctx": OLLAMA_NUM_CTX,
            },
        }
        if tools:
            payload["tools"] = tools

        with httpx.Client() as client:
            response = client.post(
                f"{self.base_url}/api/chat",
                json=payload,
                timeout=OLLAMA_TIMEOUT,
            )
            response.raise_for_status()
            return response.json()["message"]

    def chat_stream(
        self,
        messages: List[Dict[str, Any]],
        images: Optional[List[str]] = None,
    ) -> Iterator[str]:
        """Mengirim array messages (termasuk multimodal base64 images jika ada) ke Ollama /api/chat dengan stream=True."""
        payload_messages = [dict(m) for m in messages]
        if images and payload_messages:
            last_msg = dict(payload_messages[-1])
            existing_imgs = list(last_msg.get("images") or [])
            last_msg["images"] = existing_imgs + [img for img in images if img]
            payload_messages[-1] = last_msg

        has_images = any(bool(m.get("images")) for m in payload_messages)
        models_to_try = [self.model]
        if DEFAULT_FALLBACK_MODEL not in models_to_try:
            models_to_try.append(DEFAULT_FALLBACK_MODEL)

        for model_name in models_to_try:
            for strip_imgs in ([False, True] if has_images else [False]):
                active_msgs = (
                    [{k: v for k, v in m.items() if k != "images"} for m in payload_messages]
                    if strip_imgs
                    else payload_messages
                )
                try:
                    with httpx.Client(timeout=OLLAMA_TIMEOUT) as client:
                        with client.stream(
                            "POST",
                            f"{self.base_url}/api/chat",
                            json={
                                "model": model_name,
                                "messages": active_msgs,
                                "stream": True,
                                "options": {
                                    "temperature": self.temperature,
                                    "top_p": 0.9,
                                    "top_k": 40,
                                    "repeat_penalty": 1.15,
                                    "num_ctx": OLLAMA_NUM_CTX,
                                },
                            },
                        ) as response:
                            if response.status_code in (400, 404):
                                continue
                            response.raise_for_status()
                            for line in response.iter_lines():
                                if not line:
                                    continue
                                data = json.loads(line)
                                chunk = data.get("message", {}).get("content", "")
                                if chunk:
                                    yield chunk
                            return
                except Exception:
                    continue
        yield "Maaf, layanan AI Ollama sedang tidak dapat dijangkau."
