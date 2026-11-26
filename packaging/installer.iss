; Inno Setup script for WeighBridge Auto Logger single Windows Installer (.exe)
#define MyAppName "WeighBridge Auto Logger"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "WeighBridge Auto Logger"
#define MyAppExeName "WeighBridgeAutoLogger.exe"

[Setup]
AppId={{8F6D72B4-6F8E-4E9C-9F3B-3A77C54F1B12}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\WeighBridge Auto Logger
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
OutputDir=..\dist
OutputBaseFilename=WeighBridgeAutoLogger_Setup_v{#MyAppVersion}
SetupIconFile=..\build\app.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "autostart"; Description: "Start WeighBridge Auto Logger minimized to system tray on Windows boot"; GroupDescription: "Startup Options:"

[Files]
Source: "..\dist\WeighBridgeAutoLogger\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\{#MyAppName} (Simulator Demo)"; Filename: "{app}\{#MyAppExeName}"; Parameters: "--demo"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "WeighBridgeAutoLogger"; ValueData: """{app}\{#MyAppExeName}"" --minimized"; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
