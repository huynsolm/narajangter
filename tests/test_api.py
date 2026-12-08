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


def test_search_institutions_falls_back_to_yearly_when_wide_range_rejected():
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
