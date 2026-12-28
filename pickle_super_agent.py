#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=============================================================================
Pickle Studio Pro v2.1.0 — Native Pickle Super-Agent & App Dev Platform
(pickle_super_agent.py)
=============================================================================
핵심 아키텍처:
  1. 스텔스 백그라운드 피클 엔진 (In-Process Windows UIA COM)
  2. 피클 네이티브 라이트/다크 디자인 + Windows DWM 다크 타이틀바
  3. [1단계] 로컬 OpenAI 호환 API 게이트웨이 (127.0.0.1:18765/v1, SSE 스트리밍 지원)
  4. [2단계] 프로젝트 코딩 워크벤치 (폴더 연결, 파일 트리, Git Diff, 인라인 승인 카드)
  5. [3단계] 미니앱 App Factory (1클릭 독립 Windows 데스크톱 앱 생성 + --run-app 호스트)
=============================================================================
"""

import os
import re
import sys
import json
import time
import uuid
import base64
import sqlite3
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

APP_VERSION = "2.1.1"

from PyQt6.QtCore import QObject, Qt, QThread, QTimer, QUrl, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QColor, QIcon, QDesktopServices
from PyQt6.QtWidgets import QApplication, QFileDialog, QMainWindow
from PyQt6.QtWebChannel import QWebChannel
from PyQt6.QtWebEngineWidgets import QWebEngineView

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
from pickle_api_gateway import get_api_gateway
from pickle_dev_workbench import (
    DEV_AGENT_SYSTEM_PROMPT,
    build_project_context_block,
    execute_approved_action,
    get_git_diff_summary,
    parse_actions_from_response,
    read_project_file,
    scan_project_tree,
)
from pickle_app_factory import build_miniapp_package


def _is_windows_dark_mode() -> bool:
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
    if sys.platform != "win32" or not hwnd:
        return
    try:
        import ctypes
        val = ctypes.c_int(1 if is_dark else 0)
        dwm = ctypes.windll.dwmapi
        for attr in (20, 19):
            dwm.DwmSetWindowAttribute(
                ctypes.c_void_p(int(hwnd)),
                ctypes.c_uint(attr),
                ctypes.byref(val),
                ctypes.sizeof(val),
            )
    except Exception:
        pass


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


# =============================================================================
# 3단계: 독립 미니앱 호스트 런타임 (--run-app)
# =============================================================================
class AppNativeBridge(QObject):
    """App Factory로 생성된 독립 미니앱에 제공되는 네이티브 OS 브릿지 (window.PickleNative)."""

    def __init__(self, app_dir: Path, parent=None):
        super().__init__(parent)
        self._parent_win = parent
        self._db_path = app_dir / "app_storage.db"
        self._init_kv()

    def _init_kv(self) -> None:
        try:
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(str(self._db_path)) as conn:
                conn.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        except Exception:
            fallback_dir = get_user_data_dir() / "apps"
            fallback_dir.mkdir(parents=True, exist_ok=True)
            self._db_path = fallback_dir / f"{self._db_path.parent.name}_storage.db"
            with sqlite3.connect(str(self._db_path)) as conn:
                conn.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT NOT NULL)")

    @pyqtSlot(str, str)
    def saveTextFile(self, default_name: str, content: str) -> None:
        out, _ = QFileDialog.getSaveFileName(self._parent_win, "파일 저장", str(Path.home() / "Desktop" / (default_name or "output.txt")))
        if out:
            Path(out).write_text(content, encoding="utf-8")

    @pyqtSlot(str, str)
    def exportDocx(self, title: str, markdown: str) -> None:
        safe = re.sub(r'[\\/:*?"<>|]+', "_", title)[:35] or "document"
        out, _ = QFileDialog.getSaveFileName(self._parent_win, "Word 저장", str(Path.home() / "Desktop" / f"{safe}.docx"), "Word (*.docx)")
        if out:
            export_markdown_to_docx(markdown, out, title=title)

    @pyqtSlot(str, str)
    def kvSet(self, key: str, value_json: str) -> None:
        with sqlite3.connect(str(self._db_path)) as conn:
            conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES (?, ?)", (key, value_json))

    @pyqtSlot(str, result=str)
    def kvGet(self, key: str) -> str:
        with sqlite3.connect(str(self._db_path)) as conn:
            row = conn.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
            return str(row[0]) if row else ""


class StandaloneMiniAppWindow(QMainWindow):
    """Pickle Studio App Factory가 생성한 독립 미니앱을 전용 창으로 실행."""

    def __init__(self, html_path: str, title: str = "Pickle Mini-App", width: int = 1120, height: int = 760):
        super().__init__()
        self._html_path = Path(html_path).resolve()
        self.setWindowTitle(title)
        self.resize(width, height)
        self.setMinimumSize(640, 480)

        for cand in (
            self._html_path.parent / "app.ico",
            RESOURCE_BASE / "assets" / "pickle_studio_pro.ico",
            WORKSPACE_ROOT / "assets" / "pickle_studio_pro.ico",
        ):
            if cand.is_file():
                self.setWindowIcon(QIcon(str(cand)))
                break

        self.web = QWebEngineView(self)
        self.setCentralWidget(self.web)
        self.channel = QWebChannel(self.web.page())
        self.app_native = AppNativeBridge(self._html_path.parent, self)
        self.channel.registerObject("appNative", self.app_native)
        self.web.page().setWebChannel(self.channel)

        is_dark = _is_windows_dark_mode()
        self.web.page().setBackgroundColor(QColor("#101114" if is_dark else "#FFFFFF"))
        self.web.setUrl(QUrl.fromLocalFile(str(self._html_path)))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        try:
            _apply_native_dark_titlebar(int(self.winId()), _is_windows_dark_mode())
        except Exception:
            pass


# =============================================================================
# 메인 스튜디오 백엔드 브릿지 (v2.1: API Gateway + Dev Workbench + App Factory)
# =============================================================================
class PickleBackendBridge(QObject):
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
    # v2.1 신규 시그널
    gatewayStatusChanged = pyqtSignal(str)
    projectChanged = pyqtSignal(str)
    actionExecuted = pyqtSignal(str)
    appFactoryProgress = pyqtSignal(str)
    appFactoryFinished = pyqtSignal(str)

    def __init__(self, window: QMainWindow, auto_stealth_on_boot: bool = True):
        super().__init__(window)
        self._win = window
        self._auto_stealth_on_boot = auto_stealth_on_boot
        self.engine = get_pickle_resource_engine()
        self.db = PickleKnowledgeDB()
        self.orchestrator = PickleSuperOrchestrator(db=self.db)
        self.gateway = get_api_gateway(db=self.db)
        self.gateway.on_log = lambda _entry: self.gatewayStatusChanged.emit(
            json.dumps(self.gateway.status(), ensure_ascii=False)
        )
        self._workers: List[QThread] = []
        self._active_thread = "main"
        self._project_dir: str = str(self.db.get_pref("last_project_dir", "") or "")
        if self._project_dir and not os.path.isdir(self._project_dir):
            self._project_dir = ""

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
        try:
            self.gateway.stop()
        except Exception:
            pass
        for w in list(self._workers):
            if w.isRunning():
                w.quit()
                w.wait(1500)

    def _serialize_messages(self, thread_id: str) -> List[Dict[str, Any]]:
        rows = self.db.recent_messages(limit=120, session_id=thread_id)
        out = []
        for r in rows:
            content = r["content"]
            actions = parse_actions_from_response(content, self._project_dir) if r["role"] == "assistant" else []
            out.append({
                "id": r["id"],
                "role": r["role"],
                "sender": r["sender"],
                "content": content,
                "mode": r["mode"],
                "latency_sec": r["latency_sec"],
                "time_str": time.strftime("%H:%M", time.localtime(r["created_at"])),
                "actions": actions,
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
            "gateway_port": int(self.db.get_pref("gateway_port", 18765) or 18765),
            "gateway_api_key": str(self.db.get_pref("gateway_api_key", "") or ""),
            "gateway_auto_start": bool(self.db.get_pref("gateway_auto_start", False)),
        }

        proj_info = scan_project_tree(self._project_dir) if self._project_dir else {"ok": False}

        return {
            "version": APP_VERSION,
            "threads": self.db.list_threads(),
            "active_thread": self._active_thread,
            "messages": self._serialize_messages(self._active_thread),
            "miniapps": miniapps,
            "chat_files": chat_files,
            "avatar_uri": self._get_avatar_uri(),
            "prefs": prefs,
            "jaum_consonants": [{"id": c, "label": JAUM_KOREAN_NAMES.get(c, c)} for c in JAUM_CONSONANTS],
            "jaum_materials": jaum.get("materials") or ["glow", "basic", "jelly", "fur", "clay", "ice", "gem"],
            "gateway": self.gateway.status(),
            "project": proj_info,
        }

    # ------------------------------------------------------------------
    # 기본 앱 & 채팅 슬롯
    # ------------------------------------------------------------------
    @pyqtSlot()
    def initApp(self) -> None:
        payload = self._collect_inventory_payload()
        self.bootstrapReady.emit(json.dumps(payload, ensure_ascii=False))

        # API Gateway 자동 시작 옵션
        if payload["prefs"].get("gateway_auto_start") and not self.gateway.is_running:
            try:
                st = self.gateway.start(
                    port=payload["prefs"]["gateway_port"],
                    api_key=payload["prefs"]["gateway_api_key"],
                )
                self.gatewayStatusChanged.emit(json.dumps(st, ensure_ascii=False))
            except Exception:
                pass

        # 스텔스 백그라운드 피클 엔진 자동 연결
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

    @pyqtSlot(str, str)
    def renameThread(self, thread_id: str, new_title: str) -> None:
        clean = (new_title or "").strip()[:60]
        if not thread_id or not clean:
            return
        self.db.rename_thread(thread_id, clean)
        self.threadLoaded.emit(json.dumps({
            "thread_id": self._active_thread,
            "threads": self.db.list_threads(),
            "messages": self._serialize_messages(self._active_thread),
        }, ensure_ascii=False))
        self.toastMessage.emit(f"대화방 이름을 '{clean}'(으)로 변경했습니다")

    @pyqtSlot(str)
    def deleteThread(self, thread_id: str) -> None:
        if self.db.delete_thread(thread_id):
            self.loadThread("main")
            self.toastMessage.emit("대화방을 삭제했습니다")

    @pyqtSlot(str, str, str, str, bool, str)
    def sendMessage(
        self,
        thread_id: str,
        prompt: str,
        attachments_json: str,
        mode: str,
        use_rag: bool,
        pinned_files_json: str,
    ) -> None:
        self._active_thread = thread_id or "main"
        try:
            atts = json.loads(attachments_json) if attachments_json else []
        except Exception:
            atts = []
        try:
            pinned = json.loads(pinned_files_json) if pinned_files_json else []
        except Exception:
            pinned = []

        extra_ctx = ""
        extra_persona = ""
        if self._project_dir and os.path.isdir(self._project_dir):
            extra_ctx = build_project_context_block(self._project_dir, pinned_rel_paths=pinned)
            extra_persona = DEV_AGENT_SYSTEM_PROMPT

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
            extra_context=extra_ctx,
            extra_persona=extra_persona,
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
        files, _ = QFileDialog.getOpenFileNames(self._win, "분석할 파일 선택", str(Path.home()), "모든 파일 (*.*)")
        if files:
            self.filesPicked.emit(json.dumps(files, ensure_ascii=False))

    # ------------------------------------------------------------------
    # 1단계: 로컬 OpenAI 호환 API 게이트웨이 슬롯
    # ------------------------------------------------------------------
    @pyqtSlot(bool, int, str, bool)
    def configureApiGateway(self, enable: bool, port: int, api_key: str, auto_start: bool) -> None:
        self.db.set_pref("gateway_port", int(port))
        self.db.set_pref("gateway_api_key", api_key.strip())
        self.db.set_pref("gateway_auto_start", bool(auto_start))
        try:
            if enable:
                if self.gateway.is_running and (self.gateway.port != int(port) or self.gateway.api_key != api_key.strip()):
                    self.gateway.stop()
                st = self.gateway.start(port=int(port), api_key=api_key.strip())
                self.toastMessage.emit(f"로컬 API 게이트웨이 시작됨 ({st['base_url']})")
            else:
                st = self.gateway.stop()
                self.toastMessage.emit("로컬 API 게이트웨이를 중지했습니다")
            self.gatewayStatusChanged.emit(json.dumps(st, ensure_ascii=False))
        except Exception as e:
            self.toastMessage.emit(f"게이트웨이 오류: {e}")
            self.gatewayStatusChanged.emit(json.dumps(self.gateway.status(), ensure_ascii=False))

    @pyqtSlot()
    def requestGatewayStatus(self) -> None:
        self.gatewayStatusChanged.emit(json.dumps(self.gateway.status(), ensure_ascii=False))

    # ------------------------------------------------------------------
    # 2단계: 프로젝트 코딩 워크벤치 슬롯
    # ------------------------------------------------------------------
    @pyqtSlot()
    def pickProjectFolder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self._win, "연결할 프로젝트 폴더 선택", self._project_dir or str(Path.home()))
        if not folder:
            return
        self._project_dir = folder
        self.db.set_pref("last_project_dir", folder)
        info = scan_project_tree(folder)
        self.projectChanged.emit(json.dumps(info, ensure_ascii=False))
        self.toastMessage.emit(f"프로젝트 연결됨: {Path(folder).name}")

    @pyqtSlot()
    def disconnectProject(self) -> None:
        self._project_dir = ""
        self.db.set_pref("last_project_dir", "")
        self.projectChanged.emit(json.dumps({"ok": False}, ensure_ascii=False))
        self.toastMessage.emit("프로젝트 연결을 해제했습니다")

    @pyqtSlot()
    def refreshProjectTree(self) -> None:
        info = scan_project_tree(self._project_dir) if self._project_dir else {"ok": False}
        self.projectChanged.emit(json.dumps(info, ensure_ascii=False))

    @pyqtSlot(result=str)
    def getGitDiff(self) -> str:
        if not self._project_dir:
            return "프로젝트 폴더가 연결되어 있지 않습니다."
        return get_git_diff_summary(self._project_dir)

    @pyqtSlot(str)
    def executeAction(self, action_json: str) -> None:
        if not self._project_dir:
            self.actionExecuted.emit(json.dumps({"ok": False, "error": "프로젝트 폴더가 연결되어 있지 않습니다."}, ensure_ascii=False))
            return
        try:
            act = json.loads(action_json)
        except Exception as e:
            self.actionExecuted.emit(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
            return

        action_id = act.get("action_id", "")

        def _do():
            res = execute_approved_action(self._project_dir, act)
            res["action_id"] = action_id
            return res

        def _ok(res):
            self.actionExecuted.emit(json.dumps(res, ensure_ascii=False))
            if res.get("ok"):
                self.toastMessage.emit("승인된 작업을 실행했습니다")
                self.refreshProjectTree()
            else:
                self.toastMessage.emit(f"실행 실패: {res.get('error', '')[:60]}")

        self._run_bg(_do, _ok)

    # ------------------------------------------------------------------
    # 3단계: 미니앱 App Factory 슬롯
    # ------------------------------------------------------------------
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

    @pyqtSlot(str, str, int, int, bool, bool)
    def buildMiniappDesktop(
        self,
        file_hash: str,
        app_name: str,
        width: int,
        height: int,
        desktop_shortcut: bool,
        compile_exe: bool,
    ) -> None:
        src_path = ""
        for m in self.engine.list_html_miniapps():
            if m.file_hash == file_hash:
                src_path = m.path
                break
        if not src_path:
            self.appFactoryFinished.emit(json.dumps({"ok": False, "error": "미니앱 원본을 찾지 못했습니다."}, ensure_ascii=False))
            return

        out_parent = QFileDialog.getExistingDirectory(
            self._win, "독립 앱을 저장할 폴더 선택", str(Path.home() / "Desktop")
        )
        if not out_parent:
            self.appFactoryFinished.emit(json.dumps({"ok": False, "cancelled": True}, ensure_ascii=False))
            return

        self._run_bg(
            build_miniapp_package,
            lambda res: self.appFactoryFinished.emit(json.dumps(res, ensure_ascii=False)),
            on_err=lambda e: self.appFactoryFinished.emit(json.dumps({"ok": False, "error": e}, ensure_ascii=False)),
            on_progress=self.appFactoryProgress.emit,
            pass_progress=True,
            source_html_path=src_path,
            app_name=app_name,
            output_parent_dir=out_parent,
            width=width,
            height=height,
            create_desktop_shortcut=desktop_shortcut,
            compile_standalone_exe=compile_exe,
        )

    @pyqtSlot(str, str, int, int)
    def launchStandaloneApp(self, html_path: str, title: str, width: int, height: int) -> None:
        if not html_path or not os.path.isfile(html_path):
            return
        win = StandaloneMiniAppWindow(html_path, title=title or "Pickle Mini-App", width=width or 1100, height=height or 760)
        if not hasattr(self, "_child_apps"):
            self._child_apps = []
        self._child_apps.append(win)
        win.show()

    # ------------------------------------------------------------------
    # 파일/내보내기/검색/테마/설정 슬롯
    # ------------------------------------------------------------------
    @pyqtSlot(str)
    def openLocalFile(self, path: str) -> None:
        if path and (os.path.isfile(path) or os.path.isdir(path)):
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
        md_parts = [f"## {m['sender']} ({m['time_str']})\n\n{m['content']}\n" for m in msgs]
        export_markdown_to_docx("\n".join(md_parts), out, title=title)
        self.toastMessage.emit("대화 전체를 Word(.docx)로 저장했습니다")

    @pyqtSlot(str)
    def globalSearch(self, query: str) -> None:
        q = (query or "").strip().lower()
        hits: List[Dict[str, Any]] = []
        for m in self.engine.list_html_miniapps(deduplicate_by_size_and_title=True):
            if not q or q in m.title.lower() or q in m.category.lower():
                hits.append({"kind": "miniapp", "ref": m.file_hash, "title": m.title, "badge": "미니앱", "snippet": m.category})
                if len(hits) >= 6:
                    break
        for cf in self.engine.list_chat_files():
            if not q or q in cf.name.lower():
                hits.append({"kind": "file", "ref": cf.path, "title": cf.name, "badge": cf.ext.upper() or "파일", "snippet": _format_size(cf.size_bytes)})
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
        self.setWindowTitle(f"Pickle Studio Pro v{APP_VERSION}")
        self.resize(1280, 840)
        self.setMinimumSize(960, 640)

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
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PickleStudioPro.Desktop.2.1.1")
        except Exception:
            pass

    app = QApplication(sys.argv)
    app.setApplicationName("Pickle Studio Pro")

    # 3단계: 독립 미니앱 호스트 모드 (--run-app <html_path>)
    if "--run-app" in sys.argv:
        ridx = sys.argv.index("--run-app")
        html_arg = sys.argv[ridx + 1] if ridx + 1 < len(sys.argv) else ""
        title_arg = "Pickle Mini-App"
        if "--app-title" in sys.argv:
            tidx = sys.argv.index("--app-title")
            if tidx + 1 < len(sys.argv):
                title_arg = sys.argv[tidx + 1]
        w, h = 1120, 760
        if "--app-size" in sys.argv:
            sidx = sys.argv.index("--app-size")
            if sidx + 1 < len(sys.argv) and "x" in sys.argv[sidx + 1].lower():
                try:
                    ws, hs = sys.argv[sidx + 1].lower().split("x", 1)
                    w, h = int(ws), int(hs)
                except Exception:
                    pass
        win = StandaloneMiniAppWindow(html_arg, title=title_arg, width=w, height=h)
        win.show()
        if "--smoke-test" in sys.argv:
            QTimer.singleShot(1800, app.quit)
        return app.exec()

    smoke = "--smoke-test" in sys.argv
    win = PickleStudioWindow(auto_stealth_on_boot=not smoke)
    win.show()

    if smoke:
        idx = sys.argv.index("--smoke-test")
        shot_path = sys.argv[idx + 1] if idx + 1 < len(sys.argv) else ""

        def _cap():
            if shot_path:
                Path(shot_path).parent.mkdir(parents=True, exist_ok=True)
                win.grab().save(shot_path)
            print(json.dumps({"smoke_v21_ok": True, "version": APP_VERSION, "shot": shot_path}, ensure_ascii=False))
            app.quit()

        QTimer.singleShot(2800, _cap)

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
