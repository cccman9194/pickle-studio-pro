#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=============================================================================
Pickle Mini-App Factory (Tools/pickle_app_factory.py)
=============================================================================
역할 (3단계 — 피클 미니앱 → 독립 Windows 데스크톱 앱 1클릭 공장):
  피클이 만든 HTML 미니앱을 두 가지 방식으로 독립 데스크톱 앱으로 패키징:
  1) 즉시 독립 앱 생성 (Instant Native Desktop App — 0.5초 완료, 모든 PC 100% 지원):
     - 미니앱 HTML에 네이티브 브릿지 API(`window.PickleNative`: 로컬 파일 저장,
       영구 SQLite KV 저장소, Word .docx 내보내기)를 자동 주입.
     - `PickleStudioPro.exe --run-app "<앱.html>" --app-title "<이름>"`을 호출하는
       독립 실행 폴더 + 커스텀 아이콘 Windows 바로가기(`.lnk`) + `.bat` 런처 생성!
     - 별도 Python/PyInstaller 설치 없이도 독립된 창·독립된 작업표시줄·독립된 로컬 DB로 실행!
  2) 단독 EXE 컴파일 (Standalone EXE — PyInstaller 설치 환경 지원):
     - 독립 Python PyQt6+QWebEngineView 런처 + `.spec` 생성 후 PyInstaller 자동 빌드.
=============================================================================
"""

import os
import re
import sys
import json
import time
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, Optional

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from pickle_resource_engine import get_app_root, get_resource_base


NATIVE_BRIDGE_INJECT_SNIPPET = """
<!-- Pickle Studio App Factory Native Bridge -->
<script src="qrc:///qtwebchannel/qwebchannel.js"></script>
<script>
(function(){
  if (window.PickleNative) return;
  let _nat = null;
  const _ready = new Promise(resolve => {
    if (typeof qt !== 'undefined' && qt.webChannelTransport) {
      new QWebChannel(qt.webChannelTransport, ch => {
        _nat = ch.objects.appNative || null;
        resolve(_nat);
      });
    } else {
      resolve(null);
    }
  });
  window.PickleNative = {
    isNative: true,
    async saveTextFile(defaultName, content) {
      const b = await _ready;
      if (b) return b.saveTextFile(defaultName, String(content || ''));
    },
    async exportDocx(title, markdown) {
      const b = await _ready;
      if (b) return b.exportDocx(String(title || 'Document'), String(markdown || ''));
    },
    async kvSet(key, value) {
      const b = await _ready;
      if (b) b.kvSet(String(key), JSON.stringify(value));
      else localStorage.setItem('pk_' + key, JSON.stringify(value));
    },
    async kvGet(key) {
      const b = await _ready;
      if (b) {
        return new Promise(res => b.kvGet(String(key), raw => {
          try { res(raw ? JSON.parse(raw) : null); } catch { res(null); }
        }));
      }
      try { return JSON.parse(localStorage.getItem('pk_' + key) || 'null'); } catch { return null; }
    }
  };
})();
</script>
"""


def _inject_native_bridge(html_text: str, app_title: str) -> str:
    # <title> 보정
    if "<title>" not in html_text.lower():
        html_text = re.sub(r"(<head[^>]*>)", rf"\1\n<title>{app_title}</title>", html_text, count=1, flags=re.I)
    if "Pickle Studio App Factory Native Bridge" not in html_text:
        if "</head>" in html_text.lower():
            html_text = re.sub(r"</head>", NATIVE_BRIDGE_INJECT_SNIPPET + "\n</head>", html_text, count=1, flags=re.I)
        else:
            html_text = NATIVE_BRIDGE_INJECT_SNIPPET + "\n" + html_text
    return html_text


def _create_windows_shortcut(lnk_path: Path, target_path: str, arguments: str, icon_path: str, work_dir: str) -> bool:
    if sys.platform != "win32":
        return False
    ps = (
        f"$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut('{str(lnk_path).replace(chr(39), chr(39)*2)}'); "
        f"$sc.TargetPath = '{target_path.replace(chr(39), chr(39)*2)}'; "
        f"$sc.Arguments = '{arguments.replace(chr(39), chr(39)*2)}'; "
        f"$sc.WorkingDirectory = '{work_dir.replace(chr(39), chr(39)*2)}'; "
        f"if (Test-Path '{icon_path.replace(chr(39), chr(39)*2)}') {{ $sc.IconLocation = '{icon_path.replace(chr(39), chr(39)*2)}' }}; "
        f"$sc.Save()"
    )
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = subprocess.SW_HIDE
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True, text=True, timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW, startupinfo=si,
        )
        return proc.returncode == 0
    except Exception:
        return False


def build_miniapp_package(
    source_html_path: str,
    app_name: str,
    output_parent_dir: str,
    width: int = 1120,
    height: int = 760,
    create_desktop_shortcut: bool = True,
    compile_standalone_exe: bool = False,
    status_callback: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """
    피클 HTML 미니앱을 독립 Windows 데스크톱 앱으로 빌드.
    """
    emit = status_callback or (lambda _m: None)
    src = Path(source_html_path)
    if not src.is_file():
        return {"ok": False, "error": f"원본 미니앱 HTML을 찾을 수 없습니다: {source_html_path}"}

    safe_name = re.sub(r'[\\/:*?"<>|]+', "_", (app_name or "PickleMiniApp").strip())[:48] or "PickleMiniApp"
    app_dir = Path(output_parent_dir) / safe_name
    app_dir.mkdir(parents=True, exist_ok=True)

    emit("네이티브 브릿지 주입 및 앱 패키지 생성 중...")
    raw_html = src.read_text(encoding="utf-8", errors="replace")
    enhanced_html = _inject_native_bridge(raw_html, app_name or safe_name)
    html_out = app_dir / "app.html"
    html_out.write_text(enhanced_html, encoding="utf-8")

    # 메타 매니페스트 저장
    meta = {
        "name": app_name or safe_name,
        "slug": safe_name,
        "width": int(width),
        "height": int(height),
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "entry": "app.html",
    }
    (app_dir / "app.manifest.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    # 아이콘 복사
    icon_out = app_dir / "app.ico"
    for cand in (
        get_resource_base() / "assets" / "pickle_studio_pro.ico",
        get_app_root() / "assets" / "pickle_studio_pro.ico",
    ):
        if cand.is_file():
            shutil.copy2(cand, icon_out)
            break

    # 런타임 호스트 결정 (frozen EXE 또는 pythonw)
    if getattr(sys, "frozen", False):
        host_exe = str(Path(sys.executable).resolve())
        args_str = f'--run-app "{html_out}" --app-title "{app_name or safe_name}" --app-size {width}x{height}'
        bat_cmd = f'@echo off\nstart "" "{host_exe}" {args_str}\n'
    else:
        pyw = str(Path(sys.executable).with_name("pythonw.exe"))
        if not os.path.isfile(pyw):
            pyw = sys.executable
        main_script = str((get_app_root() / "pickle_super_agent.py").resolve())
        host_exe = pyw
        args_str = f'"{main_script}" --run-app "{html_out}" --app-title "{app_name or safe_name}" --app-size {width}x{height}'
        bat_cmd = f'@echo off\nstart "" "{host_exe}" {args_str}\n'

    bat_path = app_dir / f"Run_{safe_name}.bat"
    bat_path.write_text(bat_cmd, encoding="utf-8")

    # 앱 폴더 바로가기 + 선택적 바탕화면 바로가기 생성
    lnk_in_dir = app_dir / f"{safe_name}.lnk"
    _create_windows_shortcut(lnk_in_dir, host_exe, args_str, str(icon_out), str(app_dir))

    desktop_lnk = ""
    if create_desktop_shortcut:
        desk = Path.home() / "Desktop"
        if desk.is_dir():
            dl = desk / f"{safe_name}.lnk"
            if _create_windows_shortcut(dl, host_exe, args_str, str(icon_out), str(app_dir)):
                desktop_lnk = str(dl)

    # 선택적: PyInstaller 단독 EXE 빌드 (개발자 환경)
    exe_built = ""
    exe_note = ""
    if compile_standalone_exe:
        emit("단독 실행 파일(.exe) 생성 준비 중...")
        launcher_py = app_dir / "standalone_launcher.py"
        launcher_py.write_text(
            f'''import sys, os
from pathlib import Path
from PyQt6.QtCore import QUrl
from PyQt6.QtGui import QIcon, QColor
from PyQt6.QtWidgets import QApplication, QMainWindow
from PyQt6.QtWebEngineWidgets import QWebEngineView

BASE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
app = QApplication(sys.argv)
win = QMainWindow()
win.setWindowTitle({(app_name or safe_name)!r})
win.resize({int(width)}, {int(height)})
ico = BASE / "app.ico"
if ico.is_file(): win.setWindowIcon(QIcon(str(ico)))
web = QWebEngineView()
web.page().setBackgroundColor(QColor("#101114"))
web.setUrl(QUrl.fromLocalFile(str(BASE / "app.html")))
win.setCentralWidget(web)
win.show()
sys.exit(app.exec())
''',
            encoding="utf-8",
        )
        pyi_bin = shutil.which("pyinstaller")
        if pyi_bin:
            emit("PyInstaller로 단독 EXE 컴파일 중 (약 30~60초 소요)...")
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = subprocess.SW_HIDE
            cmd = [
                pyi_bin, "--noconfirm", "--clean", "--windowed",
                "--name", safe_name,
                "--add-data", f"{html_out};.",
                "--distpath", str(app_dir / "dist"),
                "--workpath", str(app_dir / "build"),
                "--specpath", str(app_dir),
            ]
            if icon_out.is_file():
                cmd += ["--icon", str(icon_out), "--add-data", f"{icon_out};."]
            cmd.append(str(launcher_py))
            proc = subprocess.run(
                cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=240, creationflags=subprocess.CREATE_NO_WINDOW, startupinfo=si,
            )
            cand_exe = app_dir / "dist" / safe_name / f"{safe_name}.exe"
            if proc.returncode == 0 and cand_exe.is_file():
                exe_built = str(cand_exe)
            else:
                exe_note = "PyInstaller 컴파일 실패 → 즉시 실행 가능한 네이티브 앱 런처로 완료되었습니다."
        else:
            exe_note = "PC에 PyInstaller가 없어 즉시 실행 가능한 네이티브 데스크톱 앱 런처로 생성했습니다."

    emit("독립 데스크톱 앱 빌드 완료!")
    return {
        "ok": True,
        "app_name": app_name or safe_name,
        "app_dir": str(app_dir),
        "html_path": str(html_out),
        "launcher_bat": str(bat_path),
        "shortcut": str(lnk_in_dir),
        "desktop_shortcut": desktop_lnk,
        "standalone_exe": exe_built,
        "note": exe_note,
    }
