# 검수 요청서 (Codex 리뷰용)

- 브랜치: `claude/peaceful-dirac-b4kj8i`
- 리뷰 범위: `b0d38b9..HEAD` 중 `app.py`, `narajangter/`, `tests/`, `README.md`, `docs/`
- **제외**: `.claude/skills/ui-ux-pro-max/` (외부 MIT 스킬을 복사한 것, 앱과 무관)
- 실행: `pip install -r requirements-dev.txt && pytest -q` → 현재 **72 passed**
- **업체·품목 조달실적 탭**: 설계·실측·1차 검수 반영은 `docs/PROPOSAL-corp-product-search.md` 0절
- **업체·품목 건별 요약·수요기관정보·요청물품목록**: `docs/REVIEW-procurement-summary.md`
- **업체·품목 대표 전화·팩스·총 수량**: `docs/REVIEW-procurement-contacts.md`
- **업체 기준 3년 조회**: `docs/PROPOSAL-3year-company-search.md` (0절이 최종 결정)

## 1. 기능 요약

나라장터 OpenAPI를 쓰는 Streamlit 웹앱. 사용자는 초보자이고, Streamlit Community Cloud에 배포해 링크로 공유한다.

| 탭 | 하는 일 | 주요 코드 |
|---|---|---|
| 🏢 수요기관 찾기 | 기관명 일부/코드로 검색 → 주소·전화·팩스·홈페이지·기관유형 → 엑셀. 이름이 정확히 같은 기관이 맨 위. 행 선택 후 버튼 → 최근 8주 자체계약의 담당부서·담당자 표 | `app.py: institution_tab, institution_staff_section, fetch_staff`, `api.py: search_institutions, institution_staff, staff_summary`, `tables.py: institutions_table, staff_table` |
| 📋 발주 조회 | 수요기관 + 기간 + 업무구분(물품/공사/용역/외자) → 입찰공고 목록, 담당자 연락처 요약 → 엑셀(3개 시트) | `app.py: bids_tab, contacts_table`, `api.py: search_bids` |
| 📦 납품요구 검색 | 납품요구접수 기간(+수요기관)으로 받아 **납품요구건명을 앱에서 필터** → 수요기관 전화·팩스·주소 + 최근 계약 담당부서·담당자를 붙여 표·엑셀 | `app.py: delivery_tab, fetch_delivery_rows, lookup_contacts, lookup_staff`, `api.py: latest_staff, add_staff`, `api.py: fetch_delivery_requests, select_by_name, institution_contacts, add_contacts` |
| 🔎 업체·품목 조달실적 | 업체사업자번호 또는 세부품명번호(8자리 품명번호도)로 특정품목조달내역 조회. 둘 다면 AND 기본/OR 옵션, 조회 기간 안 최신 차수 집계, 실제 호출 150회 상한(조회·이어 받기 1번마다, 대표번호용 조회 포함), **업체 기준은 3년**(규모 확인 → 이어 받기, 구간 저장, 인증키별 하루 950회 추정 카운터). 결과는 번호·차수당 1행 요약(+최근 계약 담당자, 계약정보 API·최대 30곳), 행 클릭 시 요청물품목록 | `app.py: procurement_tab, run_procurement, attach_stored, procurement_detail, lookup_staff`, `api.py: procurement_windows, run_windows, Window, CallBudget, DailyCounter, latest_order_rows`, `tables.py: procurement_table, procurement_summary, procurement_items` |
| 공통 | secrets/환경변수로 인증키 주입(없으면 사이드바 입력), 선택적 접속 비밀번호, 결과 1시간 캐시, 결과 잘림 경고 | `app.py: setting, check_password, get_service_key, fetch_*` |

커밋 흐름: `b0d38b9` 앱 → `fcc0ee4` 외부 스킬(제외) → `a40a950` 검수 문서·한글 비밀번호 수정 → `d02d13e` 납품요구 탭·잘림 경고
→ `a813e84` 수요기관 0건 버그 수정 → `896e1c1` 납품요구 수요기관 연락처 → `c914f3a` 오류 메시지 인증키 가림·문서 정리
→ 이후 **1차 Codex 리뷰 반영**(아래 0절).

## 0. 1차 Codex 리뷰 반영 (리뷰 시점 `d02d13e`, 테스트 23개 기준)

| 지적 | 조치 |
|---|---|
| 인증키 노출 가능성 | `c914f3a`에서 수정: 연결 오류 문자열(URL에 `serviceKey`)을 화면에 그대로 쓰지 않음, `redact()` |
| 최신 차수 집계 오류 | 원인 2가지 수정. (1) 변경차수마다 접수일이 달라(실측) 기간 뒤 변경이 빠짐 → 기간 안 최신 차수가 `fnlDlvrReqYn=N`이면 `inqryDiv=2`(번호)로 전체 이력 재조회(`fetch_delivery_requests`, 최대 200건, 초과분은 화면 경고). 실측: 부산 11/1~10 기준 1,156건 중 33건 → 0건. (2) 건명 필터를 차수 단위로 하던 것을 번호 단위로(`select_by_name`) |
| 검색어 변경 시 불필요한 재수집 | 원자료 캐시(`fetch_delivery_rows`: 기간·수요기관 키)와 건명 필터 분리, 연락처는 기관코드별 저장(`contact_store`). 실측: 첫 조회 62초 → 검색어 변경 16초(새 기관 연락처만) → 같은 검색어 1.6초 |

## 2. 검증 현황

| 항목 | 결과 |
|---|---|
| 단위 테스트 | ✅ 72개(업체·품목 조회: 건별 요약·물품목록, 입력 검사, AND/OR, 와일드카드 실패, 차수 집계, 호출 상한 포함). 응답 파싱(정상/게이트웨이 JSON·XML/`nkoneps` 래퍼), 페이지 넘김·잘림 플래그, 기간 분할(7일·28일·1년), 중복 제거, 건명 필터, 연락처 연결(정확한 코드만, 코드 재검색 폴백), 오류 메시지 인증키 가림, 엑셀 서식 |
| 실제 API (유효 키, 2026-12-08) | ✅ 수요기관: "부산광역시" → 2,024곳, 본청(6260000, 051-888-2231) 1순위 |
| | ✅ 납품요구: "책상" + 부산광역시, 7일 → 19행 / 30일 → 55건, 수요기관 13곳 중 13곳 전화 연결 |
| | ✅ 계약정보(담당자): 부산광역시 서구 보건소 → 보건행정과 김선미 051-240-4855 / 납품요구 "책상"+부산 30일 → 40곳 중 30곳 조회, 15곳 담당자 연결 |
| | ❌ 입찰공고: 테스트 키가 해당 API 미신청이라 **실데이터 미검증** (명세 + 가짜 데이터로만 확인) |
| 브라우저 | ✅ 실제 키로 앱 실행 → 납품요구 탭 조회·표·연락처 열 확인, 예외 0건. 발주 탭은 가짜 데이터로 확인 |

## 3. API 근거 (공공데이터포털 명세·참고문서 + 실측, 2026-12-08)

"실측" 표시는 문서에 없고 실제 호출로 확인한 것.

**사용자정보 서비스** `https://apis.data.go.kr/1230000/ao/UsrInfoService02/getDminsttInfo02` (일 10,000회)
- `inqryDiv`: 1=등록일, 2=변경일, 3=사업자등록번호(`bizno`, 기간 불필요)
- `inqryBgnDt`/`inqryEndDt` `YYYYMMDDHHMM`, 1·2에서 필수. **최대 1년**(실측: 13개월 → 결과코드 07)
- 가장 이른 등록연도 **1980**(실측). `dminsttNm`은 부분 일치(실측)
- 오류 응답 래퍼가 `response`가 아니라 `nkoneps.com.response.ResponseError`(실측)

**입찰공고정보서비스** `https://apis.data.go.kr/1230000/ad/BidPublicInfoService02` (일 1,000회)
- `getBidPblancListInfo{Thng,Cnstwk,Servc,Frgcpt}PPSSrch02`, `inqryDiv=1`(공고게시일시)
- 조회기간 **최대 7일**(2026-11-10 공지), `dminsttNm`·`bidNtceNm` 부분 검색

**나라장터쇼핑몰 품목정보 서비스** `https://apis.data.go.kr/1230000/at/ShoppingMallPrdctInfoService/getDlvrReqInfoList` (일 1,000회)
- `inqryDiv=1`(납품요구접수일자), `inqryBgnDate`/`inqryEndDate` **`YYYYMMDD`**, **최대 1개월** → 앱은 28일 분할
- 검색 파라미터에 **건명 없음** → 클라이언트 필터. 접수일 하루 뒤부터 제공
- 응답에 명세에 없는 `dminsttBizno` 있음(실측). **전화번호·담당자 항목 없음**(실측, 전체 키 확인)
- 전국 1주일 ≈ 37,000건(실측) → 수요기관 미지정 시 페이지 상한(5,000건/기간)에 걸림

**계약정보서비스** `https://apis.data.go.kr/1230000/ao/CntrctInfoService` (담당부서·담당자용)
- `getCntrctInfoList{Thng,Cnstwk,Servc}PPSSrch`, `inqryDiv=1`(계약체결일자) `inqryBgnDate`/`inqryEndDate` `YYYYMMDD`, **최대 7일**(실측: 8일 → 07)
- `insttDivCd=1`(계약기관) + `insttCd=수요기관코드` → 그 기관이 직접 맺은 계약. 응답 `cntrctInsttChrgDeptNm/OfclNm/OfclTelNo`
- 수요기관목록 `dminsttList`(`순번^코드^기관명^소관^담당부서^담당자^전화`)의 담당 칸은 **실제로 비어 있음**(실측 100건 중 0건) → 사용 안 함
- 중앙조달은 계약기관이 조달청이라 수요기관 담당자를 알 수 없음. 납품요구번호는 계약정보 `reqNo`와 연결 안 됨(실측)
- 전화번호가 `***`로 가려진 건이 있음(실측) → 빈칸 처리(`_phone`), 공사는 계약명이 `cnstwkNm`(실측)
- 수요기관 정보 API(`getDminsttInfo02`)에는 담당부서·담당자 항목이 없음(명세: 담당자팩스번호만)
- 실측(2026-12, 광도유치원 9071083 / 납품요구 R26TB02474460): 사이트 납품요구 화면 '수요기관정보'의 담당부서·담당자(납품요구를 넣은 사람)는 납품요구 목록(`getDlvrReqInfoList`), 납품요구 상세(`ShoppingMallPrdctInfoService/getDlvrReqDtlInfoList`, `inqryDiv=2`+`dlvrReqNo`), 사용자정보(`getDminsttInfo02`) 어디에도 없음. 계약정보도 계약기관(26주)·수요기관(`insttDivCd=2`) 모두 0건 → 쇼핑몰로만 사는 기관은 담당자를 가져올 수 없음. 화면 안내 문구로 사이트 확인을 안내(`procurement_detail`). 기관담당자명이 있는 자료는 파일데이터(15131015, 대금종결집계, 1회성)뿐이라 사용 안 함

**연락처 연결** (`institution_contacts`)
- `bizno=dminsttBizno`로 1곳 1회 → `dminsttCd`가 정확히 같은 것만 사용(추측 연결 금지)
- 업체·품목 탭: 특정품목조달내역에는 `dminsttBizno`가 없음 → 같은 기관·같은 날짜의 납품요구(`getDlvrReqInfoList`, `dminsttCd`+1일, 1곳 1회)에서 `dminsttBizno`를 얻어 위와 같이 1회 더 조회(`institution_biznos`, 코드 재검색 폴백 없음). 최대 30곳. 납품요구 API는 조달실적과 **같은 150회 예산**을 쓰고, 호출 실패는 '없음'으로 저장하지 않음
- 실측(2026-12): 계약정보의 계약기관 담당자 전화·팩스가 **빈 값**인 기관이 있음(서울특별시립 아동푸른센터: 담당자명만 있음). 나라장터 화면 '수요기관정보'의 전화·팩스는 사용자정보 API의 `telNo`/`faxNo`(기관 대표번호)와 같음 → 담당자 번호가 없으면 대표번호를 "(기관 대표번호)"로 표시
- 상위 기관 번호를 쓰는 기관(실측: 부산진경찰서 1811862 → 경찰청 번호)은 `search_institutions(code=…)`로 재검색, 최대 5곳(1곳당 약 47회)

## 4. 중점 검토 요청 (우선순위 순)

**보안**
1. `app.py: check_password` — `hmac.compare_digest`(bytes) 비교, `st.session_state["authed"]`로 통과 유지. 우회 가능성.
2. 인증키 노출 — 키는 `params`로만 전달. **이 정리 중 발견·수정**: `requests` 연결 오류 문자열에 요청 URL(`?serviceKey=…`)이
   들어 있어 `_get`이 그대로 화면에 보여주던 문제 → 예외 종류만 표시, `_parse`의 원문 일부 표시는 `redact()`로 가림
   (테스트: `test_network_error_message_does_not_leak_service_key`). 다른 경로로 새는 곳이 없는지.
3. `st.cache_data` 인자로 키가 들어감 — 다중 사용자 간 결과 공유·노출 문제 없는지.

**API 명세·데이터 누락**
4. `api.py: _parse` — 래퍼 이름 무관하게 `header` 탐색, header 없으면 오류. 정상 응답을 오류로 오판할 여지.
5. `api.py: _get_all` — `len(rows) >= totalCount` 또는 빈 페이지에서 종료, 50페이지 상한 시 `truncated`. 기간 분할 경계(`split_periods`) 누락·중복.
6. `search_institutions` — 첫 해 순차 호출 후 6개 병렬. `requests.Session`을 스레드 간 공유. `institution_contacts`의 폴백이 내부에서 또 풀을 만듦(중첩 스레드풀).
7. 납품요구 중복 제거 키 `(dlvrReqNo, dlvrReqChgOrd)`, 합계는 최신 차수만(`tables.py: latest_change_only`, 변경차수 문자열 정렬 "00"~"99" 가정, 실측 값은 문자열).
   금액(`dlvrReqAmt`)은 변경 후 총액(실측: 71,135,000 → 01차 32,480,000, 증감 -38,655,000). 기간 밖 접수일의 최신 차수 행도 결과에 포함됨.
   `contact_store`(`st.cache_resource`)는 사용자 간 공유되는 dict — 공개 정보만 담지만 동시성 문제 없는지.

**호출 한도**
8. 담당자: 수요기관 탭 1곳 24호출(8주×3업무, 버튼 눌렀을 때만), 납품요구 탭 1곳 최대 12호출(4주, 찾으면 중단), 최대 30곳(`MAX_STAFF_LOOKUPS`, 납품요구 많은 기관 우선), `staff_store`로 1시간 재사용.
   수요기관 검색 1회 ≈ 47호출, 연락처 폴백 1곳 ≈ 47호출(최대 5곳), 연락처 300곳 상한(`MAX_CONTACT_LOOKUPS`). 캐시 1시간. 더 아낄 방법.
9. 납품요구를 수요기관 없이 조회하는 것을 허용 중(안내문만 표시). 필수로 막아야 할지, `numOfRows`를 키워도 되는지(문서에 최댓값 없음).

**기타**
10. `_get` 재시도 — 네트워크 예외만 3회, HTTP 5xx·결과코드 22/23(호출 초과)은 재시도 안 함.
11. `tables.py: to_excel` — 숫자 변환, 하이퍼링크, 열 너비. 엑셀에서 코드·번호 열(예: "00", 사업자번호)이 문자열로 유지되는지.
12. README — 초보자가 따라 할 수 있는지, 활용신청 3개 안내 정확성.

## 5. 알려진 한계 (의도된 것)

- 담당자 이름: 수요기관 API에는 없음 → 계약정보의 "기관 자체계약 담당자"로 대신함(최근 계약 기준, 계약마다 다를 수 있음). 발주 탭의 담당자는 입찰공고의 "공고기관 담당자".
- 발주 조회 최대 180일, 납품요구 최대 365일.
- 수요기관 검색은 10~20초 소요(1년 단위 47회). 같은 검색은 1시간 캐시.

## 6. 회신 형식 (제안)

지적마다: `파일:줄` · 심각도(치명/중요/사소) · 문제 · 재현 조건 · 수정 제안.
