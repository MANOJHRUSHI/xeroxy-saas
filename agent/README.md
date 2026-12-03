# Xeroxy Print Shop Desktop Agent

Windows desktop companion app (Python 3.11+) that connects a print shop's PC to the Xeroxy SaaS backend, downloads paid & accepted jobs securely, converts documents/images to PDF if needed, and sends them silently to a local printer using SumatraPDF.

## Prerequisites

1. **Python 3.11+** installed on the shop PC.
2. **SumatraPDF** installed (default expected path: `C:\Program Files\SumatraPDF\SumatraPDF.exe`).
3. **LibreOffice** installed for `.doc` / `.docx` printing (default expected path: `C:\Program Files\LibreOffice\program\soffice.exe`).

## Setup

```powershell
cd agent
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
```

## Usage

### 1. List available printers

```powershell
.\.venv\Scripts\python.exe -m xeroxy_agent printers
```

### 2. Pair this PC with your shop

Ask the shop owner to generate a one-time pairing code from `/owner/devices`, then run:

```powershell
.\.venv\Scripts\python.exe -m xeroxy_agent pair --printer "HP LaserJet Pro"
```

It will prompt for your server URL (must be `https://...`, or `http://localhost:...` for local testing) and the pairing code. The returned device token is stored securely in Windows Credential Manager (`keyring`) and is never written in plaintext to disk or logs.

### 3. Run the print agent

```powershell
.\.venv\Scripts\python.exe -m xeroxy_agent run
```

Optional overrides:
- `--printer "Printer Name"`
- `--sumatra-path "C:\Path\To\SumatraPDF.exe"`
- `--libreoffice-path "C:\Path\To\soffice.exe"`

Configuration and rotating logs (`logs\agent.log`) live under `%LOCALAPPDATA%\XeroxyAgent`. Press `Ctrl+C` for graceful shutdown.

## Building a Single `.exe` with PyInstaller

To package the agent as a standalone Windows executable (`xeroxy-agent.exe`):

```powershell
.\.venv\Scripts\pip.exe install pyinstaller
.\.venv\Scripts\pyinstaller.exe --onefile --name xeroxy-agent --hidden-import keyring.backends.Windows xeroxy_agent\__main__.py
```

The single executable will be output at `dist\xeroxy-agent.exe`. Run it with:

```powershell
.\dist\xeroxy-agent.exe pair --printer "HP LaserJet Pro"
.\dist\xeroxy-agent.exe run
```
