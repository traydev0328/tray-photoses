# TRAY CAPTION

강단 PC 의 PowerPoint 찬양 가사를 **OCR 없이 COM API 로 100% 정확하게 추출**해서, 방송 PC 의 OBS 영상 하단에 자동으로 자막을 합성하는 시스템입니다.

```
[강단 PC]                       [Tailscale VPN]                [방송 PC]
PowerPoint ─COM→ tray-caption-agent ──WebSocket──→ tray-caption-server ──→ /overlay (OBS 브라우저 소스)
                                                                       └──→ /monitor (운영자 진단/수동 조작)
```

## 폴더 구조
| 경로 | 설명 |
| --- | --- |
| `tray-caption-agent/` | 강단 PC 에이전트 (PowerPoint COM 감시, 텍스트 추출, 전송, 트레이 아이콘) |
| `tray-caption-server/` | 방송 PC 서버 (WS 중계, 상태/freeze, override API, `static/overlay.html`, `static/monitor.html`) |
| `installer/` | PyInstaller 빌드 배치파일 + Inno Setup 스크립트 2개 + 아이콘 |
| `docs/GUIDE.md` | 원리 · 구조 · 사용설명서 |
| `tests/` | pytest 26개 + E2E 스크린샷 스크립트 (`docs/screenshots/` 에 결과 16+장) |

## 빠른 실행 (개발)
```bash
# 방송 PC
cd tray-caption-server && pip install -r requirements.txt && python main.py          # Windows 는 트레이 아이콘, --no-tray 로 콘솔 실행
# 강단 PC (Windows + PowerPoint 필요)
cd tray-caption-agent && pip install -r requirements.txt
#   config.json 의 server_url 을  ws://<방송PC Tailscale IP>:8765/agent  로 수정
python main.py
```
- OBS: 브라우저 소스 URL `http://localhost:8765/overlay`, 1920×1080, **"장면이 보이지 않을 때 소스 새로고침" 끄기**
- 모니터: `http://localhost:8765/monitor`
- PowerPoint 없이 시연: `python main.py --demo 찬양.pptx --interval 3 --no-tray` (`python tests/make_sample_pptx.py 샘플.pptx` 로 샘플 생성)

## PC 1대로 테스트하기 (Tailscale 불필요)
1. `TrayCaptionServer.exe` 실행 (트레이에 아이콘 생성)
2. `TrayCaptionAgent.exe` 실행 (`config.json` 기본값이 `ws://127.0.0.1:8765/agent` 이므로 수정 불필요)
3. PowerPoint 에서 찬양 PPT 를 **슬라이드쇼(F5)** 로 실행
4. 브라우저에서 `http://localhost:8765/monitor` (진단) / `http://localhost:8765/overlay?bg=1` (자막 미리보기, `bg=1` 은 어두운 배경)
5. OBS 에서는 브라우저 소스 URL `http://localhost:8765/overlay` 사용

## 설정
**agent `config.json`**: `server_url`, `auth_token`, `font_size_ratio`(0.8), `poll_interval_sec`(0.2), `manual_overrides`(`{"12": "수동 가사"}` 또는 `{"찬양.pptx#12": "..."}`)
**server `config.json`**: `port`(8765), `heartbeat_timeout_sec`(5), `auth_token`, `allow_remote_override`(기본 false: `/override/*` 는 방송 PC 본인만 호출 가능)
**AI 교정 (v1.3)**: 모든 OCR 가사에 AI 띄어쓰기·맞춤법 교정을 적용합니다(`ai_correct_enabled`, 기본 켜짐).
기본 백엔드는 **HARI 무료 AI 라우터**(`ai_correct_provider="hari"`, 내장 앱 키)라 **설치 직후 키 입력 없이** 동작합니다.
무료 티어 API(Groq/Gemini/OpenAI 호환)를 쓰며, **키가 없거나 인터넷·한도·시간 초과 문제가 있으면 기존 오프라인 교정기(`korean_corrector`) 결과로 그대로 방송**합니다.
같은 가사는 한 번만 호출하고 메모리 캐시(6시간·512개)로 즉시 돌려줍니다. 설정: 이미지 가사(OCR) 탭 → AI 띄어쓰기·맞춤법 교정 (`docs/AI.md`).

## 네트워크 (Tailscale)
양쪽 PC 에 Tailscale 설치·같은 계정 로그인 → 방송 PC 에서 `tailscale ip -4` → agent 의 `server_url` 에 입력. 서버 설치 프로그램은 방화벽 규칙을 Tailscale 대역(100.64.0.0/10)과 로컬로만 허용합니다.

## 빌드 / 설치 파일 (Windows)
`installer\build_all.bat` (Python 3.11+, Inno Setup 6 필요) → `installer\Output\TrayCaptionAgent_Setup.exe`, `TrayCaptionServer_Setup.exe`

### 릴리스 (태그 푸시 → 자동 배포)
```bash
git tag v1.0.0 && git push origin v1.0.0     # Windows 에서 빌드 후 Releases 에 exe 4개 자동 첨부
```
또는 GitHub Actions 탭 > `release` > Run workflow 에서 태그 이름을 입력합니다.

## 동작 규칙 요약
- 텍스트 상자 중 **최대 폰트 크기의 80% 이상**만 가사로 채택 (미리보기/로고/페이지번호 제외), 숨김 슬라이드는 prev/next 에서 건너뜀
- 슬라이드 변경: COM 이벤트 + 0.2초 폴링 백업 / PowerPoint 없음·슬라이드쇼 아님 → 5초 재시도·추출 보류
- 에이전트↔서버 끊김: 서버는 마지막 자막 **freeze**, 에이전트는 1→2→4→8→15초 백오프 재연결 후 현재 상태 재전송
- 오버레이는 WS 가 끊겨도 화면을 지우지 않고 조용히 재연결
- 수동 텍스트 교체는 다음 슬라이드가 넘어오면 자동 해제

## 검증 현황 (정직한 표기)
| 항목 | 상태 |
| --- | --- |
| 텍스트 추출 규칙 / 캐시 / 서버 / freeze / override / 재연결 / 토큰 | ✅ 자동 테스트 26개 통과 (Linux, python-pptx 로 슬라이드쇼 모사) |
| 오버레이·모니터 화면, 수동 조작 3종, freeze 화면 | ✅ Chromium 으로 실제 렌더링·클릭 후 스크린샷 확인 |
| 에이전트·서버 `main.py` 콘솔 실행 | ✅ 데모 모드로 슬라이드 4장 전송 확인 |
| **실제 PowerPoint COM 연동 (`ComBackend`)** | ⚠️ **미검증** — Linux 에서는 PowerPoint 가 없어 실행 불가. pywin32 문서 기준으로 작성했으므로 **Windows 실기 리허설 필수** |
| 트레이 아이콘 동작, PyInstaller exe, Inno Setup 설치 파일 | ⚠️ **미검증** (Windows 전용). 아이콘 그림만 확인 |
| 지연시간 수치 | 로컬 루프백 기준 1~2ms 측정. 실제 Tailscale 구간 수치는 현장 측정 필요 |
| **AI 교정기 (v1.3)** | ✅ 자동 테스트 33개(캐시·백업·이상 응답 방어·프롬프트/요청·OcrPrep 연결) + 전체 199 passed / 1 skipped. ⚠️ **실제 Groq/Gemini 호출은 미검증** — 이 환경에 무료 API 키가 없습니다. 설정 화면 '교정 시험'으로 확인 |
