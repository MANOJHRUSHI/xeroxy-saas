<#
.SYNOPSIS
    Builds XeroxyAgent.exe (PyInstaller) with bundled SumatraPDF portable and packages
    Xeroxy-Agent-Setup.exe via Inno Setup in one command. Works from any working directory.
#>
param(
    [string]$ServerUrl = $env:XEROXY_AGENT_API_URL,
    [string]$SumatraZipUrl = "https://www.sumatrapdfreader.org/dl/rel/3.5.2/SumatraPDF-3.5.2-64.zip",
    [string]$ConfigOnlyOut = ""
)

$ErrorActionPreference = "Stop"

$AgentDir = $PSScriptRoot
$VenvPython = Join-Path $AgentDir ".venv\Scripts\python.exe"
$BuildCacheDir = Join-Path $AgentDir "build_cache"
$DistDir = Join-Path $AgentDir "dist"
$PyInstallerOutDir = Join-Path $DistDir "XeroxyAgent"
$InstallerOutDir = Join-Path $DistDir "installer"
$BuildConfigPath = Join-Path $AgentDir "xeroxy_agent\build_config.json"
$EntryScriptPath = Join-Path $AgentDir "launcher.py"
$IconPath = Join-Path $DistDir "xeroxy-agent.ico"
$IssPath = Join-Path $AgentDir "installer\xeroxy-agent.iss"
$Utf8NoBom = [System.Text.UTF8Encoding]::new($false)

function Write-BuildConfigFile {
    param(
        [Parameter(Mandatory = $true)][string]$TargetPath,
        [Parameter(Mandatory = $true)][string]$Url
    )
    $CleanUrl = $Url.Trim().TrimEnd("/")
    if ($CleanUrl -and $CleanUrl -notmatch "^https://") {
        Write-Warning "ServerUrl '$CleanUrl' does not use https://. Ensure this is intended."
    }
    $Payload = ([ordered]@{ default_server_url = $CleanUrl } | ConvertTo-Json) + "`n"
    $ParentDir = Split-Path -Parent $TargetPath
    if ($ParentDir) {
        New-Item -ItemType Directory -Force -Path $ParentDir | Out-Null
    }
    [System.IO.File]::WriteAllText($TargetPath, $Payload, $Utf8NoBom)
    return $CleanUrl
}

if ($ConfigOnlyOut -and $ConfigOnlyOut.Trim()) {
    $ResolvedUrl = if ($ServerUrl -and $ServerUrl.Trim()) {
        $ServerUrl
    } else {
        (Get-Content -Path $BuildConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json).default_server_url
    }
    $WrittenUrl = Write-BuildConfigFile -TargetPath $ConfigOnlyOut -Url $ResolvedUrl
    Write-Host "Wrote UTF-8 (no BOM) build_config.json to $ConfigOnlyOut ($WrittenUrl)"
    exit 0
}

if (-not (Test-Path $VenvPython)) {
    throw "Agent virtual environment not found at $VenvPython. Create it and install requirements.txt first."
}
if (-not (Test-Path $EntryScriptPath)) {
    throw "PyInstaller entry script not found at $EntryScriptPath."
}

Push-Location $AgentDir
$OriginalBuildConfigBytes = [System.IO.File]::ReadAllBytes($BuildConfigPath)
try {
    # Read version from xeroxy_agent/__init__.py
    $Version = & $VenvPython -c "import sys; sys.path.insert(0, r'$AgentDir'); import xeroxy_agent; print(xeroxy_agent.__version__)"
    $Version = $Version.Trim()
    if (-not $Version) {
        throw "Could not determine xeroxy_agent.__version__."
    }
    Write-Host "Building Xeroxy Print Agent v$Version..." -ForegroundColor Cyan

    # Ensure PyInstaller and pystray are available in the build venv
    & $VenvPython -m pip install -r (Join-Path $AgentDir "requirements.txt") "pyinstaller>=6.0.0"

    if ($ServerUrl -and $ServerUrl.Trim()) {
        $EmbeddedUrl = Write-BuildConfigFile -TargetPath $BuildConfigPath -Url $ServerUrl
        Write-Host "Embedded default server URL: $EmbeddedUrl" -ForegroundColor Cyan
    }

    # Prepare SumatraPDF portable binary inside build cache
    New-Item -ItemType Directory -Force -Path $BuildCacheDir | Out-Null
    $CachedSumatraExe = Join-Path $BuildCacheDir "SumatraPDF.exe"
    if (-not (Test-Path $CachedSumatraExe)) {
        $ZipPath = Join-Path $BuildCacheDir "SumatraPDF.zip"
        Write-Host "Downloading SumatraPDF portable..." -ForegroundColor Cyan
        Invoke-WebRequest -Uri $SumatraZipUrl -OutFile $ZipPath -UseBasicParsing
        $ExtractDir = Join-Path $BuildCacheDir "sumatra_extract"
        if (Test-Path $ExtractDir) { Remove-Item -Recurse -Force $ExtractDir }
        Expand-Archive -Path $ZipPath -DestinationPath $ExtractDir -Force
        $FoundExe = Get-ChildItem -Path $ExtractDir -Filter "SumatraPDF*.exe" -Recurse | Select-Object -First 1
        if (-not $FoundExe) {
            throw "SumatraPDF executable was not found inside downloaded archive."
        }
        Copy-Item -Path $FoundExe.FullName -Destination $CachedSumatraExe -Force
    }

    # Generate app .ico icon using Pillow
    New-Item -ItemType Directory -Force -Path $DistDir | Out-Null
    & $VenvPython -c "import sys; from pathlib import Path; sys.path.insert(0, r'$AgentDir'); from xeroxy_agent.tray import save_app_ico; save_app_ico(Path(r'$IconPath'))"

    # Build PyInstaller one-folder bundle into dist/XeroxyAgent/XeroxyAgent.exe
    if (Test-Path $PyInstallerOutDir) { Remove-Item -Recurse -Force $PyInstallerOutDir }
    $WorkDir = Join-Path $AgentDir "build\pyinstaller"
    if (Test-Path $WorkDir) { Remove-Item -Recurse -Force $WorkDir }

    & $VenvPython -m PyInstaller `
        --noconfirm `
        --clean `
        --onedir `
        --windowed `
        --name "XeroxyAgent" `
        --icon "$IconPath" `
        --paths "$AgentDir" `
        --collect-submodules "xeroxy_agent" `
        --distpath "$DistDir" `
        --workpath "$WorkDir" `
        --specpath "$WorkDir" `
        --hidden-import "keyring.backends.Windows" `
        --hidden-import "pystray._win32" `
        --add-data "$BuildConfigPath;xeroxy_agent" `
        "$EntryScriptPath"

    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed with exit code $LASTEXITCODE."
    }

    # Bundle SumatraPDF.exe directly inside the PyInstaller app folder
    Copy-Item -Path $CachedSumatraExe -Destination (Join-Path $PyInstallerOutDir "SumatraPDF.exe") -Force

    # Locate Inno Setup compiler (ISCC.exe)
    $IsccCandidates = @(
        (Get-Command iscc.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue),
        "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        "C:\Program Files\Inno Setup 6\ISCC.exe",
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe")
    ) | Where-Object { $_ -and (Test-Path $_) }

    $IsccExe = $IsccCandidates | Select-Object -First 1
    if (-not $IsccExe) {
        throw "Inno Setup 6 (ISCC.exe) not found. Install Inno Setup 6 and re-run build_installer.ps1."
    }

    New-Item -ItemType Directory -Force -Path $InstallerOutDir | Out-Null
    & $IsccExe `
        "/DMyAppVersion=$Version" `
        "/DDistDir=$PyInstallerOutDir" `
        "/DOutputDir=$InstallerOutDir" `
        "/DIconFile=$IconPath" `
        "$IssPath"

    if ($LASTEXITCODE -ne 0) {
        throw "Inno Setup compiler failed with exit code $LASTEXITCODE."
    }

    $SetupExe = Join-Path $InstallerOutDir "Xeroxy-Agent-Setup.exe"
    if (-not (Test-Path $SetupExe)) {
        throw "Expected installer was not produced at $SetupExe."
    }

    $Hash = (Get-FileHash -Path $SetupExe -Algorithm SHA256).Hash
    $SizeMB = [Math]::Round((Get-Item $SetupExe).Length / 1MB, 2)
    Write-Host ""
    Write-Host "Installer built successfully!" -ForegroundColor Green
    Write-Host "Path:   $SetupExe ($SizeMB MB)"
    Write-Host "SHA256: $Hash"
}
finally {
    [System.IO.File]::WriteAllBytes($BuildConfigPath, $OriginalBuildConfigBytes)
    Pop-Location
}
