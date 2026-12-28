#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=============================================================================
Pickle Resource & Intelligence Engine (Tools/pickle_resource_engine.py)
=============================================================================
역할:
  Pickle.Desktop의 공식·합법적 로컬 자원을 Zero-Hardcoding 동적 탐색으로 수집·인덱싱·제공.
  (보안 경계 준수: SQLCipher 암호화 DB, TLS SPKI Pinning, TPM 키는 일절 우회하지 않음)

활용 자원:
  1. MSIX 패키지 동적 탐색 (Get-AppxPackage -> InstallLocation)
     - release.json (버전/빌드/채널)
     - jaum/ (350+ 자음 아바타 PNG 셀, 12 매트캡, 3종 30fps 모션 JSON, 3 소품 PNG)
     - assets/ & Logos/ (공식 UI 아이콘 및 앱 로고)
  2. LocalCache 동적 탐색 (%LOCALAPPDATA%\\Packages\\Pickle.Desktop_*\\LocalCache)
     - cache/html-artifact/files/ (평문 HTML 미니앱 소스 30+개)
     - cache/html-artifact/snapshots/ (PNG 미리보기 스냅샷 디코딩)
     - cache/chat-files/ (피클이 생성/수신한 원본 파일: DOCX/PDF/PNG/ZIP/SQLite 등)
     - cache/thumbnails/ (미디어 썸네일)
     - cache/values.json (캐릭터 테마 틴트: bubble_tint, body_tint_dark)
     - records.json (탭 순서 및 커스텀 미니앱 목록)
     - ui-definitions/account.json (100+ UI 화면 스키마 맵)
  3. 로컬 영구 지식 DB (SQLite FTS5: histories/pickle_super_agent.db)
     - 모든 대화, 하이브리드 합의, 동기화된 피클 메시지 전문 검색 및 RAG 컨텍스트 제공
=============================================================================
"""

import os
import re
import sys
import json
import time
import glob
import shutil
import hashlib
import sqlite3
import subprocess
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if sys.platform == "win32":
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def get_app_root() -> Path:
    """일반 실행 및 PyInstaller frozen 실행 파일 모두에서 앱 루트 디렉토리 반환."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_resource_base() -> Path:
    """번들 정적 리소스(assets, bin 등) 탐색 루트 반환."""
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_user_data_dir() -> Path:
    """
    Program Files 등 읽기 전용 경로에 설치되어도 안전하게 쓰기 가능한 사용자 데이터 경로.
    (포터블 모드: 앱 폴더에 'portable.flag'가 있으면 로컬 data/ 사용, 그 외 %LOCALAPPDATA%\\PickleStudioPro)
    """
    app_root = get_app_root()
    if (app_root / "portable.flag").is_file():
        d = app_root / "data"
        d.mkdir(parents=True, exist_ok=True)
        return d
    local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    d = Path(local_app) / "PickleStudioPro"
    d.mkdir(parents=True, exist_ok=True)
    return d


WORKSPACE_ROOT = get_app_root()
HISTORIES_DIR = get_user_data_dir()
DEFAULT_DB_PATH = HISTORIES_DIR / "pickle_super_agent.db"

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

JAUM_CONSONANTS = [
    "giyeok", "nieun", "digeut", "rieul", "mieum", "bieup", "siot",
    "ieung", "jieut", "chieut", "kieuk", "tieut", "pieup", "hieut",
]
JAUM_MATERIALS = [
    "basic", "jelly", "fur", "glow", "clay", "ice", "gem",
    "icecream", "knit", "balloon", "donut",
]
JAUM_KOREAN_NAMES = {
    "giyeok": "ㄱ 기역", "nieun": "ㄴ 니은", "digeut": "ㄷ 디귿", "rieul": "ㄹ 리을",
    "mieum": "ㅁ 미음", "bieup": "ㅂ 비읍", "siot": "ㅅ 시옷", "ieung": "ㅇ 이응",
    "jieut": "ㅈ 지읒", "chieut": "ㅊ 치읓", "kieuk": "ㅋ 키읔", "tieut": "ㅌ 티읕",
    "pieup": "ㅍ 피읖", "hieut": "ㅎ 히읗",
}


@dataclass
class PicklePaths:
    package_full_name: str = ""
    package_family_name: str = ""
    install_dir: Optional[str] = None
    local_cache_dir: Optional[str] = None
    account_cache_dir: Optional[str] = None
    ui_definitions_dir: Optional[str] = None
    version: str = ""
    build: str = ""
    channel: str = ""


@dataclass
class HtmlMiniApp:
    file_hash: str
    path: str
    title: str
    category: str
    size_bytes: int
    modified_ts: float
    line_count: int
    has_wide: bool
    preview_snippet: str


@dataclass
class ChatFileItem:
    file_hash: str
    name: str
    path: str
    ext: str
    size_bytes: int
    modified_ts: float


def _run_powershell_quiet(cmd: str, timeout: int = 8) -> str:
    if sys.platform != "win32":
        return ""
    try:
        kwargs: Dict[str, Any] = {
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "timeout": timeout,
        }
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = subprocess.SW_HIDE
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        kwargs["startupinfo"] = si
        proc = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], **kwargs)
        return (proc.stdout or "").strip()
    except Exception:
        return ""


class PickleResourceEngine:
    """피클 데스크톱의 모든 로컬 리소스를 동적으로 탐색·파싱·관리하는 엔진."""

    def __init__(self):
        self._paths: Optional[PicklePaths] = None
        self._motions_cache: Dict[str, Dict[str, Any]] = {}

    def discover_paths(self, force_refresh: bool = False) -> PicklePaths:
        if self._paths is not None and not force_refresh:
            return self._paths

        info = PicklePaths()
        # 1. AppxPackage 동적 조회 (버전 업데이트 & 타 PC 완벽 이식성)
        ps_out = _run_powershell_quiet(
            "$p = Get-AppxPackage -Name '*Pickle*' | Select-Object -First 1; "
            "if ($p) { @{ FullName=$p.PackageFullName; Family=$p.PackageFamilyName; Install=$p.InstallLocation } | ConvertTo-Json -Compress }"
        )
        if ps_out:
            try:
                d = json.loads(ps_out)
                info.package_full_name = str(d.get("FullName") or "")
                info.package_family_name = str(d.get("Family") or "")
                inst = str(d.get("Install") or "")
                if inst and os.path.isdir(inst):
                    info.install_dir = inst
            except Exception:
                pass

        # 2. LocalCache 동적 탐색 (%LOCALAPPDATA%\Packages\Pickle.Desktop_*)
        local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        packages_dir = Path(local_app_data) / "Packages"
        pkg_data_dir: Optional[Path] = None
        if info.package_family_name:
            cand = packages_dir / info.package_family_name
            if cand.is_dir():
                pkg_data_dir = cand
        if pkg_data_dir is None and packages_dir.is_dir():
            matches = sorted(packages_dir.glob("Pickle.Desktop_*"))
            if matches:
                pkg_data_dir = matches[0]
                info.package_family_name = pkg_data_dir.name

        if pkg_data_dir is not None:
            lc = pkg_data_dir / "LocalCache"
            if lc.is_dir():
                info.local_cache_dir = str(lc)
                ui_def = lc / "data" / "ui-definitions"
                if ui_def.is_dir():
                    info.ui_definitions_dir = str(ui_def)
                acc_root = lc / "data" / "client-protocol" / "accounts"
                if acc_root.is_dir():
                    accs = [p for p in acc_root.iterdir() if p.is_dir()]
                    if accs:
                        # 가장 최근 수정된 계정 캐시 디렉토리 선택
                        accs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
                        info.account_cache_dir = str(accs[0])

        # 3. release.json 메타데이터 로드
        if info.install_dir:
            rel_path = Path(info.install_dir) / "release.json"
            if rel_path.is_file():
                try:
                    rel = json.loads(rel_path.read_text(encoding="utf-8", errors="replace"))
                    info.version = str(rel.get("version") or "")
                    info.build = str(rel.get("build") or "")
                    info.channel = str(rel.get("channel") or "")
                except Exception:
                    pass

        self._paths = info
        return info

    # ------------------------------------------------------------------
    # 테마 색상 & 사용자 탭 순서
    # ------------------------------------------------------------------
    def get_theme_tints(self) -> Dict[str, str]:
        """cache/values.json에서 피클 캐릭터의 공식 테마 색상 로드 (비민감 시각 키만 읽기)."""
        result = {
            "bubble_tint": "#85E883",
            "body_tint_dark": "#003804",
        }
        paths = self.discover_paths()
        if not paths.account_cache_dir:
            return result
        vpath = Path(paths.account_cache_dir) / "cache" / "values.json"
        if vpath.is_file():
            try:
                data = json.loads(vpath.read_text(encoding="utf-8", errors="replace"))
                bt = str(data.get("character.bubble_tint") or "").strip().lstrip("#")
                dt = str(data.get("character.body_tint_dark") or "").strip().lstrip("#")
                if len(bt) == 6:
                    result["bubble_tint"] = f"#{bt}"
                if len(dt) == 6:
                    result["body_tint_dark"] = f"#{dt}"
            except Exception:
                pass
        return result

    def get_tab_order(self) -> List[str]:
        paths = self.discover_paths()
        if not paths.account_cache_dir:
            return []
        rpath = Path(paths.account_cache_dir) / "records.json"
        if rpath.is_file():
            try:
                data = json.loads(rpath.read_text(encoding="utf-8", errors="replace"))
                order = data.get("tab_order")
                if isinstance(order, list):
                    return [str(x) for x in order]
            except Exception:
                pass
        return []

    # ------------------------------------------------------------------
    # 자움(Jaum) 공식 3D 아바타 & 모션 & 공식 에셋 리소스
    # ------------------------------------------------------------------
    def list_jaum_assets(self) -> Dict[str, Any]:
        paths = self.discover_paths()
        if not paths.install_dir:
            return {"available": False, "cells": [], "matcaps": [], "motions": [], "props": []}
        jaum_dir = Path(paths.install_dir) / "jaum"
        if not jaum_dir.is_dir():
            return {"available": False, "cells": [], "matcaps": [], "motions": [], "props": []}

        def _names(sub: str) -> List[str]:
            d = jaum_dir / sub
            return sorted(p.name for p in d.iterdir() if p.is_file()) if d.is_dir() else []

        cells = _names("cells")
        matcaps = _names("matcaps")
        motions = _names("motions")
        props = _names("props")

        # 사용 가능한 재질 목록 동적 추출
        found_materials = set()
        for c in cells:
            m = re.match(r"^jaum-cell-([a-z0-9_]+)-([a-z]+)\.png$", c)
            if m:
                found_materials.add(m.group(1))

        return {
            "available": True,
            "jaum_dir": str(jaum_dir),
            "cell_count": len(cells),
            "matcap_count": len(matcaps),
            "motion_count": len(motions),
            "prop_count": len(props),
            "materials": sorted(found_materials),
            "consonants": list(JAUM_CONSONANTS),
            "motions": motions,
            "props": props,
        }

    def get_jaum_cell_path(self, material: str = "glow", consonant: str = "pieup") -> Optional[str]:
        """지정한 재질+자음의 공식 Jaum PNG 경로 반환 (없으면 자동 폴백)."""
        paths = self.discover_paths()
        if not paths.install_dir:
            return None
        cells_dir = Path(paths.install_dir) / "jaum" / "cells"
        if not cells_dir.is_dir():
            return None

        candidates = [
            cells_dir / f"jaum-cell-{material}-{consonant}.png",
            cells_dir / f"jaum-cell-basic-{consonant}.png",
            cells_dir / f"jaum-cell-glow-pieup.png",
            cells_dir / f"jaum-cell-basic-ieung.png",
        ]
        for c in candidates:
            if c.is_file():
                return str(c)
        any_png = sorted(cells_dir.glob("*.png"))
        return str(any_png[0]) if any_png else None

    def get_jaum_prop_path(self, prop_name: str = "laptop") -> Optional[str]:
        paths = self.discover_paths()
        if not paths.install_dir:
            return None
        p = Path(paths.install_dir) / "jaum" / "props" / f"jaum-prop-{prop_name}.png"
        return str(p) if p.is_file() else None

    def load_jaum_motion(self, motion_name: str = "thinking") -> Optional[Dict[str, Any]]:
        """jaum-motion-{thinking|working|calling}.json 로드 및 캐시."""
        if motion_name in self._motions_cache:
            return self._motions_cache[motion_name]
        paths = self.discover_paths()
        if not paths.install_dir:
            return None
        p = Path(paths.install_dir) / "jaum" / "motions" / f"jaum-motion-{motion_name}.json"
        if not p.is_file():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
            self._motions_cache[motion_name] = data
            return data
        except Exception:
            return None

    def get_app_logo_path(self) -> Optional[str]:
        paths = self.discover_paths()
        if not paths.install_dir:
            return None
        logos_dir = Path(paths.install_dir) / "Logos"
        for name in ("Square150x150Logo.scale-200.png", "Logo.scale-200.png", "Square44x44Logo.scale-200.png"):
            p = logos_dir / name
            if p.is_file():
                return str(p)
        if logos_dir.is_dir():
            pngs = sorted(logos_dir.glob("*.png"))
            if pngs:
                return str(pngs[0])
        return None

    # ------------------------------------------------------------------
    # HTML 미니앱(html-artifact) 카탈로그 & 스냅샷 디코더
    # ------------------------------------------------------------------
    def _infer_html_title_and_category(self, html_text: str, file_hash: str) -> Tuple[str, str, str]:
        # 1) <title>
        m_title = re.search(r"<title[^>]*>(.*?)</title>", html_text, re.I | re.S)
        title = ""
        if m_title:
            title = re.sub(r"\s+", " ", m_title.group(1)).strip()
        # 2) <h1> / <h2> / header text
        if not title:
            for tag in ("h1", "h2", "header", "title"):
                m = re.search(rf"<{tag}[^>]*>(.*?)</{tag}>", html_text, re.I | re.S)
                if m:
                    clean = re.sub(r"<[^>]+>", " ", m.group(1))
                    clean = re.sub(r"\s+", " ", clean).strip()
                    if 1 < len(clean) <= 60:
                        title = clean
                        break
        # 3) 본문 주요 한글/영문 키워드로 유추
        body_match = re.search(r"<body[^>]*>(.*)", html_text, re.I | re.S)
        body_part = body_match.group(1)[:6000] if body_match else html_text[:6000]
        # 스크립트/스타일 제거 후 텍스트 미리보기 추출
        no_script = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", body_part, flags=re.I | re.S)
        plain = re.sub(r"<[^>]+>", " ", no_script)
        plain = re.sub(r"\s+", " ", plain).strip()

        if not title:
            for kw, label in [
                ("대화방", "멀티 대화방"),
                ("멀티 채팅", "멀티 채팅"),
                ("메모", "메모장"),
                ("노트", "노트"),
                ("문서", "문서 작성기"),
                ("일정", "일정 플래너"),
                ("보드", "프로젝트 보드"),
                ("채팅", "대화형 미니앱"),
            ]:
                if kw in html_text[:40000]:
                    title = label
                    break
        if not title:
            title = (plain[:32] + "...") if len(plain) > 32 else (plain or f"MiniApp-{file_hash[:8]}")

        # 카테고리 분류
        low = (title + " " + plain[:400]).lower()
        if any(k in low for k in ("문서", "작성", "보고서", "연구", "참고문헌", "초안")):
            cat = "문서·작성"
        elif any(k in low for k in ("재정", "가계부", "관리", "데이터", "체크", "보드")):
            cat = "관리·보드"
        elif any(k in low for k in ("채팅", "대화", "메모", "노트", "할일", "일정")):
            cat = "생산성·협업"
        else:
            cat = "인터랙티브 미니앱"

        return title, cat, plain[:180]

    def list_html_miniapps(self, deduplicate_by_size_and_title: bool = False) -> List[HtmlMiniApp]:
        """LocalCache/data/client-protocol/accounts/*/cache/html-artifact/files/ 내 HTML 미니앱 목록."""
        paths = self.discover_paths()
        if not paths.account_cache_dir:
            return []
        files_dir = Path(paths.account_cache_dir) / "cache" / "html-artifact" / "files"
        if not files_dir.is_dir():
            return []

        apps: List[HtmlMiniApp] = []
        seen_keys = set()
        entries = sorted(
            (p for p in files_dir.iterdir() if p.is_file()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for p in entries:
            try:
                head = p.read_bytes()[:512]
                if b"<html" not in head.lower() and b"<!doctype" not in head.lower():
                    continue
                text = p.read_text(encoding="utf-8", errors="replace")
                title, cat, snippet = self._infer_html_title_and_category(text, p.name)
                st = p.stat()
                if deduplicate_by_size_and_title:
                    # 제목 기준 최신 버전 1개만 유지 (사이드바에 구버전 중복 노출 방지)
                    key = title.strip().lower()
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                apps.append(HtmlMiniApp(
                    file_hash=p.name,
                    path=str(p),
                    title=title,
                    category=cat,
                    size_bytes=st.st_size,
                    modified_ts=st.st_mtime,
                    line_count=text.count("\n") + 1,
                    has_wide="data-wide" in head.decode("utf-8", errors="ignore"),
                    preview_snippet=snippet,
                ))
            except Exception:
                continue
        return apps

    def list_miniapp_snapshots(self) -> List[Dict[str, Any]]:
        """html-artifact/snapshots/의 스냅샷 목록 (UUID 프리픽스 + PNG 바이트 구조 파싱)."""
        paths = self.discover_paths()
        if not paths.account_cache_dir:
            return []
        snap_dir = Path(paths.account_cache_dir) / "cache" / "html-artifact" / "snapshots"
        if not snap_dir.is_dir():
            return []

        snaps: List[Dict[str, Any]] = []
        for p in sorted((x for x in snap_dir.iterdir() if x.is_file()), key=lambda x: x.stat().st_mtime, reverse=True):
            try:
                raw = p.read_bytes()
                idx = raw.find(PNG_MAGIC)
                if idx < 0:
                    continue
                uuid_prefix = raw[4:idx].decode("ascii", errors="ignore").strip("\x00")
                snaps.append({
                    "file_hash": p.name,
                    "path": str(p),
                    "snapshot_uuid": uuid_prefix,
                    "png_offset": idx,
                    "size_bytes": len(raw),
                    "modified_ts": p.stat().st_mtime,
                })
            except Exception:
                continue
        return snaps

    def extract_snapshot_png_bytes(self, snapshot_path: str) -> Optional[bytes]:
        """스냅샷 파일에서 순수 PNG 바이너리만 추출."""
        try:
            raw = Path(snapshot_path).read_bytes()
            idx = raw.find(PNG_MAGIC)
            if idx >= 0:
                return raw[idx:]
        except Exception:
            pass
        return None

    def export_miniapp_html(self, file_hash_or_path: str, out_path: str) -> str:
        """캐시된 HTML 미니앱을 단독 실행 가능한 .html 파일로 내보내기."""
        src = Path(file_hash_or_path)
        if not src.is_file():
            paths = self.discover_paths()
            if paths.account_cache_dir:
                cand = Path(paths.account_cache_dir) / "cache" / "html-artifact" / "files" / file_hash_or_path
                if cand.is_file():
                    src = cand
        if not src.is_file():
            raise FileNotFoundError(f"미니앱 파일을 찾을 수 없습니다: {file_hash_or_path}")
        dst = Path(out_path)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        return str(dst)

    # ------------------------------------------------------------------
    # 피클 채팅 생성/수신 파일 (chat-files/) & 썸네일
    # ------------------------------------------------------------------
    def list_chat_files(self) -> List[ChatFileItem]:
        paths = self.discover_paths()
        if not paths.account_cache_dir:
            return []
        cf_dir = Path(paths.account_cache_dir) / "cache" / "chat-files"
        if not cf_dir.is_dir():
            return []

        items: List[ChatFileItem] = []
        for p in cf_dir.rglob("*"):
            if p.is_file():
                try:
                    st = p.stat()
                    items.append(ChatFileItem(
                        file_hash=p.parent.name,
                        name=p.name,
                        path=str(p),
                        ext=p.suffix.lower().lstrip("."),
                        size_bytes=st.st_size,
                        modified_ts=st.st_mtime,
                    ))
                except Exception:
                    continue
        items.sort(key=lambda x: x.modified_ts, reverse=True)
        return items

    def list_thumbnails(self, limit: int = 60) -> List[Dict[str, Any]]:
        paths = self.discover_paths()
        if not paths.account_cache_dir:
            return []
        th_dir = Path(paths.account_cache_dir) / "cache" / "thumbnails"
        if not th_dir.is_dir():
            return []
        files = sorted(
            (p for p in th_dir.iterdir() if p.is_file() and p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        return [
            {"name": p.name, "path": str(p), "size_bytes": p.stat().st_size, "modified_ts": p.stat().st_mtime}
            for p in files[:limit]
        ]

    # ------------------------------------------------------------------
    # UI 스키마 정의 (ui-definitions/account.json)
    # ------------------------------------------------------------------
    def list_ui_screens(self) -> List[Dict[str, Any]]:
        paths = self.discover_paths()
        if not paths.ui_definitions_dir:
            return []
        acc_json = Path(paths.ui_definitions_dir) / "account.json"
        if not acc_json.is_file():
            return []
        try:
            data = json.loads(acc_json.read_text(encoding="utf-8", errors="replace"))
            chunks = data.get("chunks") or []
            return [
                {
                    "id": c.get("id", ""),
                    "hash": c.get("hash", ""),
                    "components": c.get("components") or [],
                }
                for c in chunks
            ]
        except Exception:
            return []

    def get_full_inventory(self) -> Dict[str, Any]:
        """피클의 모든 가용 자원 현황 요약."""
        paths = self.discover_paths()
        miniapps = self.list_html_miniapps()
        unique_miniapps = self.list_html_miniapps(deduplicate_by_size_and_title=True)
        snapshots = self.list_miniapp_snapshots()
        chat_files = self.list_chat_files()
        jaum = self.list_jaum_assets()
        screens = self.list_ui_screens()
        tints = self.get_theme_tints()
        tab_order = self.get_tab_order()
        return {
            "package": asdict(paths),
            "theme_tints": tints,
            "tab_order": tab_order,
            "counts": {
                "html_miniapps_total": len(miniapps),
                "html_miniapps_unique": len(unique_miniapps),
                "miniapp_snapshots": len(snapshots),
                "chat_files": len(chat_files),
                "jaum_cells": jaum.get("cell_count", 0),
                "jaum_matcaps": jaum.get("matcap_count", 0),
                "jaum_motions": jaum.get("motion_count", 0),
                "jaum_props": jaum.get("prop_count", 0),
                "ui_screens": len(screens),
            },
            "jaum_materials": jaum.get("materials", []),
            "chat_files_preview": [asdict(f) for f in chat_files[:15]],
            "miniapps_preview": [asdict(m) for m in unique_miniapps[:15]],
        }


class PickleKnowledgeDB:
    """
    로컬 영구 기억 & FTS5 전문 검색 DB (histories/pickle_super_agent.db).
    피클 앱의 SQLCipher DB 경계를 존중하면서, 슈퍼 에이전트를 통해 생성·동기화된
    모든 대화·합의·아티팩트 지식을 0.01초 내 전문 검색 및 RAG 컨텍스트로 제공.
    """

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = Path(db_path or DEFAULT_DB_PATH)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    mode TEXT NOT NULL,
                    role TEXT NOT NULL,
                    sender TEXT NOT NULL,
                    content TEXT NOT NULL,
                    attachments_json TEXT DEFAULT '[]',
                    latency_sec REAL DEFAULT 0.0,
                    source TEXT DEFAULT 'super_agent',
                    external_id TEXT DEFAULT ''
                );

                CREATE UNIQUE INDEX IF NOT EXISTS idx_conv_external
                ON conversations(source, external_id)
                WHERE external_id != '';

                CREATE VIRTUAL TABLE IF NOT EXISTS conversations_fts USING fts5(
                    sender, content, mode,
                    content='conversations', content_rowid='id'
                );

                CREATE TRIGGER IF NOT EXISTS conv_ai AFTER INSERT ON conversations BEGIN
                    INSERT INTO conversations_fts(rowid, sender, content, mode)
                    VALUES (new.id, new.sender, new.content, new.mode);
                END;

                CREATE TRIGGER IF NOT EXISTS conv_ad AFTER DELETE ON conversations BEGIN
                    INSERT INTO conversations_fts(conversations_fts, rowid, sender, content, mode)
                    VALUES ('delete', old.id, old.sender, old.content, old.mode);
                END;

                CREATE TABLE IF NOT EXISTS threads (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    pinned INTEGER DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS kv_prefs (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );
                """
            )
            # 기본 대화방 1개 보장
            row = conn.execute("SELECT COUNT(*) FROM threads").fetchone()
            if row and row[0] == 0:
                now = time.time()
                conn.execute(
                    "INSERT INTO threads(id, title, pinned, created_at, updated_at) VALUES (?, ?, 1, ?, ?)",
                    ("main", "기본 채팅", now, now),
                )

    def list_threads(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT t.id, t.title, t.pinned, t.created_at, t.updated_at,
                       (SELECT COUNT(*) FROM conversations c WHERE c.session_id = t.id) AS msg_count,
                       (SELECT content FROM conversations c WHERE c.session_id = t.id ORDER BY c.id DESC LIMIT 1) AS last_preview
                FROM threads t
                ORDER BY t.pinned DESC, t.updated_at DESC
                """
            ).fetchall()
        res = []
        for r in rows:
            d = dict(r)
            d["last_preview"] = (d.get("last_preview") or "").replace("\n", " ")[:60]
            res.append(d)
        return res

    def create_thread(self, thread_id: str, title: str) -> Dict[str, Any]:
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO threads(id, title, pinned, created_at, updated_at) VALUES (?, ?, 0, ?, ?)",
                (thread_id, title.strip() or "새 대화", now, now),
            )
        return {"id": thread_id, "title": title.strip() or "새 대화", "pinned": 0, "updated_at": now}

    def rename_thread(self, thread_id: str, new_title: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE threads SET title=?, updated_at=? WHERE id=?",
                (new_title.strip() or "대화", time.time(), thread_id),
            )

    def delete_thread(self, thread_id: str) -> bool:
        if thread_id == "main":
            return False
        with self._connect() as conn:
            conn.execute("DELETE FROM conversations WHERE session_id=?", (thread_id,))
            conn.execute("DELETE FROM threads WHERE id=?", (thread_id,))
        return True

    def touch_thread(self, thread_id: str, auto_title: Optional[str] = None) -> None:
        now = time.time()
        with self._connect() as conn:
            row = conn.execute("SELECT title FROM threads WHERE id=?", (thread_id,)).fetchone()
            if not row:
                title = (auto_title[:24].strip() if auto_title else "대화") or "대화"
                conn.execute(
                    "INSERT INTO threads(id, title, pinned, created_at, updated_at) VALUES (?, ?, 0, ?, ?)",
                    (thread_id, title, now, now),
                )
            else:
                if auto_title and row["title"] in ("새 대화", "New Chat"):
                    clean = re.sub(r"\s+", " ", auto_title).strip()[:26]
                    conn.execute("UPDATE threads SET title=?, updated_at=? WHERE id=?", (clean, now, thread_id))
                else:
                    conn.execute("UPDATE threads SET updated_at=? WHERE id=?", (now, thread_id))

    def add_message(
        self,
        session_id: str,
        mode: str,
        role: str,
        sender: str,
        content: str,
        attachments: Optional[List[str]] = None,
        latency_sec: float = 0.0,
        source: str = "super_agent",
        external_id: str = "",
    ) -> int:
        att_json = json.dumps(attachments or [], ensure_ascii=False)
        with self._connect() as conn:
            if external_id:
                row = conn.execute(
                    "SELECT id FROM conversations WHERE source=? AND external_id=?",
                    (source, external_id),
                ).fetchone()
                if row:
                    return int(row["id"])
            cur = conn.execute(
                """
                INSERT INTO conversations
                (session_id, created_at, mode, role, sender, content, attachments_json, latency_sec, source, external_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (session_id, time.time(), mode, role, sender, content, att_json, latency_sec, source, external_id),
            )
            msg_id = int(cur.lastrowid)
        self.touch_thread(session_id, auto_title=content if role == "user" else None)
        return msg_id

    def recent_messages(self, limit: int = 40, session_id: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            if session_id:
                rows = conn.execute(
                    "SELECT * FROM conversations WHERE session_id=? ORDER BY id DESC LIMIT ?",
                    (session_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM conversations ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def search_fts(self, query: str, limit: int = 20) -> List[Dict[str, Any]]:
        q = (query or "").strip()
        if not q:
            return self.recent_messages(limit=limit)
        with self._connect() as conn:
            # FTS5 특수문자 이스케이프 후 검색, 실패 시 LIKE 폴백
            safe_tokens = [f'"{tok}"' for tok in re.findall(r"[0-9A-Za-z가-힣_]+", q) if tok]
            if safe_tokens:
                fts_q = " OR ".join(safe_tokens)
                try:
                    rows = conn.execute(
                        """
                        SELECT c.* FROM conversations c
                        JOIN conversations_fts f ON c.id = f.rowid
                        WHERE conversations_fts MATCH ?
                        ORDER BY rank, c.id DESC
                        LIMIT ?
                        """,
                        (fts_q, limit),
                    ).fetchall()
                    if rows:
                        return [dict(r) for r in rows]
                except Exception:
                    pass
            like = f"%{q}%"
            rows = conn.execute(
                "SELECT * FROM conversations WHERE content LIKE ? OR sender LIKE ? ORDER BY id DESC LIMIT ?",
                (like, like, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def build_rag_context(self, query: str, max_items: int = 5, max_chars: int = 3500) -> str:
        """현재 질의와 관련된 과거 기억을 FTS5에서 추출해 컨텍스트 블록으로 구성."""
        hits = self.search_fts(query, limit=max_items)
        if not hits:
            return ""
        parts: List[str] = []
        total = 0
        for h in hits:
            ts = time.strftime("%Y-%m-%d %H:%M", time.localtime(h["created_at"]))
            snippet = h["content"][:650].replace("\n", " ")
            line = f"- [{ts} | {h['sender']} | {h['mode']}] {snippet}"
            if total + len(line) > max_chars:
                break
            parts.append(line)
            total += len(line)
        if not parts:
            return ""
        return "[로컬 영구 기억(RAG) 참고 기록]\n" + "\n".join(parts)

    def get_stats(self) -> Dict[str, Any]:
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
            synced = conn.execute("SELECT COUNT(*) FROM conversations WHERE source='pickle_sync'").fetchone()[0]
            sessions = conn.execute("SELECT COUNT(DISTINCT session_id) FROM conversations").fetchone()[0]
        return {"total_messages": total, "synced_messages": synced, "sessions": sessions}

    def set_pref(self, key: str, value: Any) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO kv_prefs(key, value, updated_at) VALUES (?, ?, ?)",
                (key, json.dumps(value, ensure_ascii=False), time.time()),
            )

    def get_pref(self, key: str, default: Any = None) -> Any:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM kv_prefs WHERE key=?", (key,)).fetchone()
            if row:
                try:
                    return json.loads(row["value"])
                except Exception:
                    return default
        return default


def export_markdown_to_docx(markdown_text: str, out_path: str, title: str = "Pickle Studio Document") -> str:
    """
    외부 라이브러리 없이 표준 zipfile + OOXML로 깔끔한 Word(.docx) 문서 생성.
    제목(#/##/###), 목록(- / * / 1.), 볼드(**text**), 코드블록을 정식 Word 스타일로 변환.
    """
    import zipfile
    from xml.sax.saxutils import escape as xml_escape

    def _runs_xml(line: str, force_bold: bool = False, size_half_pt: int = 21, color_hex: str = "1A1C1E", font: str = "Malgun Gothic") -> str:
        tokens = re.split(r"(\*\*[^*]+\*\*)", line)
        out = []
        for tok in tokens:
            if not tok:
                continue
            is_bold = force_bold
            txt = tok
            if tok.startswith("**") and tok.endswith("**") and len(tok) > 4:
                is_bold = True
                txt = tok[2:-2]
            b_tag = "<w:b/>" if is_bold else ""
            out.append(
                f'<w:r><w:rPr><w:rFonts w:ascii="{font}" w:hAnsi="{font}" w:eastAsia="{font}"/>'
                f'{b_tag}<w:color w:val="{color_hex}"/><w:sz w:val="{size_half_pt}"/></w:rPr>'
                f'<w:t xml:space="preserve">{xml_escape(txt)}</w:t></w:r>'
            )
        return "".join(out)

    paras: List[str] = []
    # 문서 타이틀 헤더
    paras.append(
        f'<w:p><w:pPr><w:spacing w:after="200"/></w:pPr>'
        f'{_runs_xml(title, force_bold=True, size_half_pt=34, color_hex="101114")}</w:p>'
    )

    in_code = False
    for raw_line in (markdown_text or "").replace("\r\n", "\n").split("\n"):
        s = raw_line.strip()
        if s.startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            paras.append(
                f'<w:p><w:pPr><w:shd w:val="clear" w:color="auto" w:fill="F3F4F6"/>'
                f'<w:spacing w:before="20" w:after="20"/><w:ind w:left="240"/></w:pPr>'
                f'{_runs_xml(raw_line, size_half_pt=18, color_hex="1F2937", font="Consolas")}</w:p>'
            )
            continue
        if not s:
            paras.append('<w:p><w:pPr><w:spacing w:after="80"/></w:pPr></w:p>')
            continue
        if s.startswith("### "):
            paras.append(
                f'<w:p><w:pPr><w:spacing w:before="180" w:after="80"/></w:pPr>'
                f'{_runs_xml(s[4:], force_bold=True, size_half_pt=24, color_hex="1E293B")}</w:p>'
            )
        elif s.startswith("## "):
            paras.append(
                f'<w:p><w:pPr><w:spacing w:before="220" w:after="100"/></w:pPr>'
                f'{_runs_xml(s[3:], force_bold=True, size_half_pt=28, color_hex="101114")}</w:p>'
            )
        elif s.startswith("# "):
            paras.append(
                f'<w:p><w:pPr><w:spacing w:before="240" w:after="120"/></w:pPr>'
                f'{_runs_xml(s[2:], force_bold=True, size_half_pt=32, color_hex="101114")}</w:p>'
            )
        elif re.match(r"^[-*•]\s+", s):
            body = re.sub(r"^[-*•]\s+", "", s)
            paras.append(
                f'<w:p><w:pPr><w:ind w:left="360"/><w:spacing w:after="60"/></w:pPr>'
                f'{_runs_xml("• " + body, size_half_pt=21)}</w:p>'
            )
        else:
            paras.append(
                f'<w:p><w:pPr><w:spacing w:after="100" w:line="320" w:lineRule="auto"/></w:pPr>'
                f'{_runs_xml(s, size_half_pt=21)}</w:p>'
            )

    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f'<w:body>{"".join(paras)}<w:sectPr/></w:body></w:document>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '</Types>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '</Relationships>'
    )
    dst = Path(out_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", doc_xml)
    return str(dst)


_RESOURCE_ENGINE: Optional[PickleResourceEngine] = None


def get_pickle_resource_engine() -> PickleResourceEngine:
    global _RESOURCE_ENGINE
    if _RESOURCE_ENGINE is None:
        _RESOURCE_ENGINE = PickleResourceEngine()
    return _RESOURCE_ENGINE


if __name__ == "__main__":
    eng = get_pickle_resource_engine()
    print(json.dumps(eng.get_full_inventory(), ensure_ascii=False, indent=2))
