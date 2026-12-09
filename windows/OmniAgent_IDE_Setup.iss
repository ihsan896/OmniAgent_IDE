; ==============================================================================
; OmniAgent_IDE - Inno Setup 6 Standalone Windows Installer (windows/OmniAgent_IDE_Setup.iss)
; ==============================================================================
; Output: windows\OmniAgent_IDE_Setup.exe
; - Installs to C:\Program Files\OmniAgent_IDE (extracted source folder can be deleted after setup)
; - Creates Desktop & Start Menu shortcuts, registers global 'omniagent' PATH, includes Uninstaller
; - Persistent user data (%LOCALAPPDATA%\OmniAgent_IDE) is automatically isolated by core/paths.py

#define MyAppName "OmniAgent_IDE"
#define MyAppDisplayName "OmniAgent_İDE"
#define MyAppVersion "2.0.0"
#define MyAppPublisher "OmniAgent_IDE Contributors"
#define MyAppURL "https://github.com/omniagent-ide/OmniAgent_IDE"
#define MyAppExeName "OmniAgent_IDE.exe"

[Setup]
AppId={{8F6A1C2E-4D90-4A31-B5E7-20260A1D0E01}
AppName={#MyAppDisplayName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppDisplayName}
AllowNoIcons=yes
LicenseFile=..\LICENSE
OutputDir=.
OutputBaseFilename=OmniAgent_IDE_Setup
SetupIconFile=..\assets\omniagent_ide.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64compatible
ChangesEnvironment=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "addtopath"; Description: "Add 'omniagent' command to system PATH"; GroupDescription: "CLI Integration:"
Name: "installollama"; Description: "Install Ollama automatically if missing (for offline local AI models)"; GroupDescription: "Local AI Engine:"; Flags: unchecked

[Files]
Source: "dist\OmniAgent_IDE\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppDisplayName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\Uninstall {#MyAppDisplayName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppDisplayName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Registry]
Root: HKLM; Subkey: "SYSTEM\CurrentControlSet\Control\Session Manager\Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{app}"; Tasks: addtopath; Check: NeedsAddPath(ExpandConstant('{app}'))

[Run]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -Command ""if (-not (Get-Command ollama -ErrorAction SilentlyContinue) -and -not (Test-Path '$env:LOCALAPPDATA\Programs\Ollama\ollama.exe')) {{ Invoke-WebRequest -Uri 'https://ollama.com/download/OllamaSetup.exe' -OutFile '$env:TEMP\OllamaSetup.exe' -UseBasicParsing; Start-Process -FilePath '$env:TEMP\OllamaSetup.exe' -ArgumentList '/SP- /VERYSILENT /NORESTART' -Wait; Remove-Item '$env:TEMP\OllamaSetup.exe' -Force -ErrorAction SilentlyContinue }}"""; StatusMsg: "Installing Ollama silently..."; Flags: runhidden waituntilterminated; Tasks: installollama
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppDisplayName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[Code]
function NeedsAddPath(Param: string): boolean;
var
  OrigPath: string;
begin
  if not RegQueryStringValue(HKEY_LOCAL_MACHINE,
    'SYSTEM\CurrentControlSet\Control\Session Manager\Environment',
    'Path', OrigPath)
  then begin
    Result := True;
    exit;
  end;
  Result := Pos(';' + Uppercase(Param) + ';', ';' + Uppercase(OrigPath) + ';') = 0;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ShimPath: string;
  ShimCode: string;
begin
  if CurStep = ssPostInstall then
  begin
    ShimPath := ExpandConstant('{app}\omniagent.cmd');
    ShimCode := '@echo off' + #13#10 +
                'chcp 65001 >nul' + #13#10 +
                'if "%~1"=="" (' + #13#10 +
                '    start "" "%~dp0OmniAgent_IDE.exe" --workspace "%CD%"' + #13#10 +
                ') else (' + #13#10 +
                '    start "" "%~dp0OmniAgent_IDE.exe" %*' + #13#10 +
                ')' + #13#10;
    SaveStringToFile(ShimPath, ShimCode, False);
  end;
end;
