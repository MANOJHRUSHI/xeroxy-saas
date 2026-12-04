#ifndef MyAppVersion
  #define MyAppVersion "0.1.0"
#endif

#ifndef DistDir
  #define DistDir "..\dist\XeroxyAgent"
#endif

#ifndef OutputDir
  #define OutputDir "..\dist\installer"
#endif

#ifndef IconFile
  #define IconFile "..\dist\xeroxy-agent.ico"
#endif

[Setup]
AppId={{8F9B3C4E-2A7D-4C6B-9E15-3A8D4C90B2F1}
AppName=Xeroxy Print Agent
AppVersion={#MyAppVersion}
AppVerName=Xeroxy Print Agent {#MyAppVersion}
AppPublisher=Xeroxy
DefaultDirName={autopf}\Xeroxy Print Agent
DefaultGroupName=Xeroxy Print Agent
DisableProgramGroupPage=yes
PrivilegesRequired=admin
OutputDir={#OutputDir}
OutputBaseFilename=Xeroxy-Agent-Setup
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\XeroxyAgent.exe
UninstallDisplayName=Xeroxy Print Agent
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
AppMutex=XeroxyPrintAgentMutex
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "startup"; Description: "Start Xeroxy Print Agent automatically when Windows starts"; GroupDescription: "Startup options:"; Flags: checkedonce
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#DistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Xeroxy Print Agent"; Filename: "{app}\XeroxyAgent.exe"
Name: "{group}\Uninstall Xeroxy Print Agent"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Xeroxy Print Agent"; Filename: "{app}\XeroxyAgent.exe"; Tasks: desktopicon

[Registry]
Root: HKA; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "XeroxyPrintAgent"; ValueData: """{app}\XeroxyAgent.exe"" --minimized"; Tasks: startup; Flags: uninsdeletevalue

[Run]
Filename: "{app}\XeroxyAgent.exe"; Description: "{cm:LaunchProgram,Xeroxy Print Agent}"; Flags: nowait postinstall skipifsilent
