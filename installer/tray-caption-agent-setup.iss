; TRAY CAPTION Agent (강단 PC) 설치 프로그램
#define AppName "TRAY CAPTION Agent"
#define AppExe  "TrayCaptionAgent.exe"

[Setup]
AppId={{7D3B6C0E-5A41-4C7E-9F0B-3A6F1D2C8E41}
AppName={#AppName}
AppVersion=1.0.0
DefaultDirName={autopf}\TRAY CAPTION Agent
DefaultGroupName={#AppName}
OutputDir=Output
OutputBaseFilename=TrayCaptionAgent_Setup
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=admin
WizardStyle=modern

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

[Files]
Source: "..\tray-caption-agent\dist\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion
; 업데이트 시 사용자가 수정한 config.json 을 덮어쓰지 않는다
Source: "..\tray-caption-agent\config.json"; DestDir: "{app}"; Flags: onlyifdoesntexist uninsneveruninstall

[Dirs]
Name: "{app}\logs"; Permissions: users-modify

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\설정 파일(config.json) 열기"; Filename: "notepad.exe"; Parameters: """{app}\config.json"""
Name: "{group}\제거"; Filename: "{uninstallexe}"

[Registry]
; Windows 시작 시 자동 실행
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "TrayCaptionAgent"; ValueData: """{app}\{#AppExe}"""; Flags: uninsdeletevalue

[Run]
Filename: "{app}\{#AppExe}"; Description: "TRAY CAPTION Agent 지금 실행"; Flags: nowait postinstall skipifsilent

[Code]
function TailscaleInstalled(): Boolean;
begin
  Result := FileExists(ExpandConstant('{pf}\Tailscale\tailscale.exe'));
end;

procedure CurStepChanged(CurStep: TSetupStep);
var ResultCode: Integer;
begin
  if CurStep = ssPostInstall then
  begin
    if not TailscaleInstalled() then
    begin
      if MsgBox('Tailscale 이 설치되어 있지 않습니다.' + #13#10 +
                '강단 PC 와 방송 PC 를 연결하려면 양쪽 PC 모두에 Tailscale 이 필요합니다.' + #13#10#13#10 +
                '다운로드 페이지(tailscale.com/download)를 지금 여시겠습니까?',
                mbConfirmation, MB_YESNO) = IDYES then
        ShellExec('open', 'https://tailscale.com/download', '', '', SW_SHOW, ewNoWait, ResultCode);
    end;
    MsgBox('설치 후 해야 할 일:' + #13#10 +
           '1) 방송 PC 에서 "tailscale ip -4" 로 100.x.x.x 주소 확인' + #13#10 +
           '2) 설치 폴더의 config.json 에서 server_url 을 ws://<그 주소>:8765/agent 로 수정' + #13#10 +
           '3) 트레이 아이콘 우클릭 > 서버 재연결', mbInformation, MB_OK);
  end;
end;
