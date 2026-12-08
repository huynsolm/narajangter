# 검수 요청서 (Codex 리뷰용)

## 1. 무엇을 만들었나

나라장터 OpenAPI를 이용한 Streamlit 웹앱.

| 기능 | 내용 | 코드 |
|---|---|---|
| 수요기관 찾기 | 기관명 일부/코드로 검색 → 주소·전화·팩스·홈페이지·기관유형 표 → 엑셀 | `app.py: institution_tab`, `api.py: search_institutions` |
| 발주 조회 | 기관 + 기간 + 업무구분(물품/공사/용역/외자)으로 입찰공고 수집 → 표, 담당자 연락처 요약 → 엑셀(3개 시트) | `app.py: bids_tab`, `api.py: search_bids` |
| 납품요구 검색 | 납품요구접수 기간(+수요기관)으로 받아 **납품요구건명을 앱에서 필터**(모든 단어 포함, 띄어쓰기·대소문자 무시) → 표·엑셀 | `app.py: delivery_tab`, `api.py: search_delivery_requests, filter_by_name` |
| 공유 | Streamlit Cloud 배포, secrets로 인증키 주입, 선택적 접속 비밀번호 | `app.py: setting, check_password` |

커밋: `b0d38b9`(앱), `fcc0ee4`(외부 스킬 추가 — 리뷰 제외), `a40a950`(이 문서, 비밀번호 비교 수정), 이후 커밋(납품요구 검색, 결과 잘림 경고).

## 2. 검증한 것 / 못 한 것

| 항목 | 상태 |
|---|---|
| 단위 테스트 (`pytest -q`) | ✅ 통과. 응답 파싱, 게이트웨이 오류(JSON·XML), 페이지 넘김, 7일 분할, 중복 제거, 엑셀 서식 |
| 브라우저 동작 (가짜 API 데이터) | ✅ 기관 검색 → 행 선택 → 발주 탭 자동 채움 → 조회 → 엑셀 다운로드(시트 3개) 확인 |
| 잘못된 키로 실제 API 호출 | ✅ HTTP 403 + `OpenAPI_ServiceResponse` JSON 형태 확인 → `_parse`가 처리. 납품요구 엔드포인트도 존재 확인(없는 주소는 `NO_OPENAPI_SERVICE_ERROR`) |
| 유효한 키로 실제 API 호출 (2026-12-08) | ✅ 수요기관(부산광역시 → 2,024개, 본청 051-888-2231 확인), ✅ 납품요구("책상"+부산광역시 → 16건). ❌ 입찰공고는 해당 키 미신청으로 미검증 |

## 3. API 근거 (공공데이터포털 명세·참고문서에서 직접 확인, 2026-12-08)

**조달청_나라장터 사용자정보 서비스** — `https://apis.data.go.kr/1230000/ao/UsrInfoService02`
- `getDminsttInfo02` 수요기관정보조회 (개발계정 일 10,000회)
- `inqryDiv`: 1=등록일 기준, 2=변경일 기준, 3=사업자등록번호 기준
- `inqryBgnDt`/`inqryEndDt`: `YYYYMMDDHHMM`, 조회구분 1·2에서 필수. 문서엔 없지만 **실측 최대 1년**(13개월 이상 → 결과코드 07)
- 등록일이 있는 가장 이른 해는 **1980년**(실측). 앱은 1980~올해를 1년씩 나눠 조회(첫 해 1회 확인 후 6개 동시)
- 오류 응답은 `{"nkoneps.com.response.ResponseError": {"header": {...}}}` 형태(실측) → `_parse`가 감싼 이름과 무관하게 header를 찾음
- `dminsttNm`은 부분 일치 검색(실측: "부산광역시" → "부산광역시교육청 …" 등 포함)
- `dminsttNm`, `dminsttCd`: 조회구분 1·2에서 선택

**조달청_나라장터 입찰공고정보서비스** — `https://apis.data.go.kr/1230000/ad/BidPublicInfoService02`
- `getBidPblancListInfo{Thng,Cnstwk,Servc,Frgcpt}PPSSrch02` 나라장터검색조건에 의한 입찰공고 물품/공사/용역/외자 조회 (개발계정 일 1,000회)
- `inqryDiv`: 1=공고게시일시, 2=개찰일시
- **조회기간 최대 7일** (2026-11-10 변경, 기존 1개월)
- `dminsttNm`, `ntceInsttNm`, `bidNtceNm`: 일부 입력 검색 가능

**조달청_나라장터쇼핑몰 품목정보 서비스** — `https://apis.data.go.kr/1230000/at/ShoppingMallPrdctInfoService` (개발계정 일 1,000회)
- `getDlvrReqInfoList` 나라장터쇼핑몰 납품요구정보 현황 목록조회 (`02` 접미사 없음)
- `inqryDiv`: 1=납품요구접수일자, 2=납품요구번호, 3=계약번호
- `inqryBgnDate`/`inqryEndDate`: `YYYYMMDD`(8자리, 다른 API와 다름), 조회구분 1에서 필수, **최대 1개월** → 앱은 28일 단위로 분할
- 검색 파라미터는 `dlvrReqNo`, `cntrctNo`, `dminsttCd`, `dminsttNm`뿐. **납품요구건명 검색 파라미터 없음** → 앱에서 `dlvrReqNm` 필터
- 현재일 기준 접수일 하루 전 데이터까지 제공

## 4. 특히 봐 주었으면 하는 곳

1. **`api.py: search_institutions`의 기간 처리** — 1980~올해를 1년씩(약 47회) 조회. 검색 1회에 47회 이상 호출되므로
   (사용자정보 API 일 10,000회 한도) 캐시 1시간으로 보완. 동시 요청 6개가 적절한지.
   ※ 이전 버전은 넓은 기간 오류(07)를 "0건"으로 오인해 **항상 0건**이 나오던 버그가 있었음(수정됨, 회귀 테스트 추가).
2. **`api.py: _get_all` 종료 조건** — `len(rows) >= totalCount` 또는 빈 페이지에서 멈춤, 기간 1개당 최대 50페이지(5,000건).
   상한에 걸리면 `client.truncated=True` → 화면에 경고. 상한값이 적절한지.
9. **납품요구 검색 비용** — 건명 필터가 클라이언트 측이라, 수요기관 없이 전국 조회 시 28일당 수천~수만 건을 받는다.
   (5,000건 상한 → 경고). `numOfRows`를 키워도 되는지(문서에 최댓값 없음), 수요기관을 필수로 할지.
10. **변경차수 처리** — 같은 납품요구번호의 여러 변경차수는 모두 보관, 건수·금액 합계는 최신 차수(`latest_change_only`)만 사용.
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
