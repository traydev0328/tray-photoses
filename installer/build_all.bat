@echo off
REM TRAY CAPTION 전체 빌드 (Windows). 사전 준비: Python 3.11+, Inno Setup 6 (iscc 가 PATH 에 있어야 함)
setlocal
cd /d %~dp0\..

echo [1/4] 에이전트 exe 빌드
pushd tray-caption-agent
pip install -r requirements.txt || goto :fail
pyinstaller --noconfirm --onefile --windowed --icon=..\installer\icon.ico --name=TrayCaptionAgent ^
  --add-data "ui;ui" --hidden-import=win32timezone --hidden-import=pythoncom --hidden-import=win32com.client main.py || goto :fail
popd

echo [2/4] 서버 exe 빌드 (static 폴더 포함)
pushd tray-caption-server
pip install -r requirements.txt || goto :fail
pyinstaller --noconfirm --onefile --windowed --icon=..\installer\icon.ico --name=TrayCaptionServer ^
  --add-data "static;static" main.py || goto :fail
popd

echo [3/4] 에이전트 설치 프로그램
iscc installer\tray-caption-agent-setup.iss || goto :fail
echo [4/4] 서버 설치 프로그램
iscc installer\tray-caption-server-setup.iss || goto :fail

echo.
echo 완료: installer\Output\TrayCaptionAgent_Setup.exe / TrayCaptionServer_Setup.exe
exit /b 0
:fail
echo 빌드 실패
exit /b 1
