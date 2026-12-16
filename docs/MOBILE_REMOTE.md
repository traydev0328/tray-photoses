# TRAY CAPTION Remote (모바일 QR 리모컨)

방송실 PC 의 `TrayCaptionServer` 와 **같은 와이파이**에서 동작하는 안드로이드 앱.
PC 화면의 QR 을 한 번 스캔하면 자막 리모컨·검수·AI 교정 대시보드가 폰에서 바로 열린다.

- APK: `TRAY_CAPTION_Remote_v1.0.apk` (약 33MB, `com.tray.captionremote`, minSdk 26 / targetSdk 35)
- 소스: `work/tray_caption_mobile/` (Kotlin + Jetpack Compose, CameraX + ML Kit 바코드)
- 서버 추가분: `tray-caption-server/mobile_api.py`, `qr_encode.py`, `static/remote.html`

## 1. 연결 흐름

1. PC 서버 실행 → 컨트롤 덱(`/deck`) 상단의 **📱 모바일 QR** → `/remote` 페이지.
2. `/remote` 는 LAN IP·포트·페어링 토큰이 담긴 QR 을 띄운다.
   QR 내용: `traycaption://pair?h=<IP>&p=<PORT>&t=<토큰>&v=1` (ASCII, 오류정정 M)
3. 앱에서 QR 스캔 → 저장된 토큰으로 `/api/pair/register` 호출 → 실시간 WebSocket(`/client`) 연결.
4. 다음부터는 "최근 연결한 방송실 PC" 에서 1탭 재연결(앱 재실행 시 마지막 PC 로 자동 재연결 시도).

수동 입력도 지원한다(`192.168.0.5:8765` + 토큰, 또는 `http://IP:PORT/?pair=<토큰>`).
다른 망이면 Tailscale 주소(100.x.x.x)를 직접 넣는다.

## 2. 서버 API (추가분)

| 메서드 | 경로 | 권한 | 설명 |
| --- | --- | --- | --- |
| GET | `/api/qr` | localhost(또는 원격 허용) | IP·포트·토큰·pair URI·최근 기기 목록 |
| GET | `/api/qr.png?scale=8` | localhost(또는 원격 허용) | QR PNG (외부 패키지 없이 생성) |
| GET | `/api/qr.svg` | localhost(또는 원격 허용) | QR SVG (PC 화면용) |
| POST | `/api/pair/rotate` | localhost | 토큰 재발급(기존 토큰·기기 목록 무효) |
| POST | `/api/pair/check` | 토큰 | 연결 테스트(서버 이름·버전·에이전트 상태) |
| POST | `/api/pair/register` | 토큰 | 기기 이름/모델 기록(최근 연결 목록, 최대 8대) |
| GET | `/api/mobile/state` | 읽기 | 대시보드 한 번에(서버·에이전트·자막·검수 집계·AI) |
| GET | `/api/mobile/review?filter=flag&offset=0&limit=100` | 읽기 | 검수 목록 페이징 |
| GET | `/api/ai` | 읽기 | AI 교정 상태 + 최근 원문↔교정 로그 |
| POST | `/api/ai/report` | 토큰 | 에이전트가 AI 상태를 보고(아래 프로토콜) |

기존 `POST /api/ctl`, `/api/review/*` 는 **로컬이 아니어도 `X-Tray-Pair` 토큰이 맞으면** 통과한다
(`deck_api._guard`). 설정 변경(`PUT /api/config` 등)은 여전히 localhost 전용이다.

페어링 토큰은 `config.json` 이 아니라 앱 폴더의 `pair.json` 에 저장한다
(테스트/배포에서 `TRAY_CAPTION_PAIR_PATH` 로 위치를 바꿀 수 있다).

## 3. AI 교정 대시보드 프로토콜

AI 값은 **강단 PC 에이전트가 보낸 것만** 표시한다. 아직 오지 않으면 앱은 "에이전트 AI 상태 대기"로 표시한다(가짜 값 없음).

에이전트 → 서버 WebSocket(`/agent`) 메시지:

```json
{"type": "ai_status", "provider": "hari", "provider_label": "HARI 무료 체인",
 "model": "free-chain", "models": ["free-chain"], "enabled": true,
 "calls_today": 31, "cache_hits": 12, "cache_size": 40, "last_ms": 610,
 "last_error": ""}
```

```json
{"type": "ai_log", "items": [{"original": "겸손히 내 마음 드림니다",
 "corrected": "겸손히 내 마음 드립니다", "provider": "hari", "model": "free-chain",
 "ms": 620, "source": "ai"}]}
```

`slide_update` 에 `raw`(교정 전)와 `ai`(프로바이더/모델/ms)를 실어 보내도 서버가 자동으로 교정 로그를 만든다.
사람이 검수에서 고친 문장(`POST /api/review/correct`)도 같은 로그에 `source=human` 으로 쌓인다.
키 같은 비밀값은 저장·노출하지 않는다(마스킹된 필드만 반영).

## 4. 앱 화면

- **대시보드**: 연결 배지·왕복 지연(HTTP 핑 실측)·에이전트 상태·슬라이드 번호·자막 상태(송출/숨김/고정/검수 대기),
  대형 실시간 자막 + 이전/다음 줄, 원탭 자막 끄기/고정/다음, 검수·수신율 지표, AI 요약 카드.
- **리모컨**: 자막 끄기/켜기, 고정/해제, 이전·다음·처음·끝, 승인/수정/되돌리기, 에이전트 재연결, 오버레이 새로고침,
  자막 직접 입력 송출(`/override/text`, 빈 값이면 수동 자막 해제).
- **검수**: 의심 슬라이드만 보기, 원탭 승인, 수정(원문 취소선 + 교정문), 되돌리기, 의심 모두 승인.
- **AI**: 프로바이더·모델·체인, 오늘 호출 수, 캐시 적중률, 최근 응답 ms, 원문 → 교정 로그.

UI: 다크(#08090C) + 민트(#3DDC97), 20dp 라운드 카드, 스프링 눌림 모션, 햅틱.

## 5. 빌드

```bash
cd work/tray_caption_mobile
export JAVA_HOME=/workspace/toolchain/jdk-17.0.21+9
export ANDROID_HOME=/workspace/toolchain/android-sdk
/workspace/toolchain/gradle-8.7/bin/gradle :app:testDebugUnitTest
/workspace/toolchain/gradle-8.7/bin/gradle :app:assembleRelease   # keystore.properties 로 서명
```

산출물: `app/build/outputs/apk/release/app-release.apk`
서명: `keys/tray-caption-remote.keystore`(로컬, `keystore.properties` 는 600 권한).

## 6. 보안

- 토큰은 QR(=PC 화면)에서만 노출되고, `/api/qr*` 는 기본적으로 localhost 에서만 열린다.
- 조작·검수 API 는 토큰 없이는 외부에서 403. 토큰 재발급 시 기존 폰은 다시 스캔해야 한다.
- 앱은 방송실 PC 하고만 통신하며 외부 서버로 자막·계정 정보를 보내지 않는다.
- 평문 http 는 사설망 전용을 전제로 허용(`network_security_config.xml`). 외부 노출 시 Tailscale 권장.

## 7. 검증 상태

- 서버: `pytest` 220 통과(모바일 관련 14건 신규), QR 은 zxing-cpp/OpenCV 로 실제 디코드해 URI 일치 확인.
- 앱: JVM 단위 테스트 15건 통과(QR URI 파싱, 상태 JSON 파싱, AI 로그, 액션 라벨), `assembleRelease` 서명 APK 빌드 성공.
- 실기기(S23 Ultra) 설치·QR 스캔·조작은 미확인(`NOT_RUN`) — 폰과 PC 를 같은 망에 두고 `/remote` QR 로 확인 필요.
