# Developer Release Guide: Xeroxy Print Agent (Windows)

This document is for Xeroxy developers/maintainers publishing new builds of `Xeroxy-Agent-Setup.exe` via Supabase Storage. Shop owners never need developer tools — they simply download `Xeroxy-Agent-Setup.exe` from the Xeroxy website.

## 1. Prerequisites on the Build Machine

1. Windows 10/11 build machine.
2. Python 3.12+ with `agent/.venv` created and dependencies installed:
   ```powershell
   cd agent
   python -m venv .venv
   .\.venv\Scripts\pip.exe install -r requirements.txt pyinstaller
   ```
3. **Inno Setup 6** installed (expected at `C:\Program Files (x86)\Inno Setup 6\ISCC.exe` or on `PATH`).

## 2. Bump the Version

Update `__version__` in `agent/xeroxy_agent/__init__.py` (and keep `agent/pyproject.toml` matching), for example:

```python
__version__ = "0.2.0"
```

## 3. Build `Xeroxy-Agent-Setup.exe`

Run the one-command build script inside `agent/`, passing your production API base URL:

```powershell
cd agent
.\build_installer.ps1 -ServerUrl "https://your-production-api-domain.com"
```

What `build_installer.ps1` does:
1. Embeds `default_server_url` into the packaged build-time `build_config.json` (restoring the workspace file afterward).
2. Downloads/caches portable `SumatraPDF.exe` and bundles it directly inside `XeroxyAgent/`.
3. Builds `dist/XeroxyAgent/XeroxyAgent.exe` with PyInstaller (`--windowed --onedir`).
4. Compiles `installer/xeroxy-agent.iss` with Inno Setup into `agent/dist/installer/Xeroxy-Agent-Setup.exe`.
5. Prints the output file path and SHA-256 checksum.

## 4. Upload to Supabase Storage (`agent-releases` bucket)

1. Open your Supabase project dashboard -> **Storage**.
2. Create a **public** bucket named `agent-releases` (if it does not exist yet).
3. Upload `agent/dist/installer/Xeroxy-Agent-Setup.exe` to `agent-releases` (you can overwrite `Xeroxy-Agent-Setup.exe` or upload versioned files like `Xeroxy-Agent-Setup-v0.2.0.exe`).
4. Copy the public URL for the uploaded file, for example:
   ```text
   https://<project-ref>.supabase.co/storage/v1/object/public/agent-releases/Xeroxy-Agent-Setup.exe
   ```

## 5. Update Frontend & Backend Environment Variables

1. **Frontend (Vercel):**
   - Set `VITE_AGENT_DOWNLOAD_URL` to the public Supabase Storage URL above and trigger a frontend redeploy so the Owner **Devices** page shows the **Download Xeroxy Print Agent for Windows** button.
2. **Backend (Render):**
   - Set `AGENT_LATEST_VERSION` to the released version (e.g., `0.2.0`).
   - Set `AGENT_DOWNLOAD_URL` to the public Supabase Storage URL above.
   - Set `AGENT_DOWNLOAD_SHA256` to the exact 64-character SHA256 checksum printed by `build_installer.ps1`.

Running desktop agents check `GET /agent/version` on startup and every 6 hours, showing an **Update available** action when `AGENT_LATEST_VERSION` is newer than the installed agent version. Before launching an update, the agent verifies the downloaded `.exe` against `AGENT_DOWNLOAD_SHA256` and waits if a print job is currently active.

## 6. Manual Single-Instance Check (Windows)

To verify single-instance enforcement after installing:
1. Launch **Xeroxy Print Agent** from the Start menu and keep it open (or minimized to the system tray).
2. Launch **Xeroxy Print Agent** a second time from the Start menu or `XeroxyAgent.exe`.
3. Confirm no duplicate window or second tray icon appears and the existing window is focused instead.
