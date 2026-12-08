"""나라장터(조달청) 공공데이터 OpenAPI 호출 모듈.

사용하는 API (공공데이터포털에서 각각 '활용신청' 필요)
- 조달청_나라장터 사용자정보서비스 : 수요기관 정보(주소, 전화번호 등)
- 조달청_나라장터 입찰공고정보서비스 : 입찰공고(발주) 목록
"""

from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from urllib.parse import unquote

import requests

USER_INFO_URL = "https://apis.data.go.kr/1230000/ao/UsrInfoService02/getDminsttInfo02"
BID_BASE_URL = "https://apis.data.go.kr/1230000/ad/BidPublicInfoService02"
# 나라장터쇼핑몰 품목정보 서비스 > 납품요구정보 현황 목록조회
DELIVERY_URL = "https://apis.data.go.kr/1230000/at/ShoppingMallPrdctInfoService/getDlvrReqInfoList"

# 업무구분 → '나라장터검색조건에 의한 입찰공고 조회' 오퍼레이션
BID_OPERATIONS = {
    "물품": "getBidPblancListInfoThngPPSSrch02",
    "공사": "getBidPblancListInfoCnstwkPPSSrch02",
    "용역": "getBidPblancListInfoServcPPSSrch02",
    "외자": "getBidPblancListInfoFrgcptPPSSrch02",
}

MAX_BID_DAYS = 7  # 입찰공고 API는 한 번에 최대 7일까지만 조회 가능 (2026.11.10 변경)
MAX_DELIVERY_DAYS = 28  # 납품요구 API는 '최대 1개월' → 2월도 안전하도록 28일 단위
PAGE_SIZE = 100
MAX_PAGES = 50  # 한 번 요청에서 가져올 최대 페이지 (트래픽 보호용)

GATEWAY_ERRORS = {
    "SERVICE_KEY_IS_NOT_REGISTERED_ERROR": "등록되지 않은 인증키입니다. 키를 정확히 넣었는지, "
    "해당 API 활용신청이 승인됐는지 확인하세요. (승인 직후에는 1~2시간 걸릴 수 있어요)",
    "LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR": "오늘 호출 가능한 횟수를 모두 썼습니다. 내일 다시 시도하세요.",
    "LIMITED_NUMBER_OF_SERVICE_REQUESTS_PER_SECOND_EXCEEDS_ERROR": "짧은 시간에 요청이 너무 많았습니다. 잠시 후 다시 시도하세요.",
    "DEADLINE_HAS_EXPIRED_ERROR": "인증키 사용 기한이 만료되었습니다. 공공데이터포털에서 연장하세요.",
    "SERVICE_ACCESS_DENIED_ERROR": "이 API에 대한 접근 권한이 없습니다. 활용신청을 확인하세요.",
    "NO_OPENAPI_SERVICE_ERROR": "요청한 API가 없거나 폐기되었습니다. 조달청이 API 주소를 바꿨을 수 있습니다.",
}


# 결과코드별 초보자용 설명 (공공데이터포털 명세의 오류코드)
RESULT_CODE_HINTS = {
    "03": "조회 결과가 없습니다.",
    "06": "날짜 형식이 잘못되었습니다.",
    "07": "조회 기간이 너무 깁니다.",
    "08": "필수 입력값이 빠졌습니다.",
}

FIRST_REGISTRATION_YEAR = 1980  # 수요기관 등록일이 있는 가장 이른 해 (실제 API로 확인)
PARALLEL_REQUESTS = 6  # 동시에 보낼 요청 수 (API 허용 30tps 이내)
MAX_COMPLETE_LOOKUPS = 200  # 기간 밖 변경차수 확인용 번호 조회 최대 횟수 (쇼핑몰 API 일 1,000회)


class ApiError(Exception):
    """API가 오류를 돌려줬을 때 (사용자에게 그대로 보여줄 메시지)."""


@dataclass
class Page:
    items: list[dict]
    total_count: int


def normalize_key(key: str) -> str:
    """인증키 정리. 'Encoding' 키(%2B 등 포함)를 넣어도 동작하도록 디코딩한다."""
    key = (key or "").strip()
    if "%" in key:
        key = unquote(key)
    return key


def redact(text: str) -> str:
    """화면에 보여줄 문자열에서 인증키(serviceKey=...)를 가린다."""
    return re.sub(r"(?i)(servicekey=)[^&\s\"'<]*", r"\1***", str(text))


def _parse(payload: dict | str) -> Page:
    """API 응답(JSON)을 Page로 변환. 오류면 ApiError."""
    if isinstance(payload, str):
        # 게이트웨이 오류는 type=json을 줘도 XML로 올 때가 있음
        m = re.search(r"<(?:errMsg|returnAuthMsg)>([^<]+)<", payload)
        code = re.search(r"<returnAuthMsg>([^<]+)<", payload)
        key = code.group(1) if code else (m.group(1) if m else "")
        raise ApiError(GATEWAY_ERRORS.get(key, f"API 오류: {key or redact(payload[:200])}"))

    if "OpenAPI_ServiceResponse" in payload:
        h = payload["OpenAPI_ServiceResponse"].get("cmmMsgHeader", {})
        err = h.get("errMsg", "")
        auth = h.get("returnAuthMsg", "")
        msg = GATEWAY_ERRORS.get(err) or GATEWAY_ERRORS.get(auth) or f"API 오류: {auth or err}"
        raise ApiError(msg)

    # 정상 응답은 {"response": {...}}, 오류는 {"nkoneps.com.response.ResponseError": {...}} 처럼
    # 감싸는 이름이 달라질 수 있으므로 header를 가진 첫 객체를 찾는다.
    resp = payload.get("response")
    if not isinstance(resp, dict):
        resp = next((v for v in payload.values() if isinstance(v, dict) and "header" in v), payload)
    header = resp.get("header")
    if not isinstance(header, dict):
        raise ApiError(f"API 응답 형식을 알 수 없습니다: {redact(str(payload)[:200])}")
    code = str(header.get("resultCode", ""))
    if code not in ("00", "0"):
        msg = header.get("resultMsg", "")
        hint = RESULT_CODE_HINTS.get(code, "")
        raise ApiError(f"API 오류({code}): {msg}{' — ' + hint if hint else ''}")

    body = resp.get("body", {}) or {}
    items = body.get("items") or []
    if isinstance(items, dict):
        items = items.get("item") or []
    if isinstance(items, dict):  # 결과가 1건이면 리스트가 아닌 객체로 올 수 있음
        items = [items]
    try:
        total = int(body.get("totalCount") or 0)
    except (TypeError, ValueError):
        total = len(items)
    return Page(items=list(items), total_count=total)


class NaraClient:
    def __init__(self, service_key: str, session: requests.Session | None = None, timeout: int = 30):
        self.key = normalize_key(service_key)
        if not self.key:
            raise ApiError("인증키가 없습니다. 공공데이터포털에서 받은 인증키를 설정하세요.")
        self.session = session or requests.Session()
        self.timeout = timeout
        self.truncated = False  # 페이지 상한(MAX_PAGES)에 걸려 일부만 가져왔으면 True
        self.unverified_changes = 0  # 기간 밖 변경차수를 확인하지 못한 납품요구 수

    # ---- 저수준 호출 -------------------------------------------------
    def _get(self, url: str, params: dict) -> Page:
        query = {"serviceKey": self.key, "type": "json", **{k: v for k, v in params.items() if v not in (None, "")}}
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                r = self.session.get(url, params=query, timeout=self.timeout)
            except requests.RequestException as e:  # 네트워크 일시 오류 → 재시도
                last_exc = e
                time.sleep(1 + attempt)
                continue
            text = r.text
            try:
                payload = r.json()
            except ValueError:
                payload = text
            return _parse(payload)
        # 예외 문자열에는 요청 URL(=인증키)이 들어 있으므로 종류만 보여준다
        raise ApiError(f"나라장터 서버에 연결하지 못했습니다 ({type(last_exc).__name__}). 잠시 후 다시 시도하세요.")

    def _get_all(self, url: str, params: dict, max_pages: int = MAX_PAGES) -> list[dict]:
        rows: list[dict] = []
        for page_no in range(1, max_pages + 1):
            page = self._get(url, {**params, "pageNo": page_no, "numOfRows": PAGE_SIZE})
            rows.extend(page.items)
            if not page.items or len(rows) >= page.total_count:
                break
        else:
            self.truncated = True
        return rows

    # ---- 수요기관 정보 -------------------------------------------------
    def search_institutions(self, name: str = "", code: str = "") -> list[dict]:
        """수요기관명(일부) 또는 수요기관코드로 수요기관 정보를 찾는다.

        이 API는 조회구분(inqryDiv)=1(등록일 기준)일 때 등록기간이 필수이고, 기간은 최대 1년이다
        (13개월 이상이면 결과코드 07). 그래서 1980년~올해를 1년씩 나눠 동시에 조회한다.
        """
        if not name and not code:
            raise ApiError("수요기관명 또는 수요기관코드를 입력하세요.")
        base = {"inqryDiv": "1", "dminsttNm": name, "dminsttCd": code}
        years = range(datetime.now().year, FIRST_REGISTRATION_YEAR - 1, -1)

        def one_year(year: int) -> list[dict]:
            return self._get_all(USER_INFO_URL, {**base, "inqryBgnDt": f"{year}01010000",
                                                 "inqryEndDt": f"{year}12312359"})

        first = one_year(years[0])  # 먼저 1번: 인증키 오류 등이면 여기서 멈춰 호출을 아낀다
        with ThreadPoolExecutor(max_workers=PARALLEL_REQUESTS) as pool:
            rest = list(pool.map(one_year, years[1:]))  # 하나라도 오류면 여기서 ApiError
        return first + [row for rows in rest for row in rows]

    # ---- 입찰공고(발주) -------------------------------------------------
    def search_bids(self, start: date, end: date, kinds: list[str], dminstt_name: str = "",
                    dminstt_code: str = "", keyword: str = "", progress=None) -> list[dict]:
        """기간 동안 수요기관의 입찰공고를 업무구분별로 모두 가져온다."""
        if start > end:
            raise ApiError("시작일이 종료일보다 늦습니다.")
        windows = split_periods(start, end, MAX_BID_DAYS)
        total_steps = len(windows) * len(kinds)
        step = 0
        rows: list[dict] = []
        for kind in kinds:
            url = f"{BID_BASE_URL}/{BID_OPERATIONS[kind]}"
            for w_start, w_end in windows:
                params = {
                    "inqryDiv": "1",  # 1: 공고게시일시 기준
                    "inqryBgnDt": w_start.strftime("%Y%m%d0000"),
                    "inqryEndDt": w_end.strftime("%Y%m%d2359"),
                    "dminsttNm": dminstt_name,
                    "dminsttCd": dminstt_code,
                    "bidNtceNm": keyword,
                }
                for item in self._get_all(url, params):
                    item["_업무구분"] = kind
                    rows.append(item)
                step += 1
                if progress:
                    progress(step / total_steps, f"{kind} {w_start:%m/%d}~{w_end:%m/%d} 조회 중…")
        return dedupe_bids(rows)


    # ---- 수요기관 연락처 (사업자등록번호로 1곳당 1번 조회) -------------------------------
    def institution_contacts(self, rows: list[dict], fallback_limit: int = 5) -> dict[str, dict]:
        """행들의 수요기관(dminsttCd + dminsttBizno)에 대한 수요기관 정보를 {수요기관코드: 정보}로 돌려준다.

        수요기관 API의 조회구분 3(사업자등록번호)은 기간 없이 조회된다.
        같은 사업자번호를 여러 기관이 쓸 수 있으므로, 수요기관코드가 정확히 같은 것만 연결한다.
        사업자번호로 못 찾은 기관은 최대 fallback_limit곳까지 수요기관코드로 다시 찾는다.
        """
        pairs: dict[str, str] = {}
        for r in rows:
            code, bizno = r.get("dminsttCd"), r.get("dminsttBizno")
            if code and bizno:
                pairs.setdefault(code, bizno)

        def one(item: tuple[str, str]) -> tuple[str, dict | None]:
            code, bizno = item
            page = self._get(USER_INFO_URL, {"inqryDiv": "3", "bizno": bizno, "pageNo": 1, "numOfRows": PAGE_SIZE})
            return code, next((i for i in page.items if i.get("dminsttCd") == code), None)

        with ThreadPoolExecutor(max_workers=PARALLEL_REQUESTS) as pool:
            found = {code: info for code, info in pool.map(one, pairs.items()) if info}

        # 상위 기관의 사업자번호를 쓰는 기관(예: 경찰서 → 경찰청 번호)은 코드로 다시 찾는다.
        # 코드 검색은 1곳당 약 47회 호출이라 몇 곳만 한다.
        missing = [code for code in pairs if code not in found][:fallback_limit]
        for code in missing:
            info = next((i for i in self.search_institutions(code=code) if i.get("dminsttCd") == code), None)
            if info:
                found[code] = info
        return found

    # ---- 납품요구(나라장터쇼핑몰) -------------------------------------------------
    def fetch_delivery_requests(self, start: date, end: date, dminstt_name: str = "", dminstt_code: str = "",
                                complete_limit: int = MAX_COMPLETE_LOOKUPS) -> list[dict]:
        """납품요구접수일자 기간(+수요기관)의 납품요구를 모든 변경차수와 함께 가져온다 (건명 필터 전).

        - 기간은 한 번에 최대 1개월이라 28일씩 나눠 요청한다.
        - 변경차수마다 접수일이 다를 수 있어서(실측), 기간 안에서 본 마지막 차수가 최종(fnlDlvrReqYn=Y)이
          아니면 기간 뒤에 변경이 있다는 뜻이다. 그런 번호는 납품요구번호로 전체 이력을 다시 조회한다.
        """
        if start > end:
            raise ApiError("시작일이 종료일보다 늦습니다.")
        rows: list[dict] = []
        for w_start, w_end in split_periods(start, end, MAX_DELIVERY_DAYS):
            rows.extend(self._get_all(DELIVERY_URL, {
                "inqryDiv": "1",  # 1: 납품요구접수일자 기준
                "inqryBgnDate": w_start.strftime("%Y%m%d"),
                "inqryEndDate": w_end.strftime("%Y%m%d"),
                "dminsttNm": dminstt_name,
                "dminsttCd": dminstt_code,
            }))
        rows = dedupe(rows, DELIVERY_KEYS)

        stale = [no for no, r in latest_by_number(rows).items() if r.get("fnlDlvrReqYn") == "N"]
        self.unverified_changes = max(0, len(stale) - complete_limit)

        def history(no: str) -> list[dict]:
            return self._get_all(DELIVERY_URL, {"inqryDiv": "2", "dlvrReqNo": no})  # 2: 납품요구번호 (기간 불필요)

        with ThreadPoolExecutor(max_workers=PARALLEL_REQUESTS) as pool:
            for more in pool.map(history, stale[:complete_limit]):
                rows.extend(more)
        return dedupe(rows, DELIVERY_KEYS)

    def search_delivery_requests(self, start: date, end: date, name_keyword: str = "",
                                 dminstt_name: str = "", dminstt_code: str = "") -> list[dict]:
        """fetch_delivery_requests + 납품요구건명 필터 (API에 건명 검색 조건이 없어 앱에서 거른다)."""
        rows = self.fetch_delivery_requests(start, end, dminstt_name=dminstt_name, dminstt_code=dminstt_code)
        return select_by_name(rows, name_keyword)


DELIVERY_KEYS = ("dlvrReqNo", "dlvrReqChgOrd")


def latest_by_number(rows: list[dict]) -> dict[str, dict]:
    """납품요구번호마다 변경차수가 가장 큰 행."""
    latest: dict[str, dict] = {}
    for r in rows:
        no = r.get("dlvrReqNo")
        if no not in latest or str(r.get("dlvrReqChgOrd", "")) > str(latest[no].get("dlvrReqChgOrd", "")):
            latest[no] = r
    return latest


def select_by_name(rows: list[dict], keyword: str) -> list[dict]:
    """건명이 keyword와 맞는 차수가 하나라도 있는 납품요구번호의 전체 변경 이력을 남긴다.

    건명으로 먼저 거르면 건명이 바뀐 차수가 빠져 '최신 차수'가 틀어지므로, 번호 단위로 고른다.
    """
    matched = {r.get("dlvrReqNo") for r in filter_by_name(rows, "dlvrReqNm", keyword)}
    return [r for r in rows if r.get("dlvrReqNo") in matched]


def add_contacts(rows: list[dict], contacts: dict[str, dict]) -> list[dict]:
    """각 행에 수요기관 전화·팩스·주소를 붙인다 (없으면 빈칸)."""
    out = []
    for r in rows:
        info = contacts.get(r.get("dminsttCd"), {})
        adrs = " ".join(x for x in (info.get("adrs"), info.get("dtlAdrs")) if x)
        out.append({**r, "_dminsttTelNo": info.get("telNo", ""), "_dminsttFaxNo": info.get("faxNo", ""),
                    "_dminsttAdrs": adrs})
    return out


def unique_institution_count(rows: list[dict]) -> int:
    return len({r.get("dminsttCd") for r in rows if r.get("dminsttCd") and r.get("dminsttBizno")})


def filter_by_name(rows: list[dict], field: str, keyword: str) -> list[dict]:
    """field 값에 keyword의 모든 단어가 들어 있는 행만 남긴다 (띄어쓰기·대소문자 무시).

    예) keyword "책상 의자" → 건명에 '책상'과 '의자'가 모두 있는 것.
    """
    words = [w.replace(" ", "").lower() for w in (keyword or "").split()]
    if not words:
        return rows
    out = []
    for r in rows:
        name = str(r.get(field) or "").replace(" ", "").lower()
        if all(w in name for w in words):
            out.append(r)
    return out


def dedupe(rows: list[dict], keys: tuple[str, ...]) -> list[dict]:
    """keys 값이 같은 행은 처음 것만 남긴다."""
    seen = set()
    out = []
    for r in rows:
        k = tuple(r.get(x) for x in keys)
        if k in seen:
            continue
        seen.add(k)
        out.append(r)
    return out


def split_periods(start: date, end: date, days: int) -> list[tuple[date, date]]:
    """[start, end] 기간을 최대 days일씩(양 끝 포함) 나눈다."""
    out = []
    cur = start
    while cur <= end:
        w_end = min(cur + timedelta(days=days - 1), end)
        out.append((cur, w_end))
        cur = w_end + timedelta(days=1)
    return out


def dedupe_bids(rows: list[dict]) -> list[dict]:
    """같은 공고번호·차수는 한 번만 남긴다 (기간 경계에서 중복될 수 있음)."""
    return dedupe(rows, ("bidNtceNo", "bidNtceOrd", "_업무구분"))
