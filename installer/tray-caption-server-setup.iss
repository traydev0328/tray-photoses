; TRAY CAPTION Server (방송 PC) 설치 프로그램
#define AppName "TRAY CAPTION Server"
#define AppExe  "TrayCaptionServer.exe"

[Setup]
AppId={{2F9A1B77-8C3D-4E55-A1D2-9B4E6C7D0F13}
AppName={#AppName}
AppVersion=1.0.0
DefaultDirName={autopf}\TRAY CAPTION Server
DefaultGroupName={#AppName}
OutputDir=Output
OutputBaseFilename=TrayCaptionServer_Setup
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=admin
WizardStyle=modern

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

[Files]
; overlay.html / monitor.html 은 exe 안에 포함되어 있다(--add-data). 참고/수정용 사본도 함께 설치.
Source: "..\tray-caption-server\dist\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\tray-caption-server\config.json"; DestDir: "{app}"; Flags: onlyifdoesntexist uninsneveruninstall
Source: "..\tray-caption-server\static\*"; DestDir: "{app}\static"; Flags: ignoreversion

[Dirs]
Name: "{app}\logs"; Permissions: users-modify

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\모니터 열기"; Filename: "http://localhost:8765/monitor"
Name: "{group}\설정 파일(config.json) 열기"; Filename: "notepad.exe"; Parameters: """{app}\config.json"""
Name: "{group}\제거"; Filename: "{uninstallexe}"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "TrayCaptionServer"; ValueData: """{app}\{#AppExe}"""; Flags: uninsdeletevalue

[Run]
; 방화벽: Tailscale 대역(100.64.0.0/10) 및 로컬 PC 에서 오는 트래픽만 허용
Filename: "netsh"; Parameters: "advfirewall firewall add rule name=""TRAY CAPTION Server (Tailscale)"" dir=in action=allow protocol=TCP localport=8765 remoteip=100.64.0.0/10,127.0.0.1"; Flags: runhidden
Filename: "{app}\{#AppExe}"; Description: "TRAY CAPTION Server 지금 실행"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "netsh"; Parameters: "advfirewall firewall delete rule name=""TRAY CAPTION Server (Tailscale)"""; Flags: runhidden

[Code]
procedure CurStepChanged(CurStep: TSetupStep);
var ResultCode: Integer;
begin
  if CurStep = ssPostInstall then
  begin
    if not FileExists(ExpandConstant('{pf}\Tailscale\tailscale.exe')) then
      if MsgBox('Tailscale 이 설치되어 있지 않습니다. 강단 PC 와 연결하려면 필요합니다.' + #13#10 +
                '다운로드 페이지(tailscale.com/download)를 지금 여시겠습니까?',
                mbConfirmation, MB_YESNO) = IDYES then
        ShellExec('open', 'https://tailscale.com/download', '', '', SW_SHOW, ewNoWait, ResultCode);
    MsgBox('OBS 설정:' + #13#10 +
           '소스 추가 > 브라우저 > URL: http://localhost:8765/overlay' + #13#10 +
           '너비 1920 / 높이 1080, "장면이 보이지 않을 때 소스 새로고침" 체크 해제', mbInformation, MB_OK);
  end;
end;
