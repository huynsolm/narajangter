from datetime import date

import pytest

from narajangter.api import ApiError, NaraClient, _parse, dedupe_bids, normalize_key, split_periods


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
        self.text = payload if isinstance(payload, str) else ""

    def json(self):
        if isinstance(self.payload, str):
            raise ValueError
        return self.payload


class FakeSession:
    """요청을 기록하고, handler(params)가 돌려준 응답을 준다."""

    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, dict(params)))
        return FakeResponse(self.handler(url, params))


def ok(items, total=None):
    return {"response": {"header": {"resultCode": "00", "resultMsg": "정상"},
                         "body": {"items": items, "numOfRows": 100, "pageNo": 1,
                                  "totalCount": len(items) if total is None else total}}}


def test_parse_list_items():
    page = _parse(ok([{"a": 1}, {"a": 2}]))
    assert page.items == [{"a": 1}, {"a": 2}] and page.total_count == 2


def test_parse_item_wrapper_single_object():
    page = _parse({"response": {"header": {"resultCode": "00"},
                                "body": {"items": {"item": {"a": 1}}, "totalCount": "1"}}})
    assert page.items == [{"a": 1}]


def test_parse_empty_items_string():
    page = _parse({"response": {"header": {"resultCode": "00"}, "body": {"items": "", "totalCount": 0}}})
    assert page.items == [] and page.total_count == 0


def test_parse_gateway_error_json():
    payload = {"OpenAPI_ServiceResponse": {"cmmMsgHeader": {
        "errMsg": "SERVICE_KEY_IS_NOT_REGISTERED_ERROR", "returnAuthMsg": "등록되지 않은 서비스키",
        "returnReasonCode": "30"}}}
    with pytest.raises(ApiError, match="인증키"):
        _parse(payload)


def test_parse_gateway_error_xml():
    xml = ("<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICE ERROR</errMsg>"
           "<returnAuthMsg>LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR</returnAuthMsg>"
           "</cmmMsgHeader></OpenAPI_ServiceResponse>")
    with pytest.raises(ApiError, match="호출"):
        _parse(xml)


def test_parse_result_code_error():
    with pytest.raises(ApiError, match="07"):
        _parse({"response": {"header": {"resultCode": "07", "resultMsg": "입력범위값 초과 에러"}}})


def test_normalize_encoding_key():
    assert normalize_key(" abc%2Bdef%3D%3D ") == "abc+def=="
    assert normalize_key("abc+def==") == "abc+def=="


def test_split_periods_max_7_days():
    w = split_periods(date(2026, 11, 1), date(2026, 11, 20), 7)
    assert w == [(date(2026, 11, 1), date(2026, 11, 7)), (date(2026, 11, 8), date(2026, 11, 14)),
                 (date(2026, 11, 15), date(2026, 11, 20))]
    assert split_periods(date(2026, 1, 1), date(2026, 1, 1), 7) == [(date(2026, 1, 1), date(2026, 1, 1))]


def test_pagination_follows_total_count():
    def handler(url, params):
        n = int(params["pageNo"])
        items = [{"i": (n - 1) * 100 + k} for k in range(100 if n < 3 else 50)]
        return ok(items, total=250)

    s = FakeSession(handler)
    rows = NaraClient("k", session=s)._get_all("http://x", {})
    assert len(rows) == 250 and len(s.calls) == 3


def test_search_bids_splits_periods_and_tags_kind():
    def handler(url, params):
        return ok([{"bidNtceNo": f"R{params['inqryBgnDt']}", "bidNtceOrd": "000"}])

    s = FakeSession(handler)
    rows = NaraClient("k", session=s).search_bids(date(2026, 11, 1), date(2026, 11, 10), ["물품", "용역"],
                                                  dminstt_name="서울")
    assert len(s.calls) == 4  # 2개 기간 × 2개 업무구분
    url, params = s.calls[0]
    assert url.endswith("getBidPblancListInfoThngPPSSrch02")
    assert params["inqryDiv"] == "1" and params["dminsttNm"] == "서울" and params["type"] == "json"
    assert params["inqryBgnDt"] == "202611010000" and params["inqryEndDt"] == "202611072359"
    assert "bidNtceNm" not in params  # 빈 값은 보내지 않음
    assert {r["_업무구분"] for r in rows} == {"물품", "용역"}


def test_search_institutions_skips_rejected_wide_range_legacy():
    def handler(url, params):
        if params["inqryBgnDt"].startswith("1900"):
            return {"response": {"header": {"resultCode": "07", "resultMsg": "입력범위값 초과 에러"}}}
        if params["inqryBgnDt"].startswith("2020"):
            return ok([{"dminsttCd": "1", "dminsttNm": "테스트기관"}])
        return ok([])

    s = FakeSession(handler)
    rows = NaraClient("k", session=s).search_institutions(name="테스트")
    assert rows == [{"dminsttCd": "1", "dminsttNm": "테스트기관"}]
    assert s.calls[0][0].endswith("UsrInfoService02/getDminsttInfo02")


def test_search_institutions_key_error_does_not_fall_back():
    def handler(url, params):
        return {"OpenAPI_ServiceResponse": {"cmmMsgHeader": {"errMsg": "SERVICE_KEY_IS_NOT_REGISTERED_ERROR"}}}

    s = FakeSession(handler)
    with pytest.raises(ApiError, match="인증키"):
        NaraClient("k", session=s).search_institutions(name="x")
    assert len(s.calls) == 1


def test_dedupe_bids():
    rows = [{"bidNtceNo": "A", "bidNtceOrd": "000", "_업무구분": "물품"}] * 2
    assert len(dedupe_bids(rows)) == 1


def test_missing_key():
    with pytest.raises(ApiError):
        NaraClient("  ")


# ---- 납품요구 ---------------------------------------------------------------
from narajangter.api import MAX_PAGES, filter_by_name  # noqa: E402


def test_filter_by_name_all_words_ignoring_spaces_and_case():
    rows = [{"dlvrReqNm": "2026년 사무용 책상 및 의자 구매"}, {"dlvrReqNm": "책상 구매"},
            {"dlvrReqNm": "LED 조명 교체"}]
    assert filter_by_name(rows, "dlvrReqNm", "책상 의자") == [rows[0]]
    assert filter_by_name(rows, "dlvrReqNm", "사무용책상") == [rows[0]]  # 띄어쓰기 무시
    assert filter_by_name(rows, "dlvrReqNm", "led") == [rows[2]]  # 대소문자 무시
    assert filter_by_name(rows, "dlvrReqNm", "  ") == rows


def test_search_delivery_requests_splits_month_and_filters_name():
    def handler(url, params):
        return ok([
            {"dlvrReqNo": f"R{params['inqryBgnDate']}", "dlvrReqChgOrd": "00", "dlvrReqNm": "사무용 책상 구매"},
            {"dlvrReqNo": f"X{params['inqryBgnDate']}", "dlvrReqChgOrd": "00", "dlvrReqNm": "복사용지 구매"},
        ])

    s = FakeSession(handler)
    rows = NaraClient("k", session=s).search_delivery_requests(
        date(2026, 1, 1), date(2026, 2, 28), name_keyword="책상", dminstt_name="강원대학교")
    # 59일 → 28일 단위 3번 (1/1~1/28, 1/29~2/25, 2/26~2/28)
    assert len(s.calls) == 3
    url, params = s.calls[0]
    assert url.endswith("ShoppingMallPrdctInfoService/getDlvrReqInfoList")
    assert params["inqryDiv"] == "1" and params["dminsttNm"] == "강원대학교"
    assert params["inqryBgnDate"] == "20260101" and params["inqryEndDate"] == "20260128"
    assert s.calls[2][1]["inqryBgnDate"] == "20260226" and s.calls[2][1]["inqryEndDate"] == "20260228"
    assert "dminsttCd" not in params
    assert [r["dlvrReqNm"] for r in rows] == ["사무용 책상 구매"] * 3


def test_delivery_dedupes_same_number_and_change_order_only():
    def handler(url, params):
        return ok([{"dlvrReqNo": "A", "dlvrReqChgOrd": "00", "dlvrReqNm": "책상"},
                   {"dlvrReqNo": "A", "dlvrReqChgOrd": "00", "dlvrReqNm": "책상"},
                   {"dlvrReqNo": "A", "dlvrReqChgOrd": "01", "dlvrReqNm": "책상"}])

    rows = NaraClient("k", session=FakeSession(handler)).search_delivery_requests(
        date(2026, 1, 1), date(2026, 1, 5), name_keyword="책상")
    assert [(r["dlvrReqNo"], r["dlvrReqChgOrd"]) for r in rows] == [("A", "00"), ("A", "01")]


def test_truncated_flag_when_page_cap_reached():
    def handler(url, params):
        return ok([{"i": params["pageNo"], "k": n} for n in range(100)], total=10**6)

    client = NaraClient("k", session=FakeSession(handler))
    assert client.truncated is False
    rows = client._get_all("http://x", {})
    assert len(rows) == MAX_PAGES * 100 and client.truncated is True


def test_not_truncated_when_all_fetched():
    client = NaraClient("k", session=FakeSession(lambda u, p: ok([{"a": 1}], total=1)))
    client._get_all("http://x", {})
    assert client.truncated is False


# ---- 실제 API에서 확인한 오류 형태 (2026-12-08, 수요기관 API에 기간 13개월 이상 요청 시) ----------
NKONEPS_RANGE_ERROR = {"nkoneps.com.response.ResponseError": {
    "header": {"resultCode": "07", "resultMsg": "입력범위값 초과 에러"}}}


def test_parse_nkoneps_wrapped_error_is_error_not_empty():
    with pytest.raises(ApiError, match="07"):
        _parse(NKONEPS_RANGE_ERROR)


def test_search_institutions_uses_yearly_windows_from_1980():
    def handler(url, params):
        b, e = params["inqryBgnDt"], params["inqryEndDt"]
        if b[:4] != e[:4]:  # 1년 넘는 기간은 실제 API처럼 오류
            return NKONEPS_RANGE_ERROR
        if b.startswith("1998"):
            return ok([{"dminsttCd": "6260000", "dminsttNm": "부산광역시", "rgstDt": "1998-01-01"}])
        return ok([])

    s = FakeSession(handler)
    rows = NaraClient("k", session=s).search_institutions(name="부산광역시")
    assert rows == [{"dminsttCd": "6260000", "dminsttNm": "부산광역시", "rgstDt": "1998-01-01"}]
    years = sorted(p["inqryBgnDt"][:4] for _, p in s.calls)
    assert years[0] == "1980" and years[-1] == str(date.today().year)
    assert all(p["inqryBgnDt"][:4] == p["inqryEndDt"][:4] for _, p in s.calls)
