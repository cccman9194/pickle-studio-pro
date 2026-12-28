# Pickle Studio Pro

<p align="center">
  <img src="assets/pickle_studio_pro.png" width="128" alt="Pickle Studio Pro Icon" />
</p>

**Pickle Studio Pro v2.1.0** is a native-style Windows companion, stealth background super-agent, and AI app-development platform for **Pickle.Desktop**.

> **Security & Privacy First**: Never bypasses Pickle's TPM App Attestation, TLS SPKI pinning, or SQLCipher encryption. All data stays strictly local on each user's PC.

---

## Key Features (v2.1.0)

### Core Companion & Stealth Engine
- **Stealth Background Pickle Engine**: Automatically runs `Pickle.Desktop` invisibly in the background (hidden from taskbar & Alt+Tab) via in-process Windows UIA COM. Toggle visibility anytime from the sidebar badge.
- **Native Pickle Light / Dark / System Theme**: Auto-detects Windows dark mode (`AppsUseLightTheme`) and synchronizes native Windows DWM dark title bars (`DWMWA_USE_IMMERSIVE_DARK_MODE`).
- **Multi-Thread Workspaces & `Ctrl+K` Global Search**: Organize topic rooms, search past chats (SQLite FTS5), files, and mini-apps in milliseconds, and export any reply or thread to Word (`.docx`) / Markdown.
- **Slash Commands (`/`) & Drag-and-Drop Document Analysis**: Quick `/요약`, `/교정`, `/번역`, `/초안`, `/코드리뷰`, `/비교` commands plus `.docx`/`.pdf`/code drag-and-drop.

### Developer & App-Building Platform (New in v2.1)
1. **Local OpenAI-Compatible API Gateway (`127.0.0.1:18765/v1`)**:
   - Exposes Pickle as a standard OpenAI API endpoint (`/v1/models`, `/v1/chat/completions`, SSE streaming supported) for **Antigravity CLI, OpenCode, Cline, Continue, Aider, LangChain, CrewAI**, and custom Python apps.
   - Includes optional local Bearer token auth, auto-start toggle, request counter, and 1-click SDK/cURL snippets.
2. **Project Coding Workbench (Agentic Dev Loop)**:
   - Connect any local project folder from the top bar, browse & pin files to AI context, inspect Git diff, and review AI-proposed file edits (`write_file`, `edit_file`) or PowerShell commands (`run_command`) via **inline Approval Cards** with unified Diff preview, path-traversal protection, and automatic `.pickle_backups/` snapshots.
3. **One-Click Mini-App Factory (`App Factory`)**:
   - Convert any Pickle HTML mini-app into an independent Windows desktop application with injected `window.PickleNative` APIs (local file save, persistent SQLite KV storage, Word `.docx` export), custom icon shortcut (`.lnk`), standalone `--run-app` native window host, and optional standalone `.exe` compilation via PyInstaller.

---

## Download & Installation (Windows 10/11 x64)

Download from the **[Releases](../../releases/latest)** page:

1. **Installer (Recommended)**: `PickleStudioPro_Setup_v2.1.0_x64.exe`
   - Standard Windows installer (Korean / English), desktop shortcut option, clean uninstaller. No Python or Node.js required.
2. **Portable ZIP**: `PickleStudioPro_Portable_v2.1.0_x64.zip`
   - Extract anywhere and run `PickleStudioPro.exe` (stores user data locally inside `data/`).

### Requirements
- Windows 10/11 (x64)
- Official **Pickle.Desktop** app installed and signed in on your PC.
