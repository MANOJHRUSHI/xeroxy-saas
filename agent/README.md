# Xeroxy Print Agent

Windows desktop app (GUI + system tray + CLI) that connects a shop's Windows PC to Xeroxy, downloads paid & accepted jobs securely, converts documents/images to PDF if needed, and sends them silently to a local printer using bundled SumatraPDF.

## End-User Installation (Shop Owners)

Download `Xeroxy-Agent-Setup.exe` from the **Devices** tab in your Xeroxy Shop Dashboard, run the installer (`Next`, `Next`, `Finish`), and paste the pairing code shown in the dashboard.

## Developer Setup

```powershell
cd agent
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
```

### Launch Desktop GUI + Tray

```powershell
.\.venv\Scripts\python.exe -m xeroxy_agent
```

### CLI Commands (Still Supported)

```powershell
.\.venv\Scripts\python.exe -m xeroxy_agent printers
.\.venv\Scripts\python.exe -m xeroxy_agent pair --server-url "https://..." --pairing-code "..." --printer "HP LaserJet Pro"
.\.venv\Scripts\python.exe -m xeroxy_agent run
```

Configuration, crash-recovery state, and rotating logs (`logs\agent.log`) live under `%LOCALAPPDATA%\XeroxyAgent`. Device credentials stay in Windows Credential Manager (`keyring`).

## Building the Windows Installer

See `docs/AGENT_RELEASE.md` for full release steps, or run:

```powershell
.\build_installer.ps1 -ServerUrl "https://your-production-api-url"
```
