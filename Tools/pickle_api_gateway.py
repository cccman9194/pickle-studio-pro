#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=============================================================================
Pickle Local OpenAI-Compatible API Gateway (Tools/pickle_api_gateway.py)
=============================================================================
역할:
  스텔스 백그라운드 피클 엔진을 표준 OpenAI API 호환 로컬 HTTP 서버
  (http://127.0.0.1:18765/v1/chat/completions)로 노출.
  Antigravity CLI, OpenCode, Cline, Continue, Aider, LangChain, CrewAI 및
  사용자 Python 앱에서 API 과금 없이 피클(Claude+GPT+Gemini)을 백엔드로 호출 가능.

지원 엔드포인트:
  - GET  /health
  - GET  /v1/models
  - POST /v1/chat/completions (stream=false & stream=true SSE 모두 지원)
=============================================================================
"""

import os
import sys
import json
import time
import uuid
import hashlib
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from pickle_uia_driver import get_pickle_uia_client
from pickle_agent_orchestrator import PickleSuperOrchestrator
from pickle_resource_engine import PickleKnowledgeDB


def _messages_to_prompt(messages: List[Dict[str, Any]]) -> str:
    """OpenAI chat messages 배열을 피클 AI에 최적화된 단일 프롬프트로 변환."""
    if not messages:
        return ""
    if len(messages) == 1 and messages[0].get("role") == "user":
        content = messages[0].get("content", "")
        if isinstance(content, list):
            return "\n".join(str(p.get("text", "")) for p in content if isinstance(p, dict) and p.get("type") == "text")
        return str(content)

    parts: List[str] = []
    for m in messages:
        role = str(m.get("role") or "user").upper()
        content = m.get("content", "")
        if isinstance(content, list):
            text = "\n".join(str(p.get("text", "")) for p in content if isinstance(p, dict) and p.get("type") == "text")
        else:
            text = str(content or "")
        if text.strip():
            parts.append(f"[{role}]\n{text.strip()}")
    return "\n\n".join(parts)


class PickleApiGateway:
    """Thread-safe 로컬 OpenAI 호환 HTTP API 게이트웨이 (127.0.0.1 전용)."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 18765,
        api_key: str = "",
        db: Optional[PickleKnowledgeDB] = None,
        on_log: Optional[Callable[[Dict[str, Any]], None]] = None,
    ):
        self.host = host
        self.port = int(port)
        self.api_key = (api_key or "").strip()
        self.db = db or PickleKnowledgeDB()
        self.orchestrator = PickleSuperOrchestrator(db=self.db)
        self.on_log = on_log

        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._exec_lock = threading.Lock()
        self._running = False
        self._started_at = 0.0
        self._total_requests = 0
        self._active_requests = 0
        self._recent_logs: List[Dict[str, Any]] = []
        self._cache: Dict[str, Tuple[str, float]] = {}

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}/v1"

    def status(self) -> Dict[str, Any]:
        return {
            "running": self._running,
            "host": self.host,
            "port": self.port,
            "base_url": self.base_url,
            "auth_required": bool(self.api_key),
            "uptime_sec": round(time.time() - self._started_at, 1) if self._running else 0.0,
            "total_requests": self._total_requests,
            "active_requests": self._active_requests,
            "recent_logs": self._recent_logs[-20:],
        }

    def _record_log(self, entry: Dict[str, Any]) -> None:
        self._recent_logs.append(entry)
        if len(self._recent_logs) > 60:
            self._recent_logs = self._recent_logs[-60:]
        if self.on_log:
            try:
                self.on_log(entry)
            except Exception:
                pass

    def _handle_completion(self, model: str, messages: List[Dict[str, Any]], use_cache: bool = False) -> Tuple[str, float]:
        prompt = _messages_to_prompt(messages)
        if not prompt.strip():
            return "", 0.0

        cache_key = hashlib.sha256(f"{model}:{prompt}".encode("utf-8", errors="ignore")).hexdigest()
        if use_cache and cache_key in self._cache:
            cached_txt, cached_ts = self._cache[cache_key]
            if time.time() - cached_ts < 600:
                return cached_txt, 0.01

        self._active_requests += 1
        t0 = time.time()
        try:
            with self._exec_lock:
                mdl = (model or "pickle-ai").strip().lower()
                if mdl in ("pickle-hybrid", "pickle-consensus"):
                    res = self.orchestrator.run_query(
                        session_id="api_gateway",
                        user_prompt=prompt,
                        mode="hybrid_consensus",
                        use_rag=False,
                    )
                    text, lat = res.get("text", ""), float(res.get("latency", time.time() - t0))
                else:
                    text, lat = get_pickle_uia_client().generate(
                        prompt=prompt,
                        model="pickle-ai",
                        raw=True,
                        timeout=210.0,
                        auto_stealth=True,
                    )
                    self.db.add_message("api_gateway", "api_gateway", "user", "API Client", prompt[:8000], source="api_gateway")
                    self.db.add_message("api_gateway", "api_gateway", "assistant", "Pickle API", text, latency_sec=lat, source="api_gateway")

            self._total_requests += 1
            self._cache[cache_key] = (text, time.time())
            self._record_log({
                "time": time.strftime("%H:%M:%S"),
                "model": model or "pickle-ai",
                "prompt_preview": prompt.replace("\n", " ")[:60],
                "latency": round(lat, 2),
                "ok": True,
            })
            return text, round(lat, 2)
        except Exception as e:
            self._record_log({
                "time": time.strftime("%H:%M:%S"),
                "model": model or "pickle-ai",
                "prompt_preview": prompt.replace("\n", " ")[:60],
                "latency": round(time.time() - t0, 2),
                "ok": False,
                "error": str(e)[:120],
            })
            raise
        finally:
            self._active_requests = max(0, self._active_requests - 1)

    def start(self, port: Optional[int] = None, api_key: Optional[str] = None) -> Dict[str, Any]:
        if self._running:
            return self.status()
        if port is not None:
            self.port = int(port)
        if api_key is not None:
            self.api_key = api_key.strip()

        gw = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, _fmt, *_args):
                return  # 콘솔 노이즈 억제

            def _send_json(self, code: int, obj: Any) -> None:
                body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.end_headers()
                self.wfile.write(body)

            def _check_auth(self) -> bool:
                if not gw.api_key:
                    return True
                auth = self.headers.get("Authorization", "")
                return auth == f"Bearer {gw.api_key}"

            def do_OPTIONS(self):
                self.send_response(204)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self):
                path = self.path.split("?")[0]
                if path in ("/", "/health"):
                    self._send_json(200, {"ok": True, "service": "pickle-studio-api-gateway", **gw.status()})
                    return
                if path in ("/v1/models", "/models"):
                    if not self._check_auth():
                        self._send_json(401, {"error": {"message": "Invalid API key", "type": "authentication_error"}})
                        return
                    now = int(time.time())
                    self._send_json(200, {
                        "object": "list",
                        "data": [
                            {"id": "pickle-ai", "object": "model", "created": now, "owned_by": "pickle-studio"},
                            {"id": "pickle-hybrid", "object": "model", "created": now, "owned_by": "pickle-studio"},
                        ],
                    })
                    return
                self._send_json(404, {"error": {"message": f"Not found: {path}"}})

            def do_POST(self):
                path = self.path.split("?")[0]
                if path not in ("/v1/chat/completions", "/chat/completions"):
                    self._send_json(404, {"error": {"message": f"Not found: {path}"}})
                    return
                if not self._check_auth():
                    self._send_json(401, {"error": {"message": "Invalid API key", "type": "authentication_error"}})
                    return

                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    raw = self.rfile.read(length) if length > 0 else b"{}"
                    body = json.loads(raw.decode("utf-8", errors="replace"))
                except Exception as e:
                    self._send_json(400, {"error": {"message": f"Invalid JSON: {e}"}})
                    return

                model = str(body.get("model") or "pickle-ai")
                messages = body.get("messages") or []
                stream = bool(body.get("stream", False))
                use_cache = bool(body.get("x_pickle_cache", False))

                if not isinstance(messages, list) or not messages:
                    self._send_json(400, {"error": {"message": "messages must be a non-empty list"}})
                    return

                try:
                    reply_text, _lat = gw._handle_completion(model, messages, use_cache=use_cache)
                except Exception as e:
                    self._send_json(502, {"error": {"message": str(e), "type": "pickle_engine_error"}})
                    return

                cid = f"chatcmpl-{uuid.uuid4().hex[:16]}"
                created = int(time.time())

                if not stream:
                    est_prompt_tok = max(1, len(json.dumps(messages, ensure_ascii=False)) // 4)
                    est_comp_tok = max(1, len(reply_text) // 4)
                    self._send_json(200, {
                        "id": cid,
                        "object": "chat.completion",
                        "created": created,
                        "model": model,
                        "choices": [{
                            "index": 0,
                            "message": {"role": "assistant", "content": reply_text},
                            "finish_reason": "stop",
                        }],
                        "usage": {
                            "prompt_tokens": est_prompt_tok,
                            "completion_tokens": est_comp_tok,
                            "total_tokens": est_prompt_tok + est_comp_tok,
                        },
                    })
                    return

                # SSE Streaming response (compatible with Cline/OpenCode/OpenAI SDK)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()

                chunk_size = 120
                for i in range(0, max(1, len(reply_text)), chunk_size):
                    piece = reply_text[i:i + chunk_size]
                    chunk_obj = {
                        "id": cid,
                        "object": "chat.completion.chunk",
                        "created": created,
                        "model": model,
                        "choices": [{"index": 0, "delta": {"content": piece}, "finish_reason": None}],
                    }
                    self.wfile.write(f"data: {json.dumps(chunk_obj, ensure_ascii=False)}\n\n".encode("utf-8"))
                    self.wfile.flush()

                end_obj = {
                    "id": cid,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": model,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                }
                self.wfile.write(f"data: {json.dumps(end_obj, ensure_ascii=False)}\n\n".encode("utf-8"))
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

        self._server = ThreadingHTTPServer((self.host, self.port), Handler)
        self._server.daemon_threads = True
        self._running = True
        self._started_at = time.time()
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True, name="PickleApiGateway")
        self._thread.start()
        return self.status()

    def stop(self) -> Dict[str, Any]:
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
        self._running = False
        return self.status()


_GATEWAY: Optional[PickleApiGateway] = None


def get_api_gateway(db: Optional[PickleKnowledgeDB] = None) -> PickleApiGateway:
    global _GATEWAY
    if _GATEWAY is None:
        _GATEWAY = PickleApiGateway(db=db)
    return _GATEWAY
