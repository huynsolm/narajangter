# 검수 요청서 (Codex 리뷰용)

## 1. 무엇을 만들었나

나라장터 OpenAPI를 이용한 Streamlit 웹앱.

| 기능 | 내용 | 코드 |
|---|---|---|
| 수요기관 찾기 | 기관명 일부/코드로 검색 → 주소·전화·팩스·홈페이지·기관유형 표 → 엑셀 | `app.py: institution_tab`, `api.py: search_institutions` |
| 발주 조회 | 기관 + 기간 + 업무구분(물품/공사/용역/외자)으로 입찰공고 수집 → 표, 담당자 연락처 요약 → 엑셀(3개 시트) | `app.py: bids_tab`, `api.py: search_bids` |
| 공유 | Streamlit Cloud 배포, secrets로 인증키 주입, 선택적 접속 비밀번호 | `app.py: setting, check_password` |

커밋: `b0d38b9`(앱), `fcc0ee4`(외부 스킬 추가 — 리뷰 제외), 이후 커밋(이 문서, 비밀번호 비교 수정).

## 2. 검증한 것 / 못 한 것

| 항목 | 상태 |
|---|---|
| 단위 테스트 (`pytest -q`) | ✅ 통과. 응답 파싱, 게이트웨이 오류(JSON·XML), 페이지 넘김, 7일 분할, 중복 제거, 엑셀 서식 |
| 브라우저 동작 (가짜 API 데이터) | ✅ 기관 검색 → 행 선택 → 발주 탭 자동 채움 → 조회 → 엑셀 다운로드(시트 3개) 확인 |
| 잘못된 키로 실제 API 호출 | ✅ HTTP 403 + `OpenAPI_ServiceResponse` JSON 형태 확인 → `_parse`가 처리 |
| **유효한 키로 실제 API 호출** | ❌ **미검증**. 키가 없어 정상 응답 형태(`response.body.items` 구조)는 명세 기반 가정 |

## 3. API 근거 (공공데이터포털 명세·참고문서에서 직접 확인, 2026-12-08)

**조달청_나라장터 사용자정보 서비스** — `https://apis.data.go.kr/1230000/ao/UsrInfoService02`
- `getDminsttInfo02` 수요기관정보조회 (개발계정 일 10,000회)
- `inqryDiv`: 1=등록일 기준, 2=변경일 기준, 3=사업자등록번호 기준
- `inqryBgnDt`/`inqryEndDt`: `YYYYMMDDHHMM`, 조회구분 1·2에서 필수. **최대 기간은 문서에 없음**
- `dminsttNm`, `dminsttCd`: 조회구분 1·2에서 선택

**조달청_나라장터 입찰공고정보서비스** — `https://apis.data.go.kr/1230000/ad/BidPublicInfoService02`
- `getBidPblancListInfo{Thng,Cnstwk,Servc,Frgcpt}PPSSrch02` 나라장터검색조건에 의한 입찰공고 물품/공사/용역/외자 조회 (개발계정 일 1,000회)
- `inqryDiv`: 1=공고게시일시, 2=개찰일시
- **조회기간 최대 7일** (2026-11-10 변경, 기존 1개월)
- `dminsttNm`, `ntceInsttNm`, `bidNtceNm`: 일부 입력 검색 가능

## 4. 특히 봐 주었으면 하는 곳

1. **`api.py: search_institutions`의 기간 처리** — 등록기간이 필수라 `1900-01-01 ~ 오늘`로 한 번 요청하고,
   오류면(인증키·호출한도 오류 제외) 2000년~올해를 연 단위로 재요청한다. 최악 시 약 27회 이상 호출.
   더 나은 방법(예: 오류 코드별 분기, 시작연도 조정)이 있는지.
2. **`api.py: _get_all` 종료 조건** — `len(rows) >= totalCount` 또는 빈 페이지에서 멈춤, 최대 50페이지(5,000건).
   상한에 걸려 잘리는 경우 사용자에게 알리지 않는다. 알림이 필요한지.
3. **`api.py: _parse`의 응답 형태 가정** — `items`가 list / `{"item": list}` / `{"item": dict}` / `""` 인 경우 처리.
4. **`api.py: _get` 재시도** — 네트워크 예외만 3회 재시도, HTTP 5xx는 재시도하지 않음.
5. **`app.py`의 캐시** — `st.cache_data(ttl=3600)`의 키에 인증키가 포함됨(해시로만 저장). 다중 사용자 환경에서 문제 없는지.
6. **`app.py: check_password`** — `hmac.compare_digest`를 bytes로 비교 (str 비교 시 한글 비밀번호에서 TypeError 나던 문제 수정).
7. **`tables.py: to_excel`** — 금액 열 숫자 변환, URL 하이퍼링크, 열 너비 계산.
8. **README 안내 정확성** — 초보자가 따라 할 수 있는지, 인증키 노출 위험이 없는지.

## 5. 알려진 한계 (의도된 것)

- 발주 조회 기간은 최대 180일 (7일 × 업무구분 수만큼 호출 → 일 1,000회 한도 보호).
- 수요기관명 검색은 서버의 일부 일치 검색에 의존. 공고기관과 수요기관이 다른 공고는 수요기관 기준으로만 잡힌다.
- 화면 다국어/모바일 최적화는 범위 밖.

## 6. 리뷰 결과 회신 형식 (제안)

각 지적마다: `파일:줄` · 심각도(치명/중요/사소) · 문제 · 재현 조건 · 수정 제안.
