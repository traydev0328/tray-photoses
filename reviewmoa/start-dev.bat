@echo off
REM 리뷰모아 개발 서버 실행 (Windows). 최초 1회 setup 포함. 백엔드 8000, 프론트 3000
cd /d %~dp0backend
if not exist .venv ( python -m venv .venv && call .venv\Scripts\activate && pip install -r requirements.txt ) else ( call .venv\Scripts\activate )
if not exist .env copy .env.example .env
start "ReviewMoa Backend" cmd /k "cd /d %~dp0backend && .venv\Scripts\activate && uvicorn app.main:app --reload --port 8000"
cd /d %~dp0frontend
if not exist node_modules call npm install
start "ReviewMoa Frontend" cmd /k "cd /d %~dp0frontend && npm run dev"
echo 브라우저에서 http://localhost:3000 을 여세요.
