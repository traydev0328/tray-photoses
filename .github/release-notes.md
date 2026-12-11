## 받을 파일

| 파일 | 용도 |
| --- | --- |
| `TrayCaptionAgent_Setup.exe` | **강단 PC** 설치 프로그램 |
| `TrayCaptionServer_Setup.exe` | **방송 PC** 설치 프로그램 |
| `TrayCaptionAgent.exe`, `TrayCaptionServer.exe` | 설치 없이 바로 실행 (테스트용) |

## PC 1대로 테스트
서버 exe 실행 → 에이전트 exe 실행 → PowerPoint 슬라이드쇼(F5) → `http://localhost:8765/monitor`

## 주의
- 서명되지 않은 exe라 Windows SmartScreen 경고가 나올 수 있습니다. "추가 정보 → 실행"을 누르세요.
- 2대 구성(Tailscale) 실전과 장시간 운영은 예배 전 리허설로 확인해 주세요.
- 사용설명서: `docs/TRAY_CAPTION_완전본.pdf`
