# 리뷰모아 (ReviewMoa)

검색어 하나로 맛집·제품·영화·서비스 리뷰를 모아 **요약 → 상세 분석 → 유사 항목 비교 → 가격**까지 단계적으로 보여주는 통합 리뷰 플랫폼.
(기획서: 화이트 미니멀 / 모바일 퍼스트 / 선택적 로그인 / 무료 LLM)

## 빠른 시작 (Windows 11)
1. Python 3.11+ 와 Node.js 18+ 를 설치합니다.
2. `reviewmoa\start-dev.bat` 을 더블클릭 → 최초 실행 시 가상환경·패키지를 자동 설치하고 서버 2개를 띄웁니다.
3. 브라우저에서 <http://localhost:3000> 접속.

수동 실행:
```bash
# 터미널 1 — 백엔드 (위치: reviewmoa/backend)
python -m venv .venv && .venv\Scripts\activate      # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env                                # macOS/Linux: cp
uvicorn app.main:app --reload                         # http://127.0.0.1:8000/docs 에서 API 문서
# 터미널 2 — 프론트 (위치: reviewmoa/frontend)
npm install && npm run dev                            # http://localhost:3000
```

## 동작 모드 (중요)
| 설정 | 결과 |
|---|---|
| 키 없음 (기본) | **데모 데이터**(합성)로 전체 기능 시연. UI에 "데모 데이터" 배너가 항상 표시됨 |
| `NAVER_CLIENT_ID/SECRET` 설정 | 네이버 블로그·쇼핑·지역 검색 **실데이터** (무료, https://developers.naver.com 에서 발급) |
| `GEMINI_API_KEY` 설정 | Gemini 무료 티어로 요약·장단점·키워드·2차 신뢰도 생성. 없거나 쿼터 초과 시 **통계 기반 폴백** |

> 네이버 블로그 검색 API는 본문 전체가 아닌 **요약 스니펫(약 100자)** 만 제공하므로, 실데이터 분석은 스니펫 기준입니다.
> 무료 LLM 쿼터는 Google 정책에 따르며 변동될 수 있습니다(기획서 TODO: 실제 한도 확인 필요). 앱은 분당 10회로 자체 제한하고 429 시 1분간 호출을 멈춥니다.

## 구조
```
reviewmoa/
├── backend/app/
│   ├── api/routes.py     # 검색·리포트·비교·인증·즐겨찾기·기록·알림 API
│   ├── crawler/          # naver.py(실데이터) / demo.py(합성) / base.py(재시도·정리)
│   ├── ai/               # category(카테고리 판단) lexicon(감성·장단점·키워드) abuse(어뷰징 1차) llm(Gemini) summarizer(요약+2차 신뢰도)
│   ├── cache/manager.py  # 카테고리별 TTL: 제품 24h · 서비스 48h · 기타 72h · 맛집/영화 96h
│   ├── price/service.py  # 제품: 최저가+추이(검색 시마다 스냅샷 누적) / 비상품: 리뷰 속 금액 중앙값 지표
│   ├── models/tables.py  # SQLAlchemy (SQLite 기본, DATABASE_URL 로 PostgreSQL 전환)
│   └── service.py        # 파이프라인 조립
└── frontend/             # Next.js(App Router)+TS+Tailwind, 차트는 의존성 없는 SVG
```
핵심 동작: 카테고리 자동판단(+수동 보정, 보정 결과는 그 사용자 검색에만 적용) → 캐시 확인 → 수집 → 어뷰징 1차 필터 → 요약/신뢰도 → 가격·지표 → 리포트.
- 어뷰징: 반복·복붙, 광고/협찬 문구, 동일 작성자 다수, 날짜 집중, 도배 문자, 너무 짧음 → 리뷰별 신뢰도. **원본은 의심 리뷰까지 항상 노출**(체크박스로 숨김 가능).
- 비교: "유사 항목 비교" 클릭 시에만 수집(쿼터 절약). 제품=쇼핑 결과의 다른 브랜드, 맛집/서비스=네이버 지역의 다른 장소, 그 외=LLM 제안. 후보 분석은 AI 없이 통계 기반.
- 오류 처리: 재시도(5xx/네트워크, 지수 백오프) · "일부 소스 응답 없음" 안내 · AI 실패 시 통계 폴백 · 가격 매칭 실패 시 섹션 숨김.

## 테스트
```bash
cd backend  && pytest                 # 22개: 감성·어뷰징·카테고리·캐시TTL·가격지표·API통합·인증·LLM/네이버 모킹
cd frontend && npm test && npm run build
```

## 구현 상태 (정직한 보고)
| 항목 | 상태 |
|---|---|
| 검색/카테고리 자동판단·수동보정, 요약/상세/비교 3단계, 가격/지표, 어뷰징 1·2차, 캐시, 선택적 로그인·즐겨찾기·기록·알림 설정 저장 | ✅ 구현 + 자동테스트 + 브라우저(Playwright, 모바일 뷰) 실행 확인 — **데모 데이터 기준** |
| 네이버 어댑터 | ⚠️ 구현, **모킹 테스트만** 통과. 실제 네이버 서버 호출은 키가 없어 미검증 |
| Gemini 연동 | ⚠️ 구현, **모킹 테스트만** 통과(성공/429/깨진 JSON/AI 경로). 실제 호출 미검증 |
| PostgreSQL | ⚠️ 코드는 호환(SQLAlchemy)이나 SQLite로만 실행·테스트. `psycopg` 설치 필요 |
| 가격 알림 **발송** | ❌ 기획서대로 웹에서는 보류(설정 저장만). 앱 출시 시 이메일+푸시 |
| 성능 수치 | 측정하지 않음 (성능 향상 주장 없음) |
| 감성분석 정확도 | 규칙 기반이라 **오분류 가능**. 정량 평가(정답셋 대비)는 하지 않음 |
| 호스팅/배포, 수익 모델, 안드로이드 앱, 다국어 | 기획서상 보류/향후 |
