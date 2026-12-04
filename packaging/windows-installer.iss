; Inno Setup script for the Windows installer. Built by .github/workflows/desktop.yml:
;   ISCC.exe /DSourceDir=<dist\AI Studio Bridge> /DOutputName=<file name> windows-installer.iss

#define AppName "AI Studio Bridge"
#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\AI Studio Bridge"
#endif
#ifndef OutputName
  #define OutputName "AI-Studio-Bridge-Setup"
#endif

[Setup]
AppId={{6D1B7A8E-4C2F-4E57-9B0A-3F2D7C1E9A54}
AppName={#AppName}
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
; Per-user install: no admin prompt.
PrivilegesRequired=lowest
OutputBaseFilename={#OutputName}
Compression=lzma2
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\{#AppName}.exe
SetupIconFile=..\studio_bridge\icon.ico

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppName}.exe"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\{#AppName}.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Run]
Filename: "{app}\{#AppName}.exe"; Description: "Start {#AppName}"; Flags: nowait postinstall skipifsilent
