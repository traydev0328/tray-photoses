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
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

[Files]
; overlay.html / monitor.html 은 exe 안에 포함되어 있다(--add-data). 참고/수정용 사본도 함께 설치.
Source: "..\tray-caption-server\dist\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\tray-caption-server\config.json"; DestDir: "{app}"; Flags: onlyifdoesntexist uninsneveruninstall
Source: "..\tray-caption-server\static\*"; DestDir: "{app}\static"; Flags: ignoreversion

[Dirs]
Name: "{app}"; Permissions: users-modify
Name: "{app}\logs"; Permissions: users-modify

[Icons]
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\모니터 열기"; Filename: "http://localhost:8765/monitor"
Name: "{group}\설정 열기"; Filename: "{app}\{#AppExe}"; Parameters: "--open-settings"
Name: "{group}\제거"; Filename: "{uninstallexe}"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "TrayCaptionServer"; ValueData: """{app}\{#AppExe}"" --background"; Flags: uninsdeletevalue

[Run]
; 방화벽: Tailscale 대역(100.64.0.0/10) 및 로컬 PC 에서 오는 트래픽만 허용
Filename: "netsh"; Parameters: "advfirewall firewall add rule name=""TRAY CAPTION Server (Tailscale)"" dir=in action=allow protocol=TCP localport=8765 remoteip=100.64.0.0/10,127.0.0.1"; Flags: runhidden
Filename: "{app}\{#AppExe}"; Parameters: "--open-settings"; Description: "TRAY CAPTION Server 실행하고 설정 화면 열기"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "netsh"; Parameters: "advfirewall firewall delete rule name=""TRAY CAPTION Server (Tailscale)"""; Flags: runhidden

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
