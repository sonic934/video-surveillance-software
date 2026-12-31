; Установщик OnvifNvr. Сборка: iscc /DMyAppVersion=2.2.2 installer\OnvifNvr.iss
#ifndef MyAppVersion
  #define MyAppVersion "2.2.2"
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
function OpenProcess(dwDesiredAccess: Integer; bInheritHandle: Boolean; dwProcessId: Integer): Integer;
  external 'OpenProcess@kernel32.dll stdcall';
function CloseHandle(hObject: Integer): Boolean;
  external 'CloseHandle@kernel32.dll stdcall';

function ProcessStillRunning(Pid: Integer): Boolean;
var
  Handle: Integer;
begin
  Result := False;
  if Pid <= 0 then
    Exit;
  Handle := OpenProcess(4096, False, Pid);
  if Handle = 0 then
    Exit;
  Result := True;
  CloseHandle(Handle);
end;

function WaitForAppExit(): Boolean;
var
  Waited: Integer;
  Pid: Integer;
  PidText: String;
begin
  { /SUPPRESSMSGBOXES turns the AppMutex Retry/Cancel prompt into Cancel.
    Wait here, before that check, so a silent update can close the app. }
  Pid := 0;
  PidText := ExpandConstant('{param:WAITPID|}');
  if PidText <> '' then
    Pid := StrToIntDef(PidText, 0);
  Waited := 0;
  while (Waited < 120) and (((Pid > 0) and ProcessStillRunning(Pid)) or CheckForMutexes('Local\OnvifNvr.SingleInstance')) do
  begin
    Sleep(500);
    Waited := Waited + 1;
  end;
  Result := not CheckForMutexes('Local\OnvifNvr.SingleInstance');
  if (Pid > 0) and ProcessStillRunning(Pid) then
    Result := False;
end;

function InitializeSetup(): Boolean;
begin
  Result := WaitForAppExit();
end;

function InitializeUninstall(): Boolean;
begin
  Result := WaitForAppExit();
end;

function ShouldLaunchApp(): Boolean;
begin
  Result := ExpandConstant('{param:NORELAUNCH|0}') <> '1';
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
; Тихое обновление само не запускает программу: её один раз открывает ожидающий перезапуск.
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent; Check: ShouldLaunchApp
