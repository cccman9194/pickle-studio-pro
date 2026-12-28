#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=============================================================================
Pickle Studio Pro v2.0 — Native Pickle-Style Super Agent (pickle_super_agent.py)
=============================================================================
핵심 혁신:
  1. 스텔스 백그라운드 피클 엔진:
     Pickle.Desktop 창을 작업표시줄·Alt+Tab·화면에서 완전히 숨긴 채
     In-Process Windows UIA COM으로 초고속(0.5s) 백그라운드 통신.
     (헤더 뱃지 클릭 시 언제든 원본 피클 창 보기 / 숨기기 전환 가능)
  2. 피클 네이티브 디자인 언어 (QWebEngineView + QWebChannel):
     실제 피클 공식 라이트(#FFFFFF/#FAFAFA) · 다크(#101114/#1B1D22) 토큰,
     둥근 말풍선, 플로팅 캡슐 입력창, / 슬래시 커맨드, Ctrl+K 통합 검색.
  3. 진짜 매일 쓰는 실용 킬러 기능:
     - 주제별 멀티 대화방 + FTS5 영구 기억 RAG
     - 원클릭 Word(.docx) / Markdown(.md) 문서 생성 및 저장
     - 드래그&드롭 DOCX/PDF/코드 즉시 분석
     - 피클 미니앱 사이드바 네이티브 실행 + HTML 내보내기 + AI 개선
     - 피클 보관함 원본 파일 갤러리 + 1클릭 채팅 첨부
     - 선택적 피클 × Gemini 병렬 교차검증 토글
=============================================================================
"""

import os
import re
import sys
import json
import time
import uuid
import base64
import traceback
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

if sys.platform == "win32":
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

if getattr(sys, "frozen", False):
    WORKSPACE_ROOT = Path(sys.executable).resolve().parent
    RESOURCE_BASE = Path(getattr(sys, "_MEIPASS", str(WORKSPACE_ROOT)))
else:
    WORKSPACE_ROOT = Path(__file__).resolve().parent
    RESOURCE_BASE = WORKSPACE_ROOT

for cand_tools in (RESOURCE_BASE / "Tools", WORKSPACE_ROOT / "Tools"):
    if cand_tools.is_dir() and str(cand_tools) not in sys.path:
        sys.path.insert(0, str(cand_tools))

APP_VERSION = "2.0.2"

from PyQt6.QtCore import QObject, Qt, QThread, QTimer, QUrl, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QColor, QIcon, QDesktopServices
from PyQt6.QtWidgets import QApplication, QFileDialog, QMainWindow
from PyQt6.QtWebChannel import QWebChannel
from PyQt6.QtWebEngineWidgets import QWebEngineView


def _is_windows_dark_mode() -> bool:
    """Windows OS 개인 설정의 앱 다크모드 여부를 레지스트리에서 조회."""
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return int(val) == 0
    except Exception:
        return False


def _resolve_effective_theme(pref_theme: str) -> str:
    t = (pref_theme or "system").strip().lower()
    if t == "dark":
        return "dark"
    if t == "light":
        return "light"
    return "dark" if _is_windows_dark_mode() else "light"


def _apply_native_dark_titlebar(hwnd: int, is_dark: bool) -> None:
    """Windows 10/11 네이티브 창 타이틀바를 다크/라이트 모드로 실시간 전환."""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        import ctypes
        val = ctypes.c_int(1 if is_dark else 0)
        dwm = ctypes.windll.dwmapi
        # Win11 / Win10 20H1+ (attr=20), 구버전 폴백 (attr=19)
        for attr in (20, 19):
            dwm.DwmSetWindowAttribute(
                ctypes.c_void_p(int(hwnd)),
                ctypes.c_uint(attr),
                ctypes.byref(val),
                ctypes.sizeof(val),
            )
    except Exception:
        pass

from pickle_resource_engine import (
    JAUM_CONSONANTS,
    JAUM_KOREAN_NAMES,
    PickleKnowledgeDB,
    export_markdown_to_docx,
    get_pickle_resource_engine,
    get_user_data_dir,
)
from pickle_uia_driver import get_pickle_uia_client
from pickle_agent_orchestrator import PickleSuperOrchestrator


def _format_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.2f} MB"


def _file_to_data_uri(path: Optional[str], max_bytes: int = 1_500_000) -> str:
    if not path or not os.path.isfile(path):
        return ""
    try:
        p = Path(path)
        if p.stat().st_size > max_bytes:
            return ""
        ext = p.suffix.lower().lstrip(".")
        mime = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp"}.get(ext, "image/png")
        b64 = base64.b64encode(p.read_bytes()).decode("ascii")
        return f"data:{mime};base64,{b64}"
    except Exception:
        return ""


class FunctionWorker(QThread):
    finished_ok = pyqtSignal(object)
    failed = pyqtSignal(str)
    progress = pyqtSignal(str)

    def __init__(self, fn: Callable[..., Any], *args: Any, pass_progress: bool = False, **kwargs: Any):
        super().__init__()
        self._fn = fn
        self._args = args
        self._kwargs = kwargs
        self._pass_progress = pass_progress

    def run(self) -> None:
        try:
            if self._pass_progress:
                self._kwargs["status_callback"] = self.progress.emit
            res = self._fn(*self._args, **self._kwargs)
            self.finished_ok.emit(res)
        except Exception as e:
            self.failed.emit(f"{e}")


class DropAwareWebView(QWebEngineView):
    """OS 파일 드래그&드롭의 실제 로컬 절대 경로를 안전하게 캡처해 백엔드로 전달."""

    files_dropped = pyqtSignal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        super().dragEnterEvent(event)

    def dropEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile() and os.path.isfile(u.toLocalFile())]
            if paths:
                self.files_dropped.emit(paths)
                event.acceptProposedAction()
                return
        super().dropEvent(event)


class PickleBackendBridge(QObject):
    """WebUI(HTML/JS) ↔ Python 네이티브 엔진(Stealth UIA / Resource / DB / DOCX) 양방향 브릿지."""

    bootstrapReady = pyqtSignal(str)
    threadLoaded = pyqtSignal(str)
    engineStatusChanged = pyqtSignal(str)
    queryProgress = pyqtSignal(str)
    queryFinished = pyqtSignal(str)
    filesPicked = pyqtSignal(str)
    miniappHtmlLoaded = pyqtSignal(str)
    searchResultsReady = pyqtSignal(str)
    avatarUpdated = pyqtSignal(str)
    toastMessage = pyqtSignal(str)

    def __init__(self, window: QMainWindow, auto_stealth_on_boot: bool = True):
        super().__init__(window)
        self._win = window
        self._auto_stealth_on_boot = auto_stealth_on_boot
        self.engine = get_pickle_resource_engine()
        self.db = PickleKnowledgeDB()
        self.orchestrator = PickleSuperOrchestrator(db=self.db)
        self._workers: List[QThread] = []
        self._active_thread = "main"

    def _run_bg(self, fn, on_ok, on_err=None, on_progress=None, pass_progress=False, *args, **kwargs):
        w = FunctionWorker(fn, *args, pass_progress=pass_progress, **kwargs)
        self._workers.append(w)

        def _cleanup():
            if w in self._workers:
                self._workers.remove(w)
            w.deleteLater()

        w.finished_ok.connect(on_ok)
        if on_err:
            w.failed.connect(on_err)
        else:
            w.failed.connect(lambda err: self.toastMessage.emit(f"오류: {err}"))
        if on_progress:
            w.progress.connect(on_progress)
        w.finished.connect(_cleanup)
        w.start()
        return w

    def stop_all_workers(self) -> None:
        for w in list(self._workers):
            if w.isRunning():
                w.quit()
                w.wait(1500)

    def _serialize_messages(self, thread_id: str) -> List[Dict[str, Any]]:
        rows = self.db.recent_messages(limit=120, session_id=thread_id)
        out = []
        for r in rows:
            out.append({
                "id": r["id"],
                "role": r["role"],
                "sender": r["sender"],
                "content": r["content"],
                "mode": r["mode"],
                "latency_sec": r["latency_sec"],
                "time_str": time.strftime("%H:%M", time.localtime(r["created_at"])),
            })
        return out

    def _get_avatar_uri(self) -> str:
        mat = str(self.db.get_pref("jaum_material", "glow") or "glow")
        con = str(self.db.get_pref("jaum_consonant", "pieup") or "pieup")
        cell_path = self.engine.get_jaum_cell_path(mat, con)
        uri = _file_to_data_uri(cell_path)
        if uri:
            return uri
        for cand in (RESOURCE_BASE / "assets" / "pickle_studio_pro.png", WORKSPACE_ROOT / "assets" / "pickle_studio_pro.png"):
            if cand.is_file():
                return _file_to_data_uri(str(cand))
        return ""

    def _collect_inventory_payload(self) -> Dict[str, Any]:
        miniapps = []
        for m in self.engine.list_html_miniapps(deduplicate_by_size_and_title=True):
            miniapps.append({
                "file_hash": m.file_hash,
                "path": m.path,
                "title": m.title,
                "category": m.category,
                "size_label": _format_size(m.size_bytes),
            })

        chat_files = []
        for cf in self.engine.list_chat_files():
            thumb_uri = _file_to_data_uri(cf.path, max_bytes=2_000_000) if cf.ext in ("png", "jpg", "jpeg", "webp") else ""
            chat_files.append({
                "name": cf.name,
                "path": cf.path,
                "ext": cf.ext,
                "size_label": _format_size(cf.size_bytes),
                "date_label": time.strftime("%m/%d %H:%M", time.localtime(cf.modified_ts)),
                "thumb_uri": thumb_uri,
            })

        jaum = self.engine.list_jaum_assets()
        theme_pref = str(self.db.get_pref("theme", "system") or "system")
        effective_theme = _resolve_effective_theme(theme_pref)
        prefs = {
            "user_display_name": self.db.get_pref("user_display_name", "나"),
            "theme": theme_pref,
            "effective_theme": effective_theme,
            "auto_stealth": self.db.get_pref("auto_stealth", True),
            "use_rag": self.db.get_pref("use_rag", True),
            "gemini_api_key": self.db.get_pref("gemini_api_key", ""),
            "gemini_model": self.db.get_pref("gemini_model", "gemini-2.5-flash"),
            "jaum_consonant": self.db.get_pref("jaum_consonant", "pieup"),
            "jaum_material": self.db.get_pref("jaum_material", "glow"),
        }

        return {
            "threads": self.db.list_threads(),
            "active_thread": self._active_thread,
            "messages": self._serialize_messages(self._active_thread),
            "miniapps": miniapps,
            "chat_files": chat_files,
            "avatar_uri": self._get_avatar_uri(),
            "prefs": prefs,
            "jaum_consonants": [{"id": c, "label": JAUM_KOREAN_NAMES.get(c, c)} for c in JAUM_CONSONANTS],
            "jaum_materials": jaum.get("materials") or ["glow", "basic", "jelly", "fur", "clay", "ice", "gem"],
        }

    # ------------------------------------------------------------------
    # Slots called from JS
    # ------------------------------------------------------------------
    @pyqtSlot()
    def initApp(self) -> None:
        payload = self._collect_inventory_payload()
        self.bootstrapReady.emit(json.dumps(payload, ensure_ascii=False))

        # 백그라운드 스텔스 피클 엔진 자동 연결
        auto_stealth = bool(payload["prefs"].get("auto_stealth", True))
        if self._auto_stealth_on_boot and auto_stealth:
            self.engineStatusChanged.emit(json.dumps({"status": "starting"}))
            self._run_bg(
                lambda: get_pickle_uia_client().ensure_background_engine(stealth=True),
                lambda res: self.engineStatusChanged.emit(json.dumps({
                    "connected": True,
                    "stealth": res.get("stealth", True),
                    "character_name": res.get("character_name", "Pickle"),
                }, ensure_ascii=False)),
                on_err=lambda _e: self.engineStatusChanged.emit(json.dumps({"connected": False})),
            )
        else:
            # 스모크 테스트 또는 자동 스텔스 꺼짐 시 상태만 비동기 확인
            self._run_bg(
                lambda: get_pickle_uia_client().inspect_status(),
                lambda st: self.engineStatusChanged.emit(json.dumps({
                    "connected": True,
                    "stealth": st.get("stealth", False),
                    "character_name": st.get("character_name", "Pickle"),
                }, ensure_ascii=False)),
                on_err=lambda _e: self.engineStatusChanged.emit(json.dumps({"connected": False})),
            )

    @pyqtSlot()
    def refreshInventory(self) -> None:
        self.bootstrapReady.emit(json.dumps(self._collect_inventory_payload(), ensure_ascii=False))
        self.toastMessage.emit("목록을 새로고침했습니다")

    @pyqtSlot(str)
    def loadThread(self, thread_id: str) -> None:
        self._active_thread = thread_id or "main"
        self.threadLoaded.emit(json.dumps({
            "thread_id": self._active_thread,
            "threads": self.db.list_threads(),
            "messages": self._serialize_messages(self._active_thread),
        }, ensure_ascii=False))

    @pyqtSlot()
    def createThread(self) -> None:
        tid = f"room_{uuid.uuid4().hex[:8]}"
        self.db.create_thread(tid, "새 대화")
        self.loadThread(tid)

    @pyqtSlot(str)
    def deleteThread(self, thread_id: str) -> None:
        if self.db.delete_thread(thread_id):
            self.loadThread("main")
            self.toastMessage.emit("대화방을 삭제했습니다")

    @pyqtSlot(str, str, str, str, bool)
    def sendMessage(self, thread_id: str, prompt: str, attachments_json: str, mode: str, use_rag: bool) -> None:
        self._active_thread = thread_id or "main"
        try:
            atts = json.loads(attachments_json) if attachments_json else []
        except Exception:
            atts = []

        def _done(_res):
            self.queryFinished.emit(json.dumps({
                "ok": True,
                "threads": self.db.list_threads(),
                "messages": self._serialize_messages(self._active_thread),
            }, ensure_ascii=False))

        def _err(err_msg):
            self.queryFinished.emit(json.dumps({
                "ok": False,
                "error": err_msg,
                "threads": self.db.list_threads(),
                "messages": self._serialize_messages(self._active_thread),
            }, ensure_ascii=False))

        self._run_bg(
            self.orchestrator.run_query,
            _done,
            on_err=_err,
            on_progress=self.queryProgress.emit,
            pass_progress=True,
            session_id=self._active_thread,
            user_prompt=prompt,
            mode=mode,
            attachments=atts,
            use_rag=use_rag,
        )

    @pyqtSlot()
    def toggleStealth(self) -> None:
        client = get_pickle_uia_client()
        target_stealth = not client.is_stealth

        def _do():
            return client.set_stealth_mode(enabled=target_stealth, bring_to_front=not target_stealth)

        def _ok(res):
            st = bool(res.get("stealth", False))
            self.engineStatusChanged.emit(json.dumps({"connected": True, "stealth": st}, ensure_ascii=False))
            self.toastMessage.emit("피클을 백그라운드로 숨겼습니다" if st else "원본 피클 창을 표시했습니다")

        self._run_bg(_do, _ok)

    @pyqtSlot()
    def syncPickleMessages(self) -> None:
        def _do():
            snap = get_pickle_uia_client().extract_conversation_snapshot(auto_stealth=True)
            cnt = 0
            for m in snap.get("messages", []):
                role = "user" if m["kind"] == "user" else "assistant"
                self.db.add_message(
                    session_id="main",
                    mode="pickle_sync",
                    role=role,
                    sender=m["sender"],
                    content=m["text"],
                    source="pickle_sync",
                    external_id=m["id"],
                )
                cnt += 1
            return cnt

        def _ok(cnt):
            self.toastMessage.emit(f"피클 대화 {cnt}건을 동기화했습니다")
            if self._active_thread == "main":
                self.loadThread("main")

        self._run_bg(_do, _ok)

    @pyqtSlot(str)
    def triggerControl(self, control_key: str) -> None:
        self._run_bg(
            lambda: get_pickle_uia_client().trigger_control(control_key),
            lambda res: self.toastMessage.emit("피클 음성 대화를 시작했습니다" if res.get("ok") else "피클 창을 확인해 주세요"),
        )

    @pyqtSlot()
    def pickFiles(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self._win, "분석할 파일 선택", str(Path.home()), "모든 파일 (*.*)"
        )
        if files:
            self.filesPicked.emit(json.dumps(files, ensure_ascii=False))

    @pyqtSlot(str)
    def loadMiniappHtml(self, file_hash: str) -> None:
        for m in self.engine.list_html_miniapps():
            if m.file_hash == file_hash:
                try:
                    html_str = Path(m.path).read_text(encoding="utf-8", errors="replace")
                except Exception as e:
                    html_str = f"<h3>미니앱 로드 오류: {e}</h3>"
                self.miniappHtmlLoaded.emit(html_str)
                return

    @pyqtSlot(str, str)
    def exportMiniapp(self, file_hash: str, title: str) -> None:
        safe = re.sub(r'[\\/:*?"<>|]+', "_", title)[:40] or "miniapp"
        out, _ = QFileDialog.getSaveFileName(self._win, "미니앱 HTML 저장", str(Path.home() / "Desktop" / f"{safe}.html"), "HTML (*.html)")
        if out:
            self.engine.export_miniapp_html(file_hash, out)
            self.toastMessage.emit("HTML 파일로 저장했습니다")

    @pyqtSlot(str)
    def openLocalFile(self, path: str) -> None:
        if path and os.path.isfile(path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    @pyqtSlot(str)
    def copyText(self, text: str) -> None:
        QApplication.clipboard().setText(text)

    @pyqtSlot(str, str)
    def exportMessageDocx(self, content: str, title: str) -> None:
        safe = re.sub(r'[\\/:*?"<>|]+', "_", title)[:35] or "pickle_doc"
        out, _ = QFileDialog.getSaveFileName(self._win, "Word 문서(.docx) 저장", str(Path.home() / "Desktop" / f"{safe}.docx"), "Word Document (*.docx)")
        if out:
            export_markdown_to_docx(content, out, title=title or "Pickle Studio Document")
            self.toastMessage.emit("Word(.docx) 문서로 저장했습니다")

    @pyqtSlot(str, str)
    def exportMessageMd(self, content: str, title: str) -> None:
        safe = re.sub(r'[\\/:*?"<>|]+', "_", title)[:35] or "pickle_note"
        out, _ = QFileDialog.getSaveFileName(self._win, "Markdown 저장", str(Path.home() / "Desktop" / f"{safe}.md"), "Markdown (*.md)")
        if out:
            Path(out).write_text(content, encoding="utf-8")
            self.toastMessage.emit("Markdown 파일로 저장했습니다")

    @pyqtSlot(str)
    def exportThreadDocx(self, thread_id: str) -> None:
        msgs = self._serialize_messages(thread_id)
        if not msgs:
            self.toastMessage.emit("저장할 대화가 없습니다")
            return
        threads = {t["id"]: t["title"] for t in self.db.list_threads()}
        title = threads.get(thread_id, "피클 대화 기록")
        safe = re.sub(r'[\\/:*?"<>|]+', "_", title)[:35] or "pickle_chat"
        out, _ = QFileDialog.getSaveFileName(self._win, "대화 전체 Word 저장", str(Path.home() / "Desktop" / f"{safe}.docx"), "Word Document (*.docx)")
        if not out:
            return
        md_parts = []
        for m in msgs:
            md_parts.append(f"## {m['sender']} ({m['time_str']})\n\n{m['content']}\n")
        export_markdown_to_docx("\n".join(md_parts), out, title=title)
        self.toastMessage.emit("대화 전체를 Word(.docx)로 저장했습니다")

    @pyqtSlot(str)
    def globalSearch(self, query: str) -> None:
        q = (query or "").strip().lower()
        hits: List[Dict[str, Any]] = []

        # 1. 미니앱 검색
        for m in self.engine.list_html_miniapps(deduplicate_by_size_and_title=True):
            if not q or q in m.title.lower() or q in m.category.lower():
                hits.append({"kind": "miniapp", "ref": m.file_hash, "title": m.title, "badge": "미니앱", "snippet": m.category})
                if len(hits) >= 6:
                    break

        # 2. 보관함 파일 검색
        for cf in self.engine.list_chat_files():
            if not q or q in cf.name.lower():
                hits.append({"kind": "file", "ref": cf.path, "title": cf.name, "badge": cf.ext.upper() or "파일", "snippet": _format_size(cf.size_bytes)})

        # 3. FTS5 대화 검색
        for msg in self.db.search_fts(query, limit=12):
            hits.append({
                "kind": "thread",
                "ref": msg["session_id"],
                "title": msg["sender"],
                "badge": "대화 기억",
                "snippet": msg["content"].replace("\n", " ")[:110],
            })

        self.searchResultsReady.emit(json.dumps(hits[:24], ensure_ascii=False))

    @pyqtSlot(str)
    def setTheme(self, theme: str) -> None:
        t = (theme or "system").strip().lower()
        if t not in ("light", "dark", "system"):
            t = "system"
        self.db.set_pref("theme", t)
        eff = _resolve_effective_theme(t)
        if hasattr(self._win, "apply_window_theme"):
            self._win.apply_window_theme(eff == "dark")

    @pyqtSlot(str)
    def saveSettings(self, payload_json: str) -> None:
        d = json.loads(payload_json)
        for k in ("user_display_name", "theme", "auto_stealth", "use_rag", "gemini_api_key", "gemini_model", "jaum_consonant", "jaum_material"):
            if k in d:
                self.db.set_pref(k, d[k])
        if "theme" in d:
            eff = _resolve_effective_theme(str(d["theme"]))
            if hasattr(self._win, "apply_window_theme"):
                self._win.apply_window_theme(eff == "dark")
        self.avatarUpdated.emit(self._get_avatar_uri())

    @pyqtSlot()
    def openDataDir(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(get_user_data_dir())))


class PickleStudioWindow(QMainWindow):
    def __init__(self, auto_stealth_on_boot: bool = True):
        super().__init__()
        self.setWindowTitle("Pickle Studio")
        self.resize(1240, 820)
        self.setMinimumSize(940, 620)

        for cand in (
            RESOURCE_BASE / "assets" / "pickle_studio_pro.ico",
            WORKSPACE_ROOT / "assets" / "pickle_studio_pro.ico",
            RESOURCE_BASE / "assets" / "pickle_studio_pro.png",
        ):
            if cand.is_file():
                self.setWindowIcon(QIcon(str(cand)))
                break

        self.web = DropAwareWebView(self)
        self.setCentralWidget(self.web)

        self.channel = QWebChannel(self.web.page())
        self.backend = PickleBackendBridge(self, auto_stealth_on_boot=auto_stealth_on_boot)
        self.channel.registerObject("backend", self.backend)
        self.web.page().setWebChannel(self.channel)
        self.web.files_dropped.connect(lambda paths: self.backend.filesPicked.emit(json.dumps(paths, ensure_ascii=False)))

        # 창 표시 전부터 초기 테마(OS 다크모드 자동 감지)를 적용해 화이트 플래시 방지
        init_theme = _resolve_effective_theme(str(self.backend.db.get_pref("theme", "system") or "system"))
        self.apply_window_theme(init_theme == "dark")

        ui_path = None
        for cand in (RESOURCE_BASE / "ui" / "index.html", WORKSPACE_ROOT / "ui" / "index.html"):
            if cand.is_file():
                ui_path = cand
                break
        if ui_path is None:
            raise FileNotFoundError("ui/index.html 리소스를 찾을 수 없습니다.")
        self.web.setUrl(QUrl.fromLocalFile(str(ui_path)))

    def apply_window_theme(self, is_dark: bool) -> None:
        bg = QColor("#101114" if is_dark else "#FFFFFF")
        self.web.page().setBackgroundColor(bg)
        self.setStyleSheet(f"QMainWindow {{ background-color: {'#101114' if is_dark else '#FFFFFF'}; }}")
        try:
            _apply_native_dark_titlebar(int(self.winId()), is_dark)
        except Exception:
            pass

    def showEvent(self, event) -> None:
        super().showEvent(event)
        cur = _resolve_effective_theme(str(self.backend.db.get_pref("theme", "system") or "system"))
        self.apply_window_theme(cur == "dark")

    def closeEvent(self, event) -> None:
        self.backend.stop_all_workers()
        get_pickle_uia_client().restore_on_exit()
        super().closeEvent(event)


def main() -> int:
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PickleStudioPro.Desktop.2.0.2")
        except Exception:
            pass

    smoke = "--smoke-test" in sys.argv
    app = QApplication(sys.argv)
    app.setApplicationName("Pickle Studio Pro")
    win = PickleStudioWindow(auto_stealth_on_boot=not smoke)
    win.show()

    if smoke:
        idx = sys.argv.index("--smoke-test")
        shot_path = sys.argv[idx + 1] if idx + 1 < len(sys.argv) else ""
        dark_shot = sys.argv[idx + 2] if idx + 2 < len(sys.argv) else ""

        def _cap_light():
            if shot_path:
                Path(shot_path).parent.mkdir(parents=True, exist_ok=True)
                win.grab().save(shot_path)
            if dark_shot:
                win.web.page().runJavaScript("setTheme('dark');")
                QTimer.singleShot(700, _cap_dark)
            else:
                _done()

        def _cap_dark():
            Path(dark_shot).parent.mkdir(parents=True, exist_ok=True)
            win.grab().save(dark_shot)
            _done()

        def _done():
            print(json.dumps({"smoke_v2_ok": True, "shot": shot_path, "dark_shot": dark_shot}, ensure_ascii=False))
            app.quit()

        QTimer.singleShot(2800, _cap_light)

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
