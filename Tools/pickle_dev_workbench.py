#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=============================================================================
Pickle Developer Workbench Engine (Tools/pickle_dev_workbench.py)
=============================================================================
역할 (2단계 — GUI 코딩 에이전트 워크벤치):
  1. 로컬 프로젝트 폴더 연결: 안전한 파일 트리 스캔, 파일 읽기, Git 상태/Diff 조회.
  2. 에이전트 도구 프로토콜 (<pickle_action> JSON 블록) 생성 지침 & 파서.
  3. 인라인 승인 카드용 안전한 로컬 실행기:
     - 경로 탈출(Path Traversal) 원천 차단 (선택된 프로젝트 폴더 내부만 허용)
     - 파일 쓰기/편집 전 자동 백업(.pickle_backups/) 생성 및 1클릭 되돌리기
     - 명령 실행(PowerShell) 타임아웃(45s) 및 출력 크기 제한
=============================================================================
"""

import os
import re
import sys
import json
import time
import shutil
import difflib
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


IGNORE_DIRS = {
    ".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache",
    ".ruff_cache", ".mypy_cache", "dist", "build", "release", ".pickle_backups",
    ".idea", ".vscode", "target", "bin", "obj",
}
TEXT_EXTS = {
    ".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".css", ".scss", ".json",
    ".md", ".txt", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".xml", ".sql",
    ".sh", ".ps1", ".bat", ".cmd", ".c", ".cpp", ".h", ".hpp", ".rs", ".go",
    ".java", ".kt", ".swift", ".iss", ".spec", ".env.example", ".gitignore",
}

ACTION_TAG_RE = re.compile(r"<pickle_action>\s*(\{[\s\S]*?\})\s*</pickle_action>", re.IGNORECASE)


DEV_AGENT_SYSTEM_PROMPT = """[개발자 워크벤치 모드 활성화]
당신은 연결된 로컬 프로젝트 폴더에서 파일 수정과 명령 실행을 제안할 수 있는 시니어 소프트웨어 엔지니어 에이전트입니다.
사용자의 요청을 수행하기 위해 실제 파일 생성·수정 또는 터미널 명령 실행이 필요하면, 설명과 함께 아래 형식의 액션 블록을 출력하세요.
(사용자가 UI의 승인 카드에서 [승인 및 실행] 버튼을 눌러야 실제로 실행됩니다.)

1) 파일 생성 또는 전체 덮어쓰기:
<pickle_action>
{"type": "write_file", "path": "상대경로/파일명.py", "summary": "변경 요약", "content": "전체 파일 내용"}
</pickle_action>

2) 파일 부분 수정 (고유 텍스트 치환):
<pickle_action>
{"type": "edit_file", "path": "상대경로/파일명.py", "summary": "수정 요약", "target": "기존 코드 조각", "replacement": "새 코드 조각"}
</pickle_action>

3) 터미널 명령 실행 (테스트, 빌드, 린트 등):
<pickle_action>
{"type": "run_command", "command": "pytest -q", "summary": "단위 테스트 실행"}
</pickle_action>
"""


def _safe_resolve(workspace: Path, rel_path: str) -> Path:
    ws = workspace.resolve()
    cand = (ws / rel_path).resolve()
    try:
        cand.relative_to(ws)
    except ValueError as e:
        raise PermissionError(f"보안 차단: 프로젝트 폴더 외부 경로에는 접근할 수 없습니다 ({rel_path})") from e
    return cand


def scan_project_tree(workspace_dir: str, max_files: int = 160) -> Dict[str, Any]:
    ws = Path(workspace_dir).resolve()
    if not ws.is_dir():
        return {"ok": False, "error": "유효한 폴더가 아닙니다."}

    files: List[Dict[str, Any]] = []
    for root, dirs, filenames in os.walk(ws):
        dirs[:] = sorted(d for d in dirs if d not in IGNORE_DIRS and not d.startswith("."))
        for fn in sorted(filenames):
            if len(files) >= max_files:
                break
            full = Path(root) / fn
            rel = str(full.relative_to(ws)).replace("\\", "/")
            try:
                sz = full.stat().st_size
            except Exception:
                sz = 0
            files.append({
                "rel": rel,
                "name": fn,
                "ext": full.suffix.lower(),
                "size": sz,
                "is_text": full.suffix.lower() in TEXT_EXTS or fn.lower() in ("dockerfile", "makefile", "readme", "license"),
            })
        if len(files) >= max_files:
            break

    git_branch = ""
    git_dirty = 0
    if (ws / ".git").exists():
        try:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = subprocess.SW_HIDE
            kw = {"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace", "timeout": 4, "cwd": str(ws), "creationflags": subprocess.CREATE_NO_WINDOW, "startupinfo": si}
            b = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], **kw)
            git_branch = (b.stdout or "").strip()
            s = subprocess.run(["git", "status", "--porcelain"], **kw)
            git_dirty = len([ln for ln in (s.stdout or "").splitlines() if ln.strip()])
        except Exception:
            pass

    return {
        "ok": True,
        "workspace": str(ws),
        "name": ws.name,
        "file_count": len(files),
        "files": files,
        "git_branch": git_branch,
        "git_dirty": git_dirty,
    }


def read_project_file(workspace_dir: str, rel_path: str, max_chars: int = 16000) -> Dict[str, Any]:
    ws = Path(workspace_dir).resolve()
    target = _safe_resolve(ws, rel_path)
    if not target.is_file():
        return {"ok": False, "error": f"파일을 찾을 수 없습니다: {rel_path}"}
    txt = target.read_text(encoding="utf-8", errors="replace")
    truncated = len(txt) > max_chars
    return {
        "ok": True,
        "rel": rel_path.replace("\\", "/"),
        "content": txt[:max_chars] + ("\n# ... (truncated)" if truncated else ""),
        "size": target.stat().st_size,
        "lines": txt.count("\n") + 1,
    }


def build_project_context_block(workspace_dir: str, pinned_rel_paths: Optional[List[str]] = None) -> str:
    tree = scan_project_tree(workspace_dir, max_files=80)
    if not tree.get("ok"):
        return ""
    lines = [
        f"[연결된 프로젝트 워크스페이스: {tree['name']} ({tree['workspace']})]",
        f"Git 브랜치: {tree.get('git_branch') or '없음'} (수정 {tree.get('git_dirty', 0)}건)",
        "파일 구조:",
        "\n".join(f"  - {f['rel']}" for f in tree["files"][:60]),
    ]
    if pinned_rel_paths:
        lines.append("\n[선택된 핵심 파일 내용]")
        for rp in pinned_rel_paths[:6]:
            r = read_project_file(workspace_dir, rp, max_chars=5500)
            if r.get("ok"):
                lines.append(f"### {r['rel']}\n```\n{r['content']}\n```")
    return "\n".join(lines)


def parse_actions_from_response(text: str, workspace_dir: Optional[str] = None) -> List[Dict[str, Any]]:
    """AI 응답에서 <pickle_action>{...}</pickle_action> 블록을 추출하고 미리보기 Diff 생성."""
    actions: List[Dict[str, Any]] = []
    ws = Path(workspace_dir).resolve() if workspace_dir and os.path.isdir(workspace_dir) else None

    for idx, match in enumerate(ACTION_TAG_RE.finditer(text or "")):
        raw_json = match.group(1).strip()
        try:
            obj = json.loads(raw_json)
        except Exception:
            continue
        if not isinstance(obj, dict) or not obj.get("type"):
            continue

        act: Dict[str, Any] = {
            "action_id": f"act_{idx}_{int(time.time() * 1000) % 100000}",
            "type": str(obj.get("type")),
            "summary": str(obj.get("summary") or obj.get("path") or obj.get("command") or "작업"),
            "path": str(obj.get("path") or ""),
            "command": str(obj.get("command") or ""),
            "content": obj.get("content"),
            "target": obj.get("target"),
            "replacement": obj.get("replacement"),
            "diff_preview": "",
        }

        # Diff 미리보기 생성
        if ws and act["path"] and act["type"] in ("write_file", "edit_file"):
            try:
                p = _safe_resolve(ws, act["path"])
                old_txt = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""
                if act["type"] == "write_file":
                    new_txt = str(act.get("content") or "")
                else:
                    tgt = str(act.get("target") or "")
                    rep = str(act.get("replacement") or "")
                    new_txt = old_txt.replace(tgt, rep, 1) if tgt and tgt in old_txt else old_txt
                diff_lines = list(difflib.unified_diff(
                    old_txt.splitlines(), new_txt.splitlines(),
                    fromfile=f"a/{act['path']}", tofile=f"b/{act['path']}", lineterm="", n=2
                ))
                act["diff_preview"] = "\n".join(diff_lines[:80])
            except Exception as e:
                act["diff_preview"] = f"[경로 검증 경고: {e}]"
        actions.append(act)
    return actions


def execute_approved_action(workspace_dir: str, action: Dict[str, Any]) -> Dict[str, Any]:
    """사용자가 승인한 액션을 워크스페이스 내부에서 안전하게 실행."""
    ws = Path(workspace_dir).resolve()
    if not ws.is_dir():
        return {"ok": False, "error": "프로젝트 폴더가 연결되어 있지 않습니다."}

    atype = str(action.get("type") or "")
    backup_dir = ws / ".pickle_backups"

    if atype in ("write_file", "edit_file"):
        rel = str(action.get("path") or "").strip()
        if not rel:
            return {"ok": False, "error": "파일 경로가 비어 있습니다."}
        target = _safe_resolve(ws, rel)

        # 자동 백업 생성
        backup_path = ""
        if target.is_file():
            backup_dir.mkdir(parents=True, exist_ok=True)
            ts = time.strftime("%Y%m%d_%H%M%S")
            safe_name = rel.replace("/", "_").replace("\\", "_")
            bp = backup_dir / f"{ts}_{safe_name}.bak"
            shutil.copy2(target, bp)
            backup_path = str(bp)

        if atype == "write_file":
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(str(action.get("content") or ""), encoding="utf-8")
            return {"ok": True, "type": atype, "path": rel, "backup": backup_path, "output": f"파일 저장 완료: {rel}"}

        if atype == "edit_file":
            if not target.is_file():
                return {"ok": False, "error": f"수정할 파일이 존재하지 않습니다: {rel}"}
            old_txt = target.read_text(encoding="utf-8", errors="replace")
            tgt = str(action.get("target") or "")
            rep = str(action.get("replacement") or "")
            if not tgt or tgt not in old_txt:
                return {"ok": False, "error": f"파일에서 대상 코드 조각을 찾지 못했습니다 ({rel})."}
            new_txt = old_txt.replace(tgt, rep, 1)
            target.write_text(new_txt, encoding="utf-8")
            return {"ok": True, "type": atype, "path": rel, "backup": backup_path, "output": f"코드 패치 완료: {rel}"}

    if atype == "run_command":
        cmd = str(action.get("command") or "").strip()
        if not cmd:
            return {"ok": False, "error": "실행할 명령어가 비어 있습니다."}
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = subprocess.SW_HIDE
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", cmd],
                cwd=str(ws),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=45,
                creationflags=subprocess.CREATE_NO_WINDOW,
                startupinfo=si,
            )
            combined = ((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
            if len(combined) > 8000:
                combined = combined[:8000] + "\n... (출력 생략됨)"
            return {
                "ok": proc.returncode == 0,
                "type": atype,
                "exit_code": proc.returncode,
                "output": combined or f"(종료 코드 {proc.returncode}, 출력 없음)",
            }
        except subprocess.TimeoutExpired:
            return {"ok": False, "type": atype, "error": "명령 실행 시간 초과 (45초)"}
        except Exception as e:
            return {"ok": False, "type": atype, "error": str(e)}

    return {"ok": False, "error": f"지원하지 않는 액션 유형: {atype}"}


def get_git_diff_summary(workspace_dir: str) -> str:
    ws = Path(workspace_dir).resolve()
    if not (ws / ".git").exists():
        return "이 폴더는 Git 저장소가 아닙니다."
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = subprocess.SW_HIDE
    kw = {"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace", "timeout": 8, "cwd": str(ws), "creationflags": subprocess.CREATE_NO_WINDOW, "startupinfo": si}
    st = subprocess.run(["git", "status", "-s"], **kw)
    df = subprocess.run(["git", "diff", "--stat"], **kw)
    diff_body = subprocess.run(["git", "diff"], **kw)
    out = f"=== git status ===\n{st.stdout.strip() or '(clean)'}\n\n=== git diff --stat ===\n{df.stdout.strip()}\n\n=== git diff ===\n{diff_body.stdout[:9000]}"
    return out.strip()
