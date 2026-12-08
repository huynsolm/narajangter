# 🏛️ 나라장터 수요기관 · 발주 조회

조달청 **나라장터 OpenAPI**로 수요기관의 **연락처**와 **발주(입찰공고)** 내역을 웹에서 검색하고,
결과를 **엑셀(.xlsx)** 로 내려받는 웹앱입니다. 링크를 공유하면 다른 사람도 브라우저로 쓸 수 있습니다.

| 화면 | 할 수 있는 일 |
|---|---|
| 🏢 수요기관 찾기 | 기관명 일부로 검색 → 주소, 전화, 팩스, 홈페이지, 기관유형 확인 → 엑셀 저장 |
| 📋 발주 조회 | 기관의 기간별 입찰공고(물품·공사·용역·외자) 목록, 추정가격, 담당자 전화·이메일 → 엑셀 저장 (발주목록 / 담당자연락처 / 수요기관정보 시트) |

---

## 1단계. API 인증키 받기 (10분, 코딩 없음)

1. [공공데이터포털](https://www.data.go.kr)에 회원가입·로그인합니다.
2. 아래 **두 개**를 각각 검색해서 **[활용신청]** 을 누릅니다. 용도는 자유롭게 적으면 되고, 자동 승인됩니다.
   - `조달청_나라장터 사용자정보 서비스` → 수요기관 연락처
   - `조달청_나라장터 입찰공고정보서비스` → 발주(입찰공고)
3. **마이페이지 → 데이터활용 → Open API → 개발계정** 에서 **일반 인증키(Decoding)** 를 복사합니다.
   - 두 API의 인증키는 같습니다(계정당 하나).
   - 승인 직후에는 키가 반영되기까지 **1~2시간** 걸릴 수 있습니다.

> 하루 호출 한도(개발계정): 입찰공고 1,000회, 사용자정보 10,000회.
> 입찰공고는 한 번에 **최대 7일**만 조회되므로, 앱이 기간을 7일씩 나눠 자동으로 여러 번 호출합니다.
> 예) 30일 × 3개 업무구분 ≈ 15회. 더 많이 쓰려면 포털에서 **운영계정**(활용사례 등록)을 신청하세요.

## 2단계. 내 컴퓨터에서 실행해 보기

1. [Python 3.11 이상](https://www.python.org/downloads/) 설치 (윈도우는 설치 첫 화면에서 **Add Python to PATH** 체크)
2. 이 저장소를 내려받습니다. (GitHub 페이지의 **Code → Download ZIP** 후 압축 해제도 OK)
3. 터미널(명령 프롬프트)을 열고 그 폴더로 이동해서 필요한 프로그램을 설치합니다.

```bash
pip install -r requirements.txt
```

4. 인증키 파일을 만듭니다: `.streamlit/secrets.toml.example` 을 복사해 **`.streamlit/secrets.toml`** 로 저장하고,
   `SERVICE_KEY = "..."` 에 1단계에서 복사한 키를 붙여넣습니다.
   (이 파일을 만들지 않으면 앱 왼쪽 사이드바에 키를 직접 입력해도 됩니다.)
5. 실행합니다. 브라우저가 자동으로 열립니다.

```bash
streamlit run app.py
```

## 3단계. 링크로 공유하기 (무료, Streamlit Community Cloud)

1. [share.streamlit.io](https://share.streamlit.io) 에 **GitHub 계정으로 로그인**합니다.
2. **Create app → Deploy a public app from GitHub** 를 누르고 입력합니다.
   - Repository: `huynsolm/narajangter`
   - Branch: 이 코드가 들어 있는 브랜치 (보통 `main`)
   - Main file path: `app.py`
3. **Advanced settings → Secrets** 칸에 아래처럼 붙여넣습니다. (인증키는 여기에만! GitHub에 올리지 마세요)

```toml
SERVICE_KEY = "여기에_인증키"
APP_PASSWORD = "공유할_비밀번호"
```

4. **Deploy** 를 누르면 1~2분 뒤 `https://○○○.streamlit.app` 주소가 생깁니다. 이 링크를 공유하세요.

> **APP_PASSWORD를 꼭 넣는 걸 권장합니다.** 링크를 아는 누구나 내 인증키의 하루 호출 한도를 쓸 수 있기 때문입니다.
> 비밀번호를 넣으면 접속할 때 비밀번호를 물어봅니다.
> 코드를 GitHub에 올리면(push) 배포된 앱도 자동으로 업데이트됩니다.

---

## 자주 겪는 문제

| 메시지 / 증상 | 해결 |
|---|---|
| 등록되지 않은 인증키입니다 | 승인 직후면 1~2시간 기다리세요. **Decoding** 키인지, 두 API 모두 활용신청했는지 확인하세요. |
| 오늘 호출 가능한 횟수를 모두 썼습니다 | 다음 날 다시 쓰거나, 조회 기간·업무구분을 줄이세요. 운영계정 신청 시 한도가 늘어납니다. |
| 발주 결과가 없음 | 기관명을 더 짧게(예: "문성고") 쓰거나, 수요기관코드를 비우거나, 기간을 늘려 보세요. 공고기관과 수요기관이 다른 공고도 있습니다. |
| 수요기관 검색이 느림 | 처음 검색은 서버 상황에 따라 오래 걸릴 수 있습니다. 같은 검색은 1시간 동안 저장돼 바로 나옵니다. |

## 폴더 구성

```
app.py                     웹 화면 (Streamlit)
narajangter/api.py         나라장터 API 호출 (7일 단위 분할, 페이지 넘김, 오류 메시지)
narajangter/tables.py      한글 열 이름 변환, 엑셀 서식(머리글, 금액 쉼표, 링크)
tests/                     자동 테스트 (pip install -r requirements-dev.txt 후 pytest)
.streamlit/secrets.toml.example   인증키 설정 예시
```

## 사용한 API

| API | 오퍼레이션 |
|---|---|
| 조달청_나라장터 사용자정보 서비스 (`/1230000/ao/UsrInfoService02`) | `getDminsttInfo02` 수요기관정보조회 |
| 조달청_나라장터 입찰공고정보서비스 (`/1230000/ad/BidPublicInfoService02`) | `getBidPblancListInfo{Thng,Cnstwk,Servc,Frgcpt}PPSSrch02` 나라장터검색조건에 의한 입찰공고 물품/공사/용역/외자 조회 |

열을 추가하고 싶으면 `narajangter/tables.py` 의 `INSTITUTION_COLUMNS`, `BID_COLUMNS` 에
`"영문필드명": "한글이름"` 을 한 줄 넣으면 됩니다. 필드 목록은 공공데이터포털 각 API 페이지의 참고문서(.docx)에 있습니다.
