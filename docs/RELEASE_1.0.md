# TRAY CAPTION 1.0

## 구성
- **Agent (강단 PC)**: PowerPoint 연동, 글자/이미지(OCR) 가사 추출, 설정 GUI(127.0.0.1:8766)
- **Server (방송 PC/노트북)**: 오버레이(`/overlay`), 모니터(`/monitor`), 설정(`/settings`), **컨트롤 덱(`/deck`)**
- 두 PC 는 Tailscale(설치 파일이 자동 설치) 로 연결, 글자 텍스트만 전송

## 1.0 주요 기능
| 기능 | 문서 |
|---|---|
| 설정 GUI 전체, 디자인 프리셋·상세 조작, 주소 변경, Tailscale 자동 설치 | SETTINGS_GUI.md |
| 이미지 가사 OCR (PP-OCRv5 한국어, 오프라인), PPT 열면 전체 사전 처리, 띄어쓰기/누락 낱말 복구 | OCR.md |
| 컨트롤 덱: E 자막 끄기, F 고정, ←/→ 슬라이드, A 승인, X 수정, HTTP API | CONTROL_DECK.md |
| 2단 검수: 자동 의심 사유 → 사람이 승인/수정, 수정본 기억, off/warn/strict | CONTROL_DECK.md |
| 바로가기는 항상 설정 홈, 자동 실행만 `--background` | OCR.md |

## 최적화 (측정값은 개발 환경 Linux 4코어 기준, Windows 방송 PC 실측 아님)
- 슬라이드 전환 → 전송: 사전 준비 후 1~2ms (캐시 조회만)
- OCR 1장: 약 350ms(4스레드) / 540ms(2스레드, 기본=코어 절반). 검출 해상도 1280 고정(1920 은 2배 느리고 오히려 오인식 발생)
- 같은 그림이 다시 나오면(다른 PPT 포함) 내용 해시 캐시로 OCR 생략
- 쇼/OCR 할 일이 없으면 폴링 1초로 낮춤(시작·전환은 COM 이벤트가 즉시 깨움)
- OCR 스레드 낮은 우선순위(Windows), 오버레이 `contain`/`will-change`, 전체 가사 사전 렌더링, 변하지 않은 상태는 오버레이로 재전송 안 함
- 시도했지만 효과 없어 넣지 않은 것: onnxruntime inter_op 스레드/메모리 아레나 조정(측정상 차이 없음)

## 알려진 한계
- 실제 Windows PowerPoint(슬라이드 내보내기, ←/→ 명령), 실제 방송 PC/두 PC 연결, Stream Deck 실기기는 직접 시험하지 못함
- OCR 정확도는 합성 이미지 + 실제 화면 캡처 1장 기준. 다른 서체/배경은 현장 확인 필요 (엄격 검수 모드로 보완 가능)
- 설치 파일 서명 없음(SmartScreen 경고), 에이전트 exe 약 130MB
