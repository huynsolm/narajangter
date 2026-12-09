"""나라장터(조달청) 공공데이터 OpenAPI 호출 모듈.

사용하는 API (공공데이터포털에서 각각 '활용신청' 필요)
- 조달청_나라장터 사용자정보서비스 : 수요기관 정보(주소, 전화번호 등)
- 조달청_나라장터 입찰공고정보서비스 : 입찰공고(발주) 목록
- 조달청_나라장터쇼핑몰 품목정보 서비스 : 납품요구
- 조달청_나라장터 계약정보서비스 : 계약 담당부서·담당자 (기관이 직접 맺은 계약 기준)
"""

from __future__ import annotations

import hashlib
import itertools
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from urllib.parse import unquote
from zoneinfo import ZoneInfo

import requests

USER_INFO_URL = "https://apis.data.go.kr/1230000/ao/UsrInfoService02/getDminsttInfo02"
BID_BASE_URL = "https://apis.data.go.kr/1230000/ad/BidPublicInfoService02"
# 나라장터쇼핑몰 품목정보 서비스 > 납품요구정보 현황 목록조회
DELIVERY_URL = "https://apis.data.go.kr/1230000/at/ShoppingMallPrdctInfoService/getDlvrReqInfoList"
# 나라장터쇼핑몰 품목정보 서비스 > 특정품목조달내역 목록 조회 (업체사업자번호·세부품명번호 검색)
SPECIFIC_URL = "https://apis.data.go.kr/1230000/at/ShoppingMallPrdctInfoService/getSpcifyPrdlstPrcureInfoList"
CONTRACT_BASE_URL = "https://apis.data.go.kr/1230000/ao/CntrctInfoService"

# 업무구분 → '나라장터검색조건에 의한 계약현황 조회' 오퍼레이션 (외자는 기관 자체계약이 드물어 제외)
CONTRACT_OPERATIONS = {
    "물품": "getCntrctInfoListThngPPSSrch",
    "공사": "getCntrctInfoListCnstwkPPSSrch",
    "용역": "getCntrctInfoListServcPPSSrch",
}

# 업무구분 → '나라장터검색조건에 의한 입찰공고 조회' 오퍼레이션
BID_OPERATIONS = {
    "물품": "getBidPblancListInfoThngPPSSrch02",
    "공사": "getBidPblancListInfoCnstwkPPSSrch02",
    "용역": "getBidPblancListInfoServcPPSSrch02",
    "외자": "getBidPblancListInfoFrgcptPPSSrch02",
}

MAX_BID_DAYS = 7  # 입찰공고 API는 한 번에 최대 7일까지만 조회 가능 (2026.11.10 변경)
MAX_CONTRACT_DAYS = 7  # 계약정보 API도 최대 7일 (2026.11.10 변경, 실측: 8일이면 결과코드 07)
MIN_SPLIT_DAYS = 7  # 큰 구간(5,000건 초과)은 14일 → 7일로 더 나눈다
MAX_SPECIFIC_DAYS = 28  # 명세는 12개월이지만 업체 전체('%') 검색이 느려(실측: 6개월 44초, 12개월 시간 초과) 28일씩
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


class BudgetExhausted(ApiError):
    """이번 조회에 허용한 호출 수를 다 썼을 때."""


class CallBudget:
    """실제 HTTP 호출 수 상한. 재시도·페이지 넘김·병렬 요청이 모두 같은 예산을 쓴다.

    parent가 있으면 parent(예: 하루 카운터)에도 함께 1씩 쓰고, 둘 중 하나라도 다 쓰면 호출하지 않는다.
    """

    def __init__(self, limit: int, parent: "CallBudget | None" = None, name: str = "이번 조회"):
        self.limit = limit
        self.used = 0
        self.parent = parent
        self.name = name
        self.exhausted_by = ""  # 마지막으로 막힌 상한의 이름
        self._lock = threading.Lock()

    @property
    def remaining(self) -> int:
        own = max(self.limit - self.used, 0)
        return min(own, self.parent.remaining) if self.parent else own

    def take(self) -> bool:
        with self._lock:
            if self.used >= self.limit:
                self.exhausted_by = f"{self.name} {self.limit:,}회"
                return False
            if self.parent and not self.parent.take():
                self.exhausted_by = self.parent.exhausted_by
                return False
            self.used += 1
            return True


class DailyCounter(CallBudget):
    """인증키별·한국 날짜별 호출 수 추정치. 날짜가 바뀌면 0부터. 앱 메모리에만 있다(재시작하면 0)."""

    def __init__(self, limit: int, name: str = "오늘 하루(추정)"):
        super().__init__(limit, name=name)
        self.day = _today_kst()

    def _roll(self) -> None:
        today = _today_kst()
        if today != self.day:
            self.day, self.used = today, 0

    @property
    def remaining(self) -> int:
        with self._lock:
            self._roll()
        return max(self.limit - self.used, 0)

    def take(self) -> bool:
        with self._lock:
            self._roll()
            if self.used >= self.limit:
                self.exhausted_by = f"{self.name} {self.limit:,}회"
                return False
            self.used += 1
            return True


class RowQuota:
    """한 조회가 저장할 수 있는 행 수. 병렬로 받아도 넘지 않도록 페이지를 받기 전에 자리를 예약하고,
    받은 뒤 실제 행 수만 남긴다(검사와 반영을 잠금 안에서 처리)."""

    def __init__(self, limit: int, used: int = 0):
        self.limit = limit
        self.used = used  # 예약 포함
        self.hit = False  # 예약이 한 번이라도 거절됐으면 True (상한 도달)
        self._lock = threading.Lock()

    def reserve(self, n: int) -> bool:
        with self._lock:
            if self.used + n > self.limit:
                self.hit = True
                return False
            self.used += n
            return True

    def release(self, n: int) -> None:
        with self._lock:
            self.used -= n


def key_id(key: str) -> str:
    """인증키를 구분하는 짧은 해시 (인증키 원문은 저장·표시하지 않는다).
    API 호출과 같은 정규화(Encoding 키 → Decoding 키)를 거쳐야 같은 키가 한 카운터·저장소를 쓴다."""
    return hashlib.sha256(normalize_key(key).encode()).hexdigest()[:16]


_GENERATIONS = itertools.count(1)  # 구간 1페이지를 받을 때마다 커지는 번호 (프로세스 안에서 순서 보장)


def _today_kst() -> date:
    return datetime.now(ZoneInfo("Asia/Seoul")).date()


@dataclass(eq=False)
class Window:
    """업체·품목 조회의 한 기간 구간. 받은 페이지·다음 페이지·완료 상태를 담아 이어 받을 수 있다.

    첫 페이지의 전체 건수가 페이지 상한(MAX_PAGES × PAGE_SIZE)을 넘으면 더 짧은 자식 구간으로 나누고,
    부모가 받은 첫 페이지는 버린다(자식과 중복 집계 방지).
    """
    label: str
    params: dict
    start: date
    end: date
    total: int | None = None
    next_page: int = 1
    rows: list = field(default_factory=list)
    done: bool = False
    truncated: bool = False
    children: list | None = None
    fetched_at: float = 0.0  # 마지막으로 받은 시각 (time.time())
    generation: int = 0  # 1페이지를 받을 때 정해지는 세대 번호. 새로 받기(새 구간)는 더 큰 세대, 이어 받기는 같은 세대
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def key(self) -> tuple:
        return (self.label, tuple(sorted(self.params.items())), self.start, self.end)

    def snapshot(self) -> "Window":
        """진행 상태를 복사한 새 구간 (행 목록·자식도 복사, 잠금은 새로). 조회끼리 객체를 공유하지 않기 위해 쓴다."""
        with self.lock:
            return Window(self.label, dict(self.params), self.start, self.end, self.total, self.next_page,
                          [dict(r) for r in self.rows], self.done, self.truncated,
                          None if self.children is None else [c.snapshot() for c in self.children],
                          self.fetched_at, self.generation)

    def progress(self) -> tuple:
        """같은 세대 안에서 얼마나 받았는지 (비교용): (모두 끝났는지, 받은 행 수)."""
        leaves = leaf_windows([self])
        return (all(w.done for w in leaves), self.row_count())

    def newer_than(self, other: "Window") -> bool:
        """저장본(other)을 이 구간으로 바꿔야 하는지: 더 새 세대이거나, 같은 세대에서 더 많이 받았을 때."""
        if self.generation != other.generation:
            return self.generation > other.generation
        return self.progress() > other.progress()

    def fresh(self) -> "Window":
        """받은 것 없이 처음부터 받는 같은 구간."""
        return Window(self.label, dict(self.params), self.start, self.end)

    def row_count(self) -> int:
        return sum(len(w.rows) for w in leaf_windows([self]))

    def remaining_calls(self) -> int:
        """이 구간을 끝내는 데 더 필요한 호출 수(재시도·재분할 제외 추정)."""
        if self.done or self.children is not None:
            return 0
        if self.total is None:
            return 1
        pages = min(-(-self.total // PAGE_SIZE), MAX_PAGES)
        return max(pages - (self.next_page - 1), 0)


def leaf_windows(windows: list[Window]) -> list[Window]:
    """나뉜 구간은 자식으로 바꿔 실제로 데이터를 담는 구간만."""
    out: list[Window] = []
    for w in windows:
        out.extend(leaf_windows(w.children) if w.children is not None else [w])
    return out


def fit_rows(windows: list[Window], limit: int) -> list[Window]:
    """여러 저장본을 이어 붙인 결과가 행 상한을 넘지 않게 한다: 최근 구간부터 담고, 넘치는 구간은 비운다
    (처음부터 다시 받음). 한 조회가 저장하는 행이 limit을 넘지 않도록 보장한다."""
    out: dict[int, Window] = {}
    used = 0
    for i, w in sorted(enumerate(windows), key=lambda t: t[1].start, reverse=True):
        n = w.row_count()
        if used + n <= limit:
            out[i], used = w, used + n
        else:
            out[i] = w.fresh()
    return [out[i] for i in range(len(windows))]


def estimate_calls(windows: list[Window]) -> int:
    """남은 호출 수 추정: Σ max(ceil(total/100) − 받은 페이지, 0). 재시도·재분할은 따로 생길 수 있다."""
    return sum(w.remaining_calls() for w in leaf_windows(windows))


def collect_rows(windows: list[Window]) -> list[dict]:
    return merge_by_key([r for w in leaf_windows(windows) for r in w.rows], SPECIFIC_KEYS)


WILDCARD_FAILED = ("업체 전체 품목 조회를 사용할 수 없습니다. 품목번호(세부품명번호)를 함께 입력하세요.")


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
    def __init__(self, service_key: str, session: requests.Session | None = None, timeout: int = 30,
                 budget: CallBudget | None = None):
        self.key = normalize_key(service_key)
        if not self.key:
            raise ApiError("인증키가 없습니다. 공공데이터포털에서 받은 인증키를 설정하세요.")
        self.session = session or requests.Session()
        self.timeout = timeout
        self.truncated = False  # 페이지 상한(MAX_PAGES)에 걸려 일부만 가져왔으면 True
        self.unverified_changes = 0  # 기간 밖 변경차수를 확인하지 못한 납품요구 수
        self.budget = budget  # 있으면 실제 호출(재시도 포함)마다 1씩 쓰고, 다 쓰면 BudgetExhausted
        self.budget_exhausted = False  # 예산을 다 써서 일부만 가져왔으면 True
        self.skipped_contacts: set[str] = set()  # 연락처 코드 재검색을 상한 때문에 시도하지 않은 수요기관코드

    # ---- 저수준 호출 -------------------------------------------------
    def _get(self, url: str, params: dict) -> Page:
        query = {"serviceKey": self.key, "type": "json", **{k: v for k, v in params.items() if v not in (None, "")}}
        last_exc: Exception | None = None
        for attempt in range(3):
            if self.budget and not self.budget.take():
                raise BudgetExhausted(f"호출 상한({self.budget.exhausted_by})에 도달했습니다.")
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
            try:
                page = self._get(url, {**params, "pageNo": page_no, "numOfRows": PAGE_SIZE})
            except BudgetExhausted:  # 예산을 다 쓰면 지금까지 받은 것만 돌려준다 (부분 결과)
                self.budget_exhausted = True
                return rows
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
        missing = [code for code in pairs if code not in found]
        self.skipped_contacts = set(missing[fallback_limit:])  # 못 찾은 게 아니라 시도하지 않은 것
        for code in missing[:fallback_limit]:
            info = next((i for i in self.search_institutions(code=code) if i.get("dminsttCd") == code), None)
            if info:
                found[code] = info
        return found

    def institution_biznos(self, targets: dict[str, str]) -> dict[str, str]:
        """{수요기관코드: 날짜(YYYYMMDD)} → {수요기관코드: 사업자등록번호}.

        응답에 없으면 빈 문자열(확정적으로 '없음'). 호출이 실패한 기관(오류·호출 상한)은 결과에서 빠지고
        failed_biznos에 들어간다 → 화면은 '없음'으로 저장하지 않고 다음에 다시 시도한다.

        특정품목조달내역 응답에는 수요기관 사업자번호가 없다(실측). 같은 기관·같은 날짜의 납품요구
        (납품요구 API, 1곳 1회)에는 dminsttBizno가 있으므로 그것을 쓴다. 이 번호로 사용자정보 API를
        1회 더 부르면 수요기관 대표 전화·팩스를 얻는다(코드 재검색 약 47회 대신 2회).
        """
        def one(item: tuple[str, str]) -> tuple[str, str | None]:
            code, day = item
            try:
                page = self._get(DELIVERY_URL, {"inqryDiv": "1", "inqryBgnDate": day, "inqryEndDate": day,
                                                "dminsttCd": code, "pageNo": 1, "numOfRows": 10})
            except BudgetExhausted:
                self.budget_exhausted = True
                return code, None
            except ApiError:
                return code, None
            return code, next((i["dminsttBizno"] for i in page.items
                               if i.get("dminsttCd") == code and i.get("dminsttBizno")), "")

        with ThreadPoolExecutor(max_workers=PARALLEL_REQUESTS) as pool:
            results = list(pool.map(one, targets.items()))
        self.failed_biznos = {code for code, bizno in results if bizno is None}
        return {code: bizno for code, bizno in results if bizno is not None}

    # ---- 계약 담당자 (계약정보서비스) -------------------------------------------------
    def institution_staff(self, code: str, weeks: int, today: date | None = None,
                          stop_at_first: bool = False) -> list[dict]:
        """수요기관코드가 '계약기관'인 계약(=그 기관이 직접 맺은 계약)에서 담당부서·담당자·전화를 모은다.

        - 수요기관정보 API에는 담당부서·담당자 항목이 없다. 계약정보의 수요기관목록(dminsttList)에도
          담당자 칸이 있지만 실제로는 비어 있다(실측). 그래서 기관 자체계약의 '계약기관 담당자'를 쓴다.
        - 조달청이 대신 계약한 건(중앙조달)은 계약기관이 조달청이라 잡히지 않는다.
        - 기간은 한 번에 7일 → 최근 주부터 거꾸로 weeks주. stop_at_first면 찾은 주에서 멈춘다(호출 절약).
        반환: 계약 최신순 [{dept, name, tel, fax, date, cntrctNm, kind, url}]
        """
        if not code:
            return []
        end = today or date.today()
        out: list[dict] = []
        for i in range(weeks):
            w_end = end - timedelta(days=MAX_CONTRACT_DAYS * i)
            w_start = w_end - timedelta(days=MAX_CONTRACT_DAYS - 1)
            for kind, op in CONTRACT_OPERATIONS.items():
                for c in self._get_all(f"{CONTRACT_BASE_URL}/{op}", {
                    "inqryDiv": "1",  # 1: 계약체결일자
                    "inqryBgnDate": w_start.strftime("%Y%m%d"),
                    "inqryEndDate": w_end.strftime("%Y%m%d"),
                    "insttDivCd": "1",  # 1: 계약기관 기준
                    "insttCd": code,
                }, max_pages=5):
                    if c.get("cntrctInsttCd") != code or not (c.get("cntrctInsttOfclNm") or c.get("cntrctInsttChrgDeptNm")):
                        continue
                    out.append({"dept": c.get("cntrctInsttChrgDeptNm", ""), "name": c.get("cntrctInsttOfclNm", ""),
                                "tel": _phone(c.get("cntrctInsttOfclTelNo")), "fax": _phone(c.get("cntrctInsttOfclFaxNo")),
                                "date": c.get("cntrctCnclsDate", ""),
                                "cntrctNm": c.get("cntrctNm") or c.get("cnstwkNm", ""),  # 공사는 cnstwkNm (실측)
                                "kind": kind, "url": c.get("cntrctDtlInfoUrl", "")})
            if out and stop_at_first:
                break
        return sorted(out, key=lambda r: r["date"], reverse=True)

    def latest_staff(self, codes: list[str], weeks: int, today: date | None = None) -> dict[str, dict]:
        """수요기관코드마다 가장 최근 자체계약의 담당자 1명 (못 찾으면 빈 dict)."""
        def one(code: str) -> tuple[str, dict]:
            found = self.institution_staff(code, weeks, today=today, stop_at_first=True)
            # 전화번호가 가려진 건이 있어(실측) 전화번호가 있는 가장 최근 건을 우선한다
            return code, next((f for f in found if f["tel"]), found[0] if found else {})

        with ThreadPoolExecutor(max_workers=PARALLEL_REQUESTS) as pool:
            return dict(pool.map(one, codes))

    # ---- 업체·품목 조달실적 (특정품목조달내역) -------------------------------------------------
    def procurement_windows(self, start: date, end: date, bizno: str = "", item_no: str = "",
                            mode: str = "and", dminstt_name: str = "") -> list[Window]:
        """업체사업자번호와/또는 품목번호 조회를 28일 구간(Window) 목록으로 만든다 (호출 없음).

        - 하나만 넣으면 그 조건으로 조회. 둘 다 넣으면 mode="and"(그 업체의 그 품목, API에 함께 전달)
          또는 mode="or"(업체 전체 실적 + 품목 전체 실적의 합집합).
        - 업체만으로 조회할 때는 품명 '%'(와일드카드)를 쓴다. 명세에 없는 동작(실측)이라
          실패하면 다른 방법으로 자동 대체하지 않고 WILDCARD_FAILED를 안내한다.
        """
        if start > end:
            raise ApiError("시작일이 종료일보다 늦습니다.")
        if not (bizno or item_no):
            raise ApiError("업체사업자등록번호나 품목번호 중 하나는 입력하세요.")
        item = item_params(item_no) if item_no else {}
        base = {"inqryDiv": "1", "dminsttNm": dminstt_name}  # 1: 계약납품요구일자
        wildcard = {"inqryPrdctDiv": "1", "prdctClsfcNoNm": "%"}
        if bizno and item_no and mode == "and":
            queries = [("업체·품목", {**item, "bizRegNo": bizno})]
        else:
            queries = []
            if bizno:
                queries.append(("업체", {**wildcard, "bizRegNo": bizno}))
            if item_no:
                queries.append(("품목", item))
        return [Window(label, {**base, **params}, a, b)
                for label, params in queries for a, b in split_periods(start, end, MAX_SPECIFIC_DAYS)]

    def advance_window(self, w: Window, max_pages: int | None = None, stop=None,
                       quota: RowQuota | None = None) -> None:
        """구간 w를 다음 페이지부터 이어 받는다 (max_pages개까지, 끝나거나 예산·stop()·행 상한이면 멈춤).

        quota가 있으면 페이지를 받기 전에 예상 행 수만큼 예약한다. 예약이 안 되면 받지 않고, 받은 페이지가
        예약보다 많은데 더 예약할 수 없으면 그 페이지는 버리고 next_page를 그대로 둔다(나중에 그 페이지부터).
        """
        with w.lock:
            params = {**w.params, "inqryBgnDate": f"{w.start:%Y%m%d}", "inqryEndDate": f"{w.end:%Y%m%d}"}
            fetched = 0
            while not w.done and w.children is None:
                if (max_pages is not None and fetched >= max_pages) or (stop and stop()):
                    return
                if w.next_page > MAX_PAGES:
                    w.truncated = w.done = True
                    self.truncated = True
                    return
                expect = PAGE_SIZE if w.total is None else max(min(PAGE_SIZE, w.total - len(w.rows)), 1)
                if quota and not quota.reserve(expect):
                    return
                try:
                    page = self._get(SPECIFIC_URL, {**params, "pageNo": w.next_page, "numOfRows": PAGE_SIZE})
                except BudgetExhausted:  # 예산을 다 쓰면 받은 데까지 둔다 (다음에 이어 받기)
                    if quota:
                        quota.release(expect)
                    self.budget_exhausted = True
                    return
                except ApiError as e:
                    if quota:
                        quota.release(expect)
                    if params.get("prdctClsfcNoNm") == "%":
                        raise ApiError(f"{WILDCARD_FAILED} ({e})") from e
                    raise
                fetched += 1
                w.fetched_at = time.time()
                if w.next_page == 1:
                    w.generation = next(_GENERATIONS)
                    w.total = page.total_count
                    span = (w.end - w.start).days + 1
                    if w.total > MAX_PAGES * PAGE_SIZE and span > MIN_SPLIT_DAYS:
                        if quota:
                            quota.release(expect)  # 부모 첫 페이지는 버린다
                        size = 14 if span > 14 else MIN_SPLIT_DAYS
                        w.children = [Window(w.label, w.params, a, b) for a, b in split_periods(w.start, w.end, size)]
                        return
                if quota:
                    extra = len(page.items) - expect
                    if extra > 0 and not quota.reserve(extra):
                        quota.release(expect)  # 이 페이지는 반영하지 않는다
                        return
                    if extra < 0:
                        quota.release(-extra)
                w.rows.extend({**r, "_검색조건": w.label} for r in page.items)
                w.next_page += 1
                if not page.items or len(w.rows) >= (w.total or 0):
                    w.done = True

    def run_windows(self, windows: list[Window], full: bool = True, stop=None,
                    quota: RowQuota | None = None) -> None:
        """full=False: 아직 건수를 모르는 구간의 첫 페이지만(규모 확인). full=True: 끝까지 이어 받기.
        최근 구간부터 하고, 맨 앞 1개는 먼저 혼자 받는다(인증키 오류 등이면 여기서 멈춰 호출을 아낀다)."""
        def needs(w: Window) -> bool:
            return w.children is None and (not w.done if full else w.total is None)

        def step(w: Window) -> None:
            self.advance_window(w, None if full else 1, stop, quota)

        todo = sorted((w for w in leaf_windows(windows) if needs(w)), key=lambda w: w.start, reverse=True)
        first = True
        while todo:
            if first:
                step(todo[0])
                rest, first = todo[1:], False
            else:
                rest = todo
            with ThreadPoolExecutor(max_workers=PARALLEL_REQUESTS) as pool:
                list(pool.map(step, rest))
            # 첫 페이지에서 나뉜 구간의 자식들
            todo = sorted((c for w in todo if w.children for c in leaf_windows(w.children) if needs(c)),
                          key=lambda w: w.start, reverse=True)

    def search_procurement(self, start: date, end: date, bizno: str = "", item_no: str = "",
                           mode: str = "and", dminstt_name: str = "") -> list[dict]:
        """조달실적(계약·납품요구의 물품 행, 변경차수 포함)을 한 번에 끝까지 가져온다.
        행마다 _검색조건(업체/품목/업체·품목)을 붙이고 (번호, 차수, 물품순번)으로 합친다."""
        windows = self.procurement_windows(start, end, bizno, item_no, mode, dminstt_name)
        self.run_windows(windows, full=True)
        return collect_rows(windows)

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
SPECIFIC_KEYS = ("cntrctDlvrReqNo", "cntrctDlvrReqChgOrd", "prdctSno")  # 실측: 이 조합이 행마다 유일


def clean_number(value: str) -> str:
    """하이픈·공백을 뺀다. 예) '123-45-67890' → '1234567890'"""
    return re.sub(r"[\s-]", "", value or "")


def validate_procurement_input(bizno: str, item_no: str) -> str:
    """입력이 틀렸으면 안내문, 맞으면 빈 문자열 (API를 부르기 전에 검사)."""
    if not (bizno or item_no):
        return "업체사업자등록번호나 품목번호 중 하나는 입력하세요."
    if bizno and not re.fullmatch(r"\d{10}", bizno):
        return "업체사업자등록번호는 숫자 10자리입니다. 예) 123-45-67890"
    if item_no and not re.fullmatch(r"\d{8}|\d{10}", item_no):
        return "품목번호는 세부품명번호 숫자 10자리(또는 품명번호 8자리)입니다. 예) 5610170301"
    return ""


def item_params(item_no: str) -> dict:
    """10자리 = 세부품명번호(조회물품구분 2), 8자리 = 물품분류번호(구분 1).
    실측: 8자리를 세부품명번호 칸에 넣으면 0건."""
    if len(item_no) == 10:
        return {"inqryPrdctDiv": "2", "dtilPrdctClsfcNo": item_no}
    return {"inqryPrdctDiv": "1", "prdctClsfcNo": item_no}


def merge_by_key(rows: list[dict], keys: tuple[str, ...]) -> list[dict]:
    """같은 행이 두 조건(업체/품목)에 모두 걸리면 1행으로 합치고 _검색조건을 '업체·품목'으로."""
    merged: dict[tuple, dict] = {}
    for r in rows:
        k = tuple(r.get(x) for x in keys)
        if k not in merged:
            merged[k] = dict(r)  # 입력 행(저장된 구간의 행)은 고치지 않는다
        elif merged[k]["_검색조건"] != r["_검색조건"]:
            merged[k]["_검색조건"] = "업체·품목"
    return list(merged.values())


def latest_order_rows(rows: list[dict]) -> list[dict]:
    """번호마다 '조회 기간 안에서 가장 큰 변경차수'의 행만 남긴다.

    실측: 후속 차수는 바뀌지 않은 품목까지 전체 품목을 다시 주고, 빠진 품목은 수량·금액 0으로 준다.
    그래서 품목순번별 마지막 행이 아니라 '최신 차수의 행 전체'를 써야 빠진 품목이 옛 금액으로 남지 않는다.
    기간 뒤의 변경은 알 수 없다(현재 최종 금액이 아님).
    """
    top: dict[str, str] = {}
    for r in rows:
        no, order = r.get("cntrctDlvrReqNo"), str(r.get("cntrctDlvrReqChgOrd", ""))
        if order > top.get(no, ""):
            top[no] = order
    return [r for r in rows if str(r.get("cntrctDlvrReqChgOrd", "")) == top.get(r.get("cntrctDlvrReqNo"))]


def not_final_count(rows: list[dict]) -> int:
    """기간 안 최신 차수가 최종 차수가 아닌(=기간 뒤에 변경이 있는) 번호 수."""
    return len({r.get("cntrctDlvrReqNo") for r in latest_order_rows(rows) if r.get("fnlCntrctDlvrReqChgOrdYn") == "N"})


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


def bizno_targets(rows: list[dict]) -> dict[str, str]:
    """수요기관코드마다 사업자번호를 찾을 날짜(YYYYMMDD). 납품요구 행의 날짜를 우선한다."""
    out: dict[str, str] = {}
    for r in sorted(rows, key=lambda r: r.get("cntrctDlvrDivNm") != "납품요구"):
        code, day = r.get("dminsttCd"), re.sub(r"\D", "", str(r.get("cntrctDlvrReqDate", "")))
        if code and len(day) == 8:
            out.setdefault(code, day)
    return out


def fill_contacts(rows: list[dict], contacts: dict[str, dict]) -> list[dict]:
    """contacts에 있는 수요기관의 행에만 대표 전화·팩스·주소를 붙인다."""
    return [add_contacts([r], contacts)[0] if r.get("dminsttCd") in contacts else r for r in rows]


def fill_staff(rows: list[dict], staff: dict[str, dict]) -> list[dict]:
    """staff에 있는 수요기관의 행에만 담당자를 붙인다 (다른 기관 행은 그대로 둔다)."""
    return [add_staff([r], staff)[0] if r.get("dminsttCd") in staff else r for r in rows]


def _phone(value) -> str:
    """전화·팩스 번호. API가 '*'로 가려서 주는 건(실측)은 빈칸으로."""
    value = str(value or "").strip()
    return "" if "*" in value else value


def add_staff(rows: list[dict], staff: dict[str, dict]) -> list[dict]:
    """각 행에 수요기관의 최근 계약 담당부서·담당자·전화를 붙인다 (없으면 빈칸)."""
    out = []
    for r in rows:
        s = staff.get(r.get("dminsttCd")) or {}
        out.append({**r, "_staffDept": s.get("dept", ""), "_staffNm": s.get("name", ""),
                    "_staffTel": s.get("tel", ""), "_staffFax": s.get("fax", ""),
                    "_staffDate": s.get("date", "")})
    return out


def staff_summary(rows: list[dict]) -> list[dict]:
    """같은 담당부서·담당자·전화를 묶어 계약 건수와 최근 계약을 센다 (최근 계약순)."""
    groups: dict[tuple, dict] = {}
    for r in rows:  # rows는 최신순
        k = (r["dept"], r["name"], r["tel"])
        if k not in groups:
            groups[k] = {**r, "count": 0}
        groups[k]["count"] += 1
    return list(groups.values())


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


def normalize_period(period) -> tuple[date, date] | None:
    """기간 선택값 → (시작, 끝). 시작일만 고르면 하루로, 아무것도 안 고르면 None.

    Streamlit 기간 선택기는 날짜를 하나만 고르면 1개짜리 튜플, 지우면 빈 튜플을 준다.
    """
    if isinstance(period, date):
        return period, period
    dates = [d for d in (period or ()) if isinstance(d, date)]
    if not dates:
        return None
    return dates[0], dates[-1]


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
