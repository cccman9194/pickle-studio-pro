# Pickle Studio Pro

<p align="center">
  <img src="assets/pickle_studio_pro.png" width="128" alt="Pickle Studio Pro Icon" />
</p>

**Pickle Studio Pro** is a native-style Windows companion and upgraded super-agent for **Pickle.Desktop**, featuring a stealth background Pickle engine, multi-thread workspaces, one-click Word (`.docx`) export, built-in HTML mini-app runner, local FTS5 persistent memory, and optional multi-model cross-verification.

> **Security & Privacy First**: Pickle Studio Pro never bypasses or tampers with Pickle's TPM App Attestation, TLS SPKI pinning, or SQLCipher encryption. All data stays strictly local on each user's PC, dynamically reading only that user's own installed Pickle environment.

---

## Key Features (v2.0.1)

- **Stealth Background Pickle Engine**: Automatically launches and runs `Pickle.Desktop` invisibly in the background (hidden from taskbar & Alt+Tab) via in-process Windows UIA COM. Toggle original window visibility anytime from the sidebar status badge.
- **Native Pickle Light & Dark UI**: Built directly on Pickle's official light (`#FFFFFF` / `#FAFAFA`) and neutral charcoal dark (`#101114` / `#1B1D22`) design tokens with smooth floating-pill composer and live Jaum avatar.
- **Multi-Thread Workspaces & `Ctrl+K` Global Search**: Organize conversations into topic-based rooms and search across all past chats (SQLite FTS5), files, and mini-apps in milliseconds.
- **One-Click Word (`.docx`) & Markdown Export**: Export any AI response or an entire conversation thread into cleanly formatted `.docx` documents with a single click.
- **Slash Commands (`/`) & Drag-and-Drop Document Analysis**: Type `/` for quick templates (`/요약`, `/교정`, `/번역`, `/초안`, `/코드리뷰`, `/비교`), or drag & drop `.docx`, `.pdf`, code, and text files directly into the chat.
- **Built-In Mini-App Dock & File Vault**: Run your Pickle HTML mini-apps natively from the sidebar, export them as standalone `.html`, or ask AI to upgrade them. Browse and preview Pickle's cached files in a clean gallery.
- **Optional Cross-Verification (`Pickle × Gemini`)**: Works 100% free with Pickle alone; optionally add a Gemini API key in Settings to run parallel cross-verification with `gemini-2.5-flash`.

---

## Download & Installation (Windows 10/11 x64)

Download from the **[Releases](../../releases/latest)** page:

1. **Installer (Recommended)**: `PickleStudioPro_Setup_v2.0.1_x64.exe`
   - Standard Windows installer (Korean / English), desktop shortcut option, clean uninstaller. No Python or Node.js required.
2. **Portable ZIP**: `PickleStudioPro_Portable_v2.0.1_x64.zip`
   - Extract anywhere and run `PickleStudioPro.exe` (stores user data locally inside `data/`).

### Requirements
- Windows 10/11 (x64)
- Official **Pickle.Desktop** app installed and signed in on your PC.

---

## Building from Source

```powershell
pip install -r requirements.txt
python pickle_super_agent.py
```

To build the standalone Windows executable and installer:

```powershell
python -m PyInstaller --clean --noconfirm PickleStudioPro.spec
iscc installer\PickleStudioPro.iss
```
