; TikFollow Manager - Inno Setup 6 installer script
; Build with: ISCC.exe installer\TikFollowManager.iss
; Output: dist\installer\TikFollowManager-Setup-2.0.0.exe
; Requires the PyInstaller output in dist\TikFollowManager (see build.spec / scripts\build_release.ps1).

#define MyAppName "TikFollow Manager"
#define MyAppVersion "2.0.0"
#define MyAppPublisher "TikFollow Manager"
#define MyAppExeName "TikFollowManager.exe"

[Setup]
; A stable application id keeps upgrades/uninstall consistent.
AppId={{9C7B2A41-5E4D-4F63-9C2B-7A1D8E4B6C35}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
VersionInfoVersion=2.0.0.0
VersionInfoProductName={#MyAppName}
VersionInfoDescription=TikFollow Manager Setup
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
; Per-user install by default (no administrator rights required);
; the user may still choose an all-users install.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\dist\installer
OutputBaseFilename=TikFollowManager-Setup-{#MyAppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayName={#MyAppName}
UninstallDisplayIcon={app}\{#MyAppExeName}
CloseApplications=yes
SetupLogging=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "arabic"; MessagesFile: "compiler:Languages\Arabic.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; The PyInstaller folder build (EXE + _internal with Qt/SQLAlchemy runtime).
; User data (database, backups, exports, logs, credentials) is NOT installed
; here; it stays in %LOCALAPPDATA%\TikFollowManager and Windows Credential Manager.
Source: "..\dist\TikFollowManager\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
