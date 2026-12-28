#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=============================================================================
Pickle Super-Agent Orchestrator — Public Distribution Edition
(Tools/pickle_agent_orchestrator.py)
=============================================================================
모든 Pickle.Desktop 사용자를 위한 멀티-PC 완전 이식형 오케스트레이터.
  - 피클 AI (공식 Pickle.Desktop UIA 브릿지 — 별도 API 키 불필요)
  - 로컬 문서 자동 파싱 (DOCX / PDF / TXT / MD / PY / JSON / HTML)
  - 로컬 FTS5 영구 기억 RAG 자동 주입
  - 선택적 Gemini API (REST) 연동으로 하이브리드 합의 & 고속 보조 추론 지원
=============================================================================
"""

import os
import re
import sys
import json
import time
import zipfile
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from pickle_uia_driver import get_pickle_uia_client
from pickle_resource_engine import get_pickle_resource_engine, PickleKnowledgeDB


DEFAULT_GEMINI_MODELS = [
    "gemini-2.5-flash",
    "gemini-2.0-flash",
]


def extract_file_text(file_path: str, max_chars: int = 12000) -> str:
    """
    로컬 파일(.txt, .md, .py, .json, .html, .docx, .pdf 등)에서 안전하게 텍스트 추출.
    외부 패키지 없이도 DOCX는 표준 zipfile+XML 파서로 100% 추출.
    """
    p = Path(file_path)
    if not p.is_file():
        return f"[파일 없음: {file_path}]"

    ext = p.suffix.lower()
    try:
        if ext == ".docx":
            with zipfile.ZipFile(p, "r") as zf:
                xml_bytes = zf.read("word/document.xml")
            root = ET.fromstring(xml_bytes)
            ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
            paras = []
            for para in root.findall(".//w:p", ns):
                texts = [t.text for t in para.findall(".//w:t", ns) if t.text]
                if texts:
                    paras.append("".join(texts))
            content = "\n".join(paras)
        elif ext == ".pdf":
            content = ""
            try:
                import fitz  # PyMuPDF
                doc = fitz.open(str(p))
                content = "\n".join(page.get_text("text") for page in doc[:25])
                doc.close()
            except Exception:
                try:
                    from pypdf import PdfReader
                    reader = PdfReader(str(p))
                    content = "\n".join((pg.extract_text() or "") for pg in reader.pages[:25])
                except Exception:
                    content = f"[PDF 바이너리 파일: {p.name} ({p.stat().st_size:,} bytes)]"
        elif ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".ico"):
            content = f"[이미지 파일: {p.name} ({p.stat().st_size:,} bytes, 경로: {p})]"
        elif ext in (".zip", ".sqlite", ".sqlite3", ".db"):
            content = f"[아카이브/DB 파일: {p.name} ({p.stat().st_size:,} bytes)]"
        else:
            content = p.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        content = f"[파일 읽기 오류 ({p.name}): {e}]"

    content = content.strip()
    if len(content) > max_chars:
        content = content[:max_chars] + f"\n... (총 {len(content):,}자 중 {max_chars:,}자 발췌)"
    return content


def call_gemini_rest(
    prompt: str,
    api_key: str,
    model: str = "gemini-2.5-flash",
    timeout: int = 90,
) -> Tuple[bool, str, float]:
    """
    외부 SDK 없이 순수 Python urllib로 Google Gemini REST API 호출.
    429 Quota Exceeded 발생 시 무료 티어 호환 Flash 모델 체인으로 자동 폴백.
    """
    t0 = time.time()
    key = (api_key or os.environ.get("GEMINI_API_KEY") or "").strip()
    if not key:
        return (
            False,
            "Gemini API 키가 설정되지 않았습니다. 좌측 하단 '⚙️ 설정'에서 Gemini API 키를 입력하거나, "
            "'피클 AI 단독' / '로컬 슈퍼 에이전트' 모드를 사용해 주세요.",
            0.0,
        )

    models_to_try = [model] + [m for m in DEFAULT_GEMINI_MODELS if m != model]
    last_err = ""
    payload = json.dumps(
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.2},
        },
        ensure_ascii=False,
    ).encode("utf-8")

    for mdl in models_to_try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{mdl}:generateContent?key={key}"
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            cands = data.get("candidates") or []
            if cands:
                parts = cands[0].get("content", {}).get("parts") or []
                text = "\n".join(str(pt.get("text") or "") for pt in parts if pt.get("text")).strip()
                if text:
                    return True, text, round(time.time() - t0, 2)
            last_err = f"{mdl}: 빈 응답"
        except urllib.error.HTTPError as e:
            err_body = ""
            try:
                err_body = e.read().decode("utf-8", errors="replace")[:300]
            except Exception:
                pass
            last_err = f"HTTP {e.code} ({mdl}): {err_body}"
            if e.code == 429:
                continue  # 무료 티어 쿼터 제한 시 다음 Flash 모델 폴백
            break
        except Exception as e:
            last_err = f"{mdl}: {e}"
            break

    return False, last_err or "Gemini API 호출 실패", round(time.time() - t0, 2)


def gather_workspace_context(query: str, max_hits: int = 5) -> str:
    """질의에 언급된 피클 chat-files 또는 로컬 파일 경로를 자동 감지해 컨텍스트 요약 생성."""
    eng = get_pickle_resource_engine()
    lines: List[str] = []

    q_low = query.lower()
    for cf in eng.list_chat_files():
        stem_tokens = [tok for tok in re.split(r"[\s._-]+", cf.name.lower()) if len(tok) >= 2]
        if any(tok in q_low for tok in stem_tokens):
            snippet = extract_file_text(cf.path, max_chars=2500)
            lines.append(f"[피클 보관 파일 자동 매칭: {cf.name}]\n{snippet}")
            if len(lines) >= max_hits:
                break

    for m in re.finditer(r"([A-Za-z]:\\[^\s\"'<>|]+)", query):
        cand = Path(m.group(1).rstrip(".,);"))
        if cand.is_file():
            snippet = extract_file_text(str(cand), max_chars=4000)
            lines.append(f"[로컬 파일 자동 로드: {cand.name}]\n{snippet}")

    return "\n\n".join(lines)


class PickleSuperOrchestrator:
    """피클 업그레이드 슈퍼 에이전트 핵심 실행 엔진 (일반 배포판)."""

    def __init__(self, db: Optional[PickleKnowledgeDB] = None):
        self.db = db or PickleKnowledgeDB()
        self.engine = get_pickle_resource_engine()

    def get_user_display_name(self) -> str:
        return str(self.db.get_pref("user_display_name", "나") or "나")

    def get_gemini_api_key(self) -> str:
        return str(self.db.get_pref("gemini_api_key", "") or os.environ.get("GEMINI_API_KEY") or "").strip()

    def get_gemini_model(self) -> str:
        return str(self.db.get_pref("gemini_model", "gemini-2.5-flash") or "gemini-2.5-flash")

    def build_enriched_prompt(
        self,
        user_prompt: str,
        attachments: Optional[List[str]] = None,
        use_rag: bool = True,
        use_local_scan: bool = False,
        system_persona: str = "",
    ) -> str:
        blocks: List[str] = []
        if system_persona:
            blocks.append(f"[에이전트 지침]\n{system_persona}")
        if use_rag:
            rag = self.db.build_rag_context(user_prompt, max_items=4, max_chars=2400)
            if rag:
                blocks.append(rag)
        if use_local_scan:
            ws_ctx = gather_workspace_context(user_prompt)
            if ws_ctx:
                blocks.append(ws_ctx)
        if attachments:
            att_blocks = []
            for fp in attachments:
                p = Path(fp)
                txt = extract_file_text(fp, max_chars=7000)
                att_blocks.append(f"### 첨부 파일: {p.name}\n{txt}")
            if att_blocks:
                blocks.append("[첨부 파일 컨텍스트]\n" + "\n\n".join(att_blocks))

        blocks.append(f"[사용자 요청]\n{user_prompt}")
        return "\n\n---\n\n".join(blocks)

    def run_query(
        self,
        session_id: str,
        user_prompt: str,
        mode: str = "local_agent",
        attachments: Optional[List[str]] = None,
        use_rag: bool = True,
        timeout: float = 210.0,
        status_callback: Optional[Callable[[str], None]] = None,
        extra_context: str = "",
        extra_persona: str = "",
    ) -> Dict[str, Any]:
        t0 = time.time()
        attachments = attachments or []
        emit = status_callback or (lambda _msg: None)
        user_name = self.get_user_display_name()

        self.db.add_message(
            session_id=session_id,
            mode=mode,
            role="user",
            sender=user_name,
            content=user_prompt,
            attachments=attachments,
        )

        use_local_scan = mode in ("local_agent", "hybrid_consensus")
        persona_parts: List[str] = []
        if mode == "local_agent":
            persona_parts.append(
                "당신은 사용자의 로컬 파일 및 피클 리소스와 결합된 슈퍼 에이전트입니다. "
                "제공된 첨부 문서와 로컬 파일 컨텍스트, 과거 RAG 기억을 근거로 구체적이고 실행 가능한 답변을 제시하세요."
            )
        if extra_persona:
            persona_parts.append(extra_persona)
        persona = "\n\n".join(persona_parts)

        effective_prompt = f"{extra_context}\n\n---\n\n{user_prompt}" if extra_context else user_prompt
        enriched = self.build_enriched_prompt(
            user_prompt=effective_prompt,
            attachments=attachments,
            use_rag=use_rag,
            use_local_scan=use_local_scan,
            system_persona=persona,
        )

        api_key = self.get_gemini_api_key()
        g_model = self.get_gemini_model()

        if mode == "gemini_fast":
            emit(f"Gemini API ({g_model}) 고속 추론 중...")
            ok, text, lat = call_gemini_rest(enriched, api_key=api_key, model=g_model, timeout=min(int(timeout), 120))
            if not ok:
                raise RuntimeError(text)
            self.db.add_message(session_id, mode, "assistant", f"Gemini ({g_model})", text, latency_sec=lat)
            return {
                "ok": True,
                "mode": mode,
                "sender": f"Gemini ({g_model})",
                "text": text,
                "latency": lat,
            }

        if mode in ("pickle_only", "local_agent"):
            emit("피클 AI에게 컨텍스트 전송 및 응답 대기 중...")
            client = get_pickle_uia_client()
            text, lat = client.generate(enriched, model="pickle-ai", raw=True, timeout=timeout)
            sender = "피클 AI (로컬 에이전트)" if mode == "local_agent" else "피클 AI"
            self.db.add_message(session_id, mode, "assistant", sender, text, latency_sec=lat)
            return {
                "ok": True,
                "mode": mode,
                "sender": sender,
                "text": text,
                "latency": lat,
            }

        if mode == "hybrid_consensus":
            if not api_key:
                emit("Gemini API 키 미설정 → 피클 AI 단독 심층 모드로 자동 전환합니다...")
                client = get_pickle_uia_client()
                text, lat = client.generate(enriched, model="pickle-ai", raw=True, timeout=timeout)
                note = "> 💡 **안내**: 하이브리드 병렬 합의에 보조 엔진(Gemini API)을 함께 쓰려면 좌측 하단 `⚙️ 설정`에서 무료 Gemini API 키를 등록해 주세요. 이번 요청은 피클 AI로 안전하게 처리되었습니다.\n\n"
                full = note + text
                self.db.add_message(session_id, mode, "assistant", "피클 AI (자동 폴백)", full, latency_sec=lat)
                return {"ok": True, "mode": mode, "sender": "피클 AI (자동 폴백)", "text": full, "latency": lat}

            emit(f"병렬 추론 개시: 피클 AI × Gemini ({g_model}) 동시 실행...")
            results: Dict[str, Tuple[bool, str, float]] = {}

            def _run_pickle():
                try:
                    txt, l = get_pickle_uia_client().generate(enriched, model="pickle-ai", raw=True, timeout=timeout)
                    return True, txt, l
                except Exception as e:
                    return False, str(e), round(time.time() - t0, 2)

            def _run_gemini():
                return call_gemini_rest(enriched, api_key=api_key, model=g_model, timeout=min(int(timeout), 120))

            with ThreadPoolExecutor(max_workers=2) as pool:
                fut_map = {
                    pool.submit(_run_pickle): "pickle",
                    pool.submit(_run_gemini): "gemini",
                }
                for fut in as_completed(fut_map):
                    key = fut_map[fut]
                    results[key] = fut.result()
                    label = "피클 AI" if key == "pickle" else f"Gemini ({g_model})"
                    emit(f"{label} 응답 수신 완료 ({results[key][2]:.1f}초)...")

            p_ok, p_txt, p_lat = results.get("pickle", (False, "미응답", 0.0))
            g_ok, g_txt, g_lat = results.get("gemini", (False, "미응답", 0.0))

            if p_ok and g_ok:
                emit("두 AI 엔진의 응답을 교차 검증·합의 종합 중...")
                synth_prompt = (
                    "당신은 두 AI 엔진의 답변을 검증·통합하는 수석 아키텍트입니다.\n"
                    "아래 원 질문과 두 엔진의 답변을 비교하여:\n"
                    "1) 핵심 합의 결론 (가장 정확하고 풍부한 최종 통합 답변)\n"
                    "2) 두 엔진 간 차이점 및 보완 인사이트\n"
                    "형식으로 깔끔한 한국어 마크다운 보고서를 작성하세요.\n\n"
                    f"## 원 질문\n{user_prompt}\n\n"
                    f"## 엔진 A: 피클 AI ({p_lat:.1f}s)\n{p_txt[:10000]}\n\n"
                    f"## 엔진 B: Gemini ({g_lat:.1f}s)\n{g_txt[:10000]}"
                )
                s_ok, s_txt, _ = call_gemini_rest(synth_prompt, api_key=api_key, model=g_model, timeout=90)
                if s_ok and s_txt:
                    final_text = (
                        f"### 🏆 하이브리드 최종 합의안 (Pickle {p_lat:.1f}s × Gemini {g_lat:.1f}s)\n\n"
                        f"{s_txt}\n\n---\n"
                        f"#### 🟢 [원본 A] 피클 AI ({p_lat:.1f}s)\n{p_txt}\n\n"
                        f"#### 🔵 [원본 B] Gemini ({g_lat:.1f}s)\n{g_txt}"
                    )
                else:
                    final_text = (
                        f"#### 🟢 피클 AI ({p_lat:.1f}s)\n{p_txt}\n\n---\n"
                        f"#### 🔵 Gemini ({g_lat:.1f}s)\n{g_txt}"
                    )
            elif p_ok:
                final_text = f"[보조 Gemini 오류: {g_txt[:140]}]\n\n{p_txt}"
            elif g_ok:
                final_text = f"[피클 AI 오류: {p_txt[:140]}]\n\n{g_txt}"
            else:
                raise RuntimeError(f"하이브리드 엔진 모두 실패 — Pickle: {p_txt} | Gemini: {g_txt}")

            total_lat = round(time.time() - t0, 2)
            self.db.add_message(
                session_id, mode, "assistant", "하이브리드 합의 (Pickle × Gemini)", final_text, latency_sec=total_lat
            )
            return {
                "ok": True,
                "mode": mode,
                "sender": "하이브리드 합의 (Pickle × Gemini)",
                "text": final_text,
                "latency": total_lat,
            }

        raise ValueError(f"알 수 없는 실행 모드: {mode}")
