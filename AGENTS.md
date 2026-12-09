# AGENTS.md

나라장터(조달청) OpenAPI로 수요기관 연락처와 발주(입찰공고)를 조회하고 엑셀로 내려받는 Streamlit 웹앱.
사용자는 초보자이며, 앱은 Streamlit Community Cloud에 배포해 링크로 공유한다.

## 구조

- `app.py` — Streamlit 화면 (탭 4개: 수요기관 찾기 / 발주 조회 / 납품요구 검색 / 업체·품목 조달실적), 설정·비밀번호·캐시
- `narajangter/api.py` — API 호출: 기간 분할(입찰공고·계약정보 7일, 납품요구·특정품목 28일), 호출 상한(`CallBudget`, 인증키별 하루 추정 `DailyCounter`), 업체·품목 구간 단위 이어 받기(`Window`), 페이지 넘김, 건명 필터, 오류 → 한국어 메시지(`ApiError`)
- `narajangter/tables.py` — 영문 필드 → 한글 열 변환, 엑셀(.xlsx) 생성·서식
- `tests/` — pytest. 실제 API는 호출하지 않고 가짜 세션으로 검증
- `.claude/skills/ui-ux-pro-max/` — 외부(MIT) 디자인 스킬을 그대로 복사한 것. **앱 코드가 아니며 리뷰 대상 아님**

## 명령

```bash
pip install -r requirements-dev.txt
pytest -q
streamlit run app.py   # SERVICE_KEY 필요 (.streamlit/secrets.toml 또는 환경변수)
```

## 규칙

- 인증키(`SERVICE_KEY`)와 `APP_PASSWORD`는 코드·커밋에 절대 넣지 않는다. `.streamlit/secrets.toml`은 gitignore 대상.
- 화면에 보여주는 오류 문구에 요청 URL·예외 원문을 그대로 넣지 않는다(URL에 인증키가 들어 있음). 필요하면 `redact()`를 쓴다.
- 화면 문구·오류 메시지는 초보자가 이해할 수 있는 한국어로 쓴다.
- API 명세 근거는 `docs/REVIEW.md`의 "API 근거" 절. 필드·파라미터를 바꿀 때 그 명세와 맞춘다.

## Review guidelines

- 리뷰 범위는 `app.py`, `narajangter/`, `tests/`, 문서(`README.md`, `docs/`). `.claude/skills/`는 제외.
- 우선순위: (1) 인증키 노출·비밀번호 우회 등 보안 (2) API 명세와 불일치(엔드포인트, 파라미터, 기간 제한)
  (3) 데이터 누락(페이지 넘김, 기간 경계, 중복 제거) (4) 하루 호출 한도를 낭비하는 동작 (5) 엑셀 결과 오류.
- 수요기관·납품요구·계약정보 API는 실제 키로 검증했고, 입찰공고 API는 실데이터 미검증이다. 응답 해석은 `narajangter/api.py`의 `_parse`에 모여 있다.
- 문서에 없고 실측으로 확인한 API 동작(기간 1년 제한, 오류 래퍼, `dminsttBizno` 등)은 `docs/REVIEW.md` 3절에 "실측"으로 표시했다.
- 자세한 검수 체크리스트: `docs/REVIEW.md`.
