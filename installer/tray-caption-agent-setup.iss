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
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

[Files]
Source: "..\tray-caption-agent\dist\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion
; 업데이트 시 사용자가 수정한 config.json 을 덮어쓰지 않는다
Source: "..\tray-caption-agent\config.json"; DestDir: "{app}"; Flags: onlyifdoesntexist uninsneveruninstall

[Dirs]
Name: "{app}"; Permissions: users-modify
Name: "{app}\logs"; Permissions: users-modify

[Icons]
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\설정 열기"; Filename: "{app}\{#AppExe}"; Parameters: "--open-settings"
Name: "{group}\제거"; Filename: "{uninstallexe}"

[Registry]
; Windows 시작 시 자동 실행
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "TrayCaptionAgent"; ValueData: """{app}\{#AppExe}"" --background"; Flags: uninsdeletevalue

[Run]
Filename: "{app}\{#AppExe}"; Parameters: "--open-settings"; Description: "TRAY CAPTION Agent 실행하고 설정 화면 열기"; Flags: nowait postinstall skipifsilent

[Tasks]
Name: "desktopicon"; Description: "바탕화면에 바로가기 만들기 (누르면 설정 홈 화면이 열립니다)"
Name: "tailscale"; Description: "Tailscale 자동 설치 (두 PC 를 안전하게 연결하는 무료 VPN · 이미 설치되어 있으면 표시되지 않음)"; Check: NeedTailscale

[Code]
var
  DownloadPage: TDownloadWizardPage;
  TailscaleReady: Boolean;

function NeedTailscale(): Boolean;
begin
  Result := not (FileExists(ExpandConstant('{commonpf64}\Tailscale\tailscale.exe')) or
                 FileExists(ExpandConstant('{commonpf32}\Tailscale\tailscale.exe')));
end;

procedure InitializeWizard();
begin
  DownloadPage := CreateDownloadPage(SetupMessage(msgWizardPreparing), SetupMessage(msgPreparingDesc), nil);
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;   { 다운로드에 실패해도 설치는 계속 진행한다 (Tailscale 은 나중에 앱에서 설치 가능) }
  if (CurPageID = wpReady) and WizardIsTaskSelected('tailscale') then
  begin
    TailscaleReady := False;
    DownloadPage.Clear;
    DownloadPage.Add('https://pkgs.tailscale.com/stable/tailscale-setup-latest-amd64.msi', 'tailscale-setup.msi', '');
    DownloadPage.Show;
    try
      try
        DownloadPage.Download;
        TailscaleReady := True;
      except
        if DownloadPage.AbortedByUser then
          Log('Tailscale download aborted by user')
        else
          SuppressibleMsgBox('Tailscale 설치 파일을 내려받지 못했습니다.' + #13#10 +
            '프로그램 설치는 계속 진행됩니다. 나중에 프로그램의 설정 화면에서 설치할 수 있습니다.' + #13#10#13#10 +
            GetExceptionMessage, mbError, MB_OK, IDOK);
      end;
    finally
      DownloadPage.Hide;
    end;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var ResultCode: Integer;
begin
  if (CurStep = ssPostInstall) and TailscaleReady then
  begin
    WizardForm.StatusLabel.Caption := 'Tailscale 설치 중...';
    if not Exec('msiexec.exe', '/i "' + ExpandConstant('{tmp}\tailscale-setup.msi') + '" /qn /norestart', '',
                SW_HIDE, ewWaitUntilTerminated, ResultCode) or ((ResultCode <> 0) and (ResultCode <> 3010)) then
      SuppressibleMsgBox('Tailscale 자동 설치에 실패했습니다 (코드 ' + IntToStr(ResultCode) + ').' + #13#10 +
        'https://tailscale.com/download 에서 직접 설치해 주세요.', mbError, MB_OK, IDOK);
  end;
end;
