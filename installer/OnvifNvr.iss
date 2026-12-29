; Установщик OnvifNvr. Сборка: iscc /DMyAppVersion=1.0.12 installer\OnvifNvr.iss
#ifndef MyAppVersion
  #define MyAppVersion "1.0.12"
#endif

#define MyAppName "Видеонаблюдение ONVIF"
#define MyAppExeName "OnvifNvr.exe"

[Setup]
AppId={{8F3C1A62-7B14-4E90-9C2A-6D5E1B0A47F1}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher=OnvifNvr
DefaultDirName={localappdata}\Programs\OnvifNvr
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=
OutputDir=..\dist
OutputBaseFilename=OnvifNvr-Setup-{#MyAppVersion}
SetupIconFile=..\resources\onvifnvr.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
CloseApplications=yes
CloseApplicationsFilter=*.exe,*.dll
RestartApplications=no
AppMutex=Local\OnvifNvr.SingleInstance
ShowLanguageDialog=no
UsePreviousAppDir=yes
DirExistsWarning=no
Uninstallable=yes
; Пользовательские настройки и записи лежат вне каталога установки и не удаляются.

[Code]
function WaitForAppExit(): Boolean;
var
  Waited: Integer;
begin
  { /SUPPRESSMSGBOXES turns the AppMutex Retry/Cancel prompt into Cancel.
    Wait here, before that check, so a silent update can close the app. }
  Waited := 0;
  while CheckForMutexes('Local\OnvifNvr.SingleInstance') and (Waited < 120) do
  begin
    Sleep(500);
    Waited := Waited + 1;
  end;
  Result := not CheckForMutexes('Local\OnvifNvr.SingleInstance');
end;

function InitializeSetup(): Boolean;
begin
  Result := WaitForAppExit();
end;

function InitializeUninstall(): Boolean;
begin
  Result := WaitForAppExit();
end;

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\OnvifNvr\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
; postinstall без skipifsilent: и обычная установка, и тихое обновление запускают программу.
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall
