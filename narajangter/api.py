"""나라장터(조달청) 공공데이터 OpenAPI 호출 모듈.

사용하는 API (공공데이터포털에서 각각 '활용신청' 필요)
- 조달청_나라장터 사용자정보서비스 : 수요기관 정보(주소, 전화번호 등)
- 조달청_나라장터 입찰공고정보서비스 : 입찰공고(발주) 목록
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from urllib.parse import unquote

import requests

USER_INFO_URL = "https://apis.data.go.kr/1230000/ao/UsrInfoService02/getDminsttInfo02"
BID_BASE_URL = "https://apis.data.go.kr/1230000/ad/BidPublicInfoService02"

# 업무구분 → '나라장터검색조건에 의한 입찰공고 조회' 오퍼레이션
BID_OPERATIONS = {
    "물품": "getBidPblancListInfoThngPPSSrch02",
    "공사": "getBidPblancListInfoCnstwkPPSSrch02",
    "용역": "getBidPblancListInfoServcPPSSrch02",
    "외자": "getBidPblancListInfoFrgcptPPSSrch02",
}

MAX_BID_DAYS = 7  # 입찰공고 API는 한 번에 최대 7일까지만 조회 가능 (2026.11.10 변경)
PAGE_SIZE = 100
MAX_PAGES = 50  # 한 번 요청에서 가져올 최대 페이지 (트래픽 보호용)

GATEWAY_ERRORS = {
    "SERVICE_KEY_IS_NOT_REGISTERED_ERROR": "등록되지 않은 인증키입니다. 키를 정확히 넣었는지, "
    "해당 API 활용신청이 승인됐는지 확인하세요. (승인 직후에는 1~2시간 걸릴 수 있어요)",
    "LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR": "오늘 호출 가능한 횟수를 모두 썼습니다. 내일 다시 시도하세요.",
    "LIMITED_NUMBER_OF_SERVICE_REQUESTS_PER_SECOND_EXCEEDS_ERROR": "짧은 시간에 요청이 너무 많았습니다. 잠시 후 다시 시도하세요.",
    "DEADLINE_HAS_EXPIRED_ERROR": "인증키 사용 기한이 만료되었습니다. 공공데이터포털에서 연장하세요.",
    "SERVICE_ACCESS_DENIED_ERROR": "이 API에 대한 접근 권한이 없습니다. 활용신청을 확인하세요.",
}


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


def _parse(payload: dict | str) -> Page:
    """API 응답(JSON)을 Page로 변환. 오류면 ApiError."""
    if isinstance(payload, str):
        # 게이트웨이 오류는 type=json을 줘도 XML로 올 때가 있음
        m = re.search(r"<(?:errMsg|returnAuthMsg)>([^<]+)<", payload)
        code = re.search(r"<returnAuthMsg>([^<]+)<", payload)
        key = code.group(1) if code else (m.group(1) if m else "")
        raise ApiError(GATEWAY_ERRORS.get(key, f"API 오류: {key or payload[:200]}"))

    if "OpenAPI_ServiceResponse" in payload:
        h = payload["OpenAPI_ServiceResponse"].get("cmmMsgHeader", {})
        err = h.get("errMsg", "")
        auth = h.get("returnAuthMsg", "")
        msg = GATEWAY_ERRORS.get(err) or GATEWAY_ERRORS.get(auth) or f"API 오류: {auth or err}"
        raise ApiError(msg)

    resp = payload.get("response", payload)
    header = resp.get("header", {})
    code = str(header.get("resultCode", "00"))
    if code not in ("00", "0"):
        raise ApiError(f"API 오류({code}): {header.get('resultMsg', '')}")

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
        raise ApiError(f"나라장터 서버에 연결하지 못했습니다: {last_exc}")

    def _get_all(self, url: str, params: dict, max_pages: int = MAX_PAGES) -> list[dict]:
        rows: list[dict] = []
        for page_no in range(1, max_pages + 1):
            page = self._get(url, {**params, "pageNo": page_no, "numOfRows": PAGE_SIZE})
            rows.extend(page.items)
            if not page.items or len(rows) >= page.total_count:
                break
        return rows

    # ---- 수요기관 정보 -------------------------------------------------
    def search_institutions(self, name: str = "", code: str = "") -> list[dict]:
        """수요기관명(일부) 또는 수요기관코드로 수요기관 정보를 찾는다.

        이 API는 조회구분(inqryDiv)=1(등록일 기준)일 때 등록기간이 필수라서,
        먼저 넓은 기간으로 한 번에 조회하고, 서버가 거부하면 연 단위로 나눠 조회한다.
        """
        if not name and not code:
            raise ApiError("수요기관명 또는 수요기관코드를 입력하세요.")
        base = {"inqryDiv": "1", "dminsttNm": name, "dminsttCd": code}
        now = datetime.now()
        try:
            return self._get_all(USER_INFO_URL, {**base, "inqryBgnDt": "190001010000",
                                                 "inqryEndDt": now.strftime("%Y%m%d2359")})
        except ApiError as wide_error:
            if "인증키" in str(wide_error) or "호출" in str(wide_error):
                raise
        rows: list[dict] = []
        for year in range(now.year, 1999, -1):
            rows.extend(self._get_all(USER_INFO_URL, {**base, "inqryBgnDt": f"{year}01010000",
                                                      "inqryEndDt": f"{year}12312359"}))
        return rows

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
    seen = set()
    out = []
    for r in rows:
        key = (r.get("bidNtceNo"), r.get("bidNtceOrd"), r.get("_업무구분"))
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out
