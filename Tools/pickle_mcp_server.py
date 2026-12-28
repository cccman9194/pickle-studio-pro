#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=============================================================================
Pickle AI Upgraded Official MCP Server (Tools/pickle_mcp_server.py)
=============================================================================
역할:
  MCP 클라이언트에서 피클 AI의 모든 로컬 자원을 활용할 수 있도록 확장된 표준 stdio MCP 서버.
  (기존 pickle_status / pickle_ask / pickle_code_review 100% 하위 호환 유지
   + 자원 인벤토리 / 탭 전환 / 미니앱 목록·추출 / 채팅 파일 조회 / 대화 동기화 추가)
=============================================================================
"""

import os
import sys
import json
from pathlib import Path
from typing import Optional

if sys.platform == "win32":
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

try:
    from mcp.server.mcpserver import MCPServer as _MCPServerClass
except ImportError:
    from mcp.server.fastmcp import FastMCP as _MCPServerClass

from pickle_uia_driver import get_pickle_uia_client
from pickle_resource_engine import get_pickle_resource_engine, PickleKnowledgeDB

mcp = _MCPServerClass("pickle-ai")


@mcp.tool()
def pickle_status() -> str:
    """피클 데스크톱 앱(PickleWindows.exe)의 실행 상태, 탭 목록 및 UIA 연결 가능 여부를 점검합니다."""
    status = get_pickle_uia_client().inspect_status()
    return json.dumps(status, ensure_ascii=False, indent=2)


@mcp.tool()
def pickle_ask(prompt: str, timeout_seconds: int = 180) -> str:
    """
    피클 AI(Claude+GPT+Gemini 종합 오케스트레이션)에게 질의하거나 설계/코딩을 위임합니다.

    Args:
        prompt: 피클 AI에 전달할 프롬프트 (설계 요구사항, 코드 초안 요청, 리뷰 대상 등)
        timeout_seconds: 최대 응답 대기 시간 (초, 기본 180)
    """
    text, latency = get_pickle_uia_client().generate(
        prompt=prompt,
        model="pickle-ai",
        raw=True,
        timeout=float(timeout_seconds),
    )
    try:
        db = PickleKnowledgeDB()
        db.add_message("mcp_session", "pickle_mcp", "user", "Antigravity MCP", prompt, source="mcp")
        db.add_message("mcp_session", "pickle_mcp", "assistant", "피클 AI", text, latency_sec=latency, source="mcp")
    except Exception:
        pass
    return f"[Pickle AI | {latency:.2f}s]\n\n{text}"


@mcp.tool()
def pickle_code_review(file_path: str, focus: Optional[str] = None, timeout_seconds: int = 180) -> str:
    """
    로컬 소스 파일 내용을 읽어 피클 AI에게 버그·아키텍처·보안 관점의 교차 코드 리뷰를 요청합니다.

    Args:
        file_path: 리뷰할 로컬 파일의 절대 경로
        focus: 특별히 집중 검토할 항목 (선택)
        timeout_seconds: 최대 응답 대기 시간 (초, 기본 180)
    """
    p = Path(file_path)
    if not p.exists() or not p.is_file():
        return f"[오류] 파일을 찾을 수 없습니다: {file_path}"

    code = p.read_text(encoding="utf-8", errors="replace")
    if len(code) > 25000:
        code = code[:25000] + "\n# ... (25,000자 초과로 생략됨)"

    focus_line = f"\n중점 검토 사항: {focus}" if focus else ""
    prompt = (
        f"다음 파일({p.name})의 코드를 시니어 아키텍트 관점에서 리뷰하고, "
        f"버그/스레드 안전성/성능/개선 코드를 간결하고 정확하게 제시해 주세요.{focus_line}\n\n"
        f"```\n{code}\n```"
    )
    text, latency = get_pickle_uia_client().generate(
        prompt=prompt,
        model="pickle-ai",
        raw=True,
        timeout=float(timeout_seconds),
    )
    return f"[Pickle AI Code Review ({p.name}) | {latency:.2f}s]\n\n{text}"


@mcp.tool()
def pickle_inventory() -> str:
    """피클 데스크톱의 모든 로컬 자원(버전, 미니앱, 채팅 파일, 자움 아바타, UI 스키마, FTS5 DB 통계)을 종합 진단합니다."""
    inv = get_pickle_resource_engine().get_full_inventory()
    inv["knowledge_db"] = PickleKnowledgeDB().get_stats()
    return json.dumps(inv, ensure_ascii=False, indent=2)


@mcp.tool()
def pickle_switch_tab(tab_name: str) -> str:
    """실행 중인 피클 앱의 지정된 탭 또는 커스텀 미니앱 탭(예: 기본 채팅, 보관함, 커스텀 미니앱)으로 전환합니다."""
    res = get_pickle_uia_client().switch_tab(tab_name)
    return json.dumps(res, ensure_ascii=False, indent=2)


@mcp.tool()
def pickle_list_miniapps() -> str:
    """피클 로컬 캐시(html-artifact)에 저장된 모든 HTML 미니앱 목록과 스냅샷을 반환합니다."""
    eng = get_pickle_resource_engine()
    apps = [
        {
            "hash": a.file_hash[:16],
            "full_hash": a.file_hash,
            "title": a.title,
            "category": a.category,
            "size_bytes": a.size_bytes,
            "line_count": a.line_count,
            "path": a.path,
        }
        for a in eng.list_html_miniapps(deduplicate_by_size_and_title=True)
    ]
    return json.dumps({"count": len(apps), "miniapps": apps}, ensure_ascii=False, indent=2)


@mcp.tool()
def pickle_export_miniapp(file_hash: str, output_path: str) -> str:
    """피클 로컬 캐시에 있는 HTML 미니앱을 지정한 경로의 독립 실행 가능한 .html 파일로 내보냅니다."""
    saved = get_pickle_resource_engine().export_miniapp_html(file_hash, output_path)
    return json.dumps({"ok": True, "exported_to": saved}, ensure_ascii=False, indent=2)


@mcp.tool()
def pickle_list_chat_files() -> str:
    """피클이 생성하거나 수신한 로컬 캐시 원본 파일(chat-files) 목록과 절대 경로를 반환합니다."""
    files = [
        {
            "name": f.name,
            "ext": f.ext,
            "size_bytes": f.size_bytes,
            "path": f.path,
        }
        for f in get_pickle_resource_engine().list_chat_files()
    ]
    return json.dumps({"count": len(files), "files": files}, ensure_ascii=False, indent=2)


@mcp.tool()
def pickle_sync_messages() -> str:
    """현재 피클 채팅방에 표시된 대화 내역을 추출해 로컬 SQLite FTS5 지식 DB에 동기화하고 요약을 반환합니다."""
    snap = get_pickle_uia_client().extract_conversation_snapshot()
    db = PickleKnowledgeDB()
    synced = 0
    for m in snap.get("messages", []):
        role = "user" if m["kind"] == "user" else "assistant"
        db.add_message(
            session_id="pickle_live_sync",
            mode="pickle_sync",
            role=role,
            sender=m["sender"],
            content=m["text"],
            source="pickle_sync",
            external_id=m["id"],
        )
        synced += 1
    return json.dumps(
        {
            "ok": True,
            "character_name": snap.get("character_name"),
            "extracted": len(snap.get("messages", [])),
            "synced_to_fts_db": synced,
            "visible_files": len(snap.get("visible_files", [])),
            "db_stats": db.get_stats(),
        },
        ensure_ascii=False,
        indent=2,
    )


if __name__ == "__main__":
    mcp.run()
