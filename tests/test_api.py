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


# ---- 납품요구 → 수요기관 연락처 (dminsttBizno는 명세엔 없지만 실제 응답에 있음, 2026-12-08 확인) ----
def test_institution_contacts_by_bizno_exact_code_match_only():
    def handler(url, params):
        assert url.endswith("UsrInfoService02/getDminsttInfo02")
        assert params["inqryDiv"] == "3" and "inqryBgnDt" not in params
        if params["bizno"] == "6058300337":
            return ok([{"dminsttCd": "7180269", "dminsttNm": "성북초등학교", "telNo": "051-719-1104",
                        "faxNo": "051-805-7536", "adrs": "부산광역시 남구"}])
        # 같은 사업자번호를 쓰는 다른 기관만 나오면 연결하지 않는다 (추측 금지)
        return ok([{"dminsttCd": "9999999", "dminsttNm": "다른 기관", "telNo": "02-000-0000"}])

    s = FakeSession(handler)
    rows = [{"dminsttCd": "7180269", "dminsttBizno": "6058300337"},
            {"dminsttCd": "7180269", "dminsttBizno": "6058300337"},  # 같은 기관 → 1번만 호출
            {"dminsttCd": "1111111", "dminsttBizno": "1234567890"},
            {"dminsttCd": "2222222"}]  # 사업자번호 없음 → 호출 안 함
    contacts = NaraClient("k", session=s).institution_contacts(rows, fallback_limit=0)
    assert len(s.calls) == 2
    assert contacts == {"7180269": {"dminsttCd": "7180269", "dminsttNm": "성북초등학교", "telNo": "051-719-1104",
                                    "faxNo": "051-805-7536", "adrs": "부산광역시 남구"}}


def test_add_contacts_fills_columns():
    from narajangter.api import add_contacts
    rows = [{"dminsttCd": "1"}, {"dminsttCd": "2"}]
    out = add_contacts(rows, {"1": {"telNo": "051-1", "faxNo": "051-2", "adrs": "부산", "dtlAdrs": "1층"}})
    assert out[0]["_dminsttTelNo"] == "051-1" and out[0]["_dminsttAdrs"] == "부산 1층"
    assert out[1]["_dminsttTelNo"] == ""


def test_institution_contacts_falls_back_to_code_search_for_parent_bizno():
    # 실제 사례: 부산진경찰서(1811862)는 경찰청(1320000)의 사업자번호를 씀
    def handler(url, params):
        if params.get("inqryDiv") == "3":
            return ok([{"dminsttCd": "1320000", "dminsttNm": "경찰청"}])
        if params.get("dminsttCd") == "1811862" and params["inqryBgnDt"].startswith("2005"):
            return ok([{"dminsttCd": "1811862", "dminsttNm": "부산진경찰서", "telNo": "051-000-0000"}])
        return ok([])

    s = FakeSession(handler)
    contacts = NaraClient("k", session=s).institution_contacts(
        [{"dminsttCd": "1811862", "dminsttBizno": "1108300902"}])
    assert contacts["1811862"]["telNo"] == "051-000-0000"


def test_institution_contacts_fallback_limit():
    s = FakeSession(lambda url, params: ok([]))
    rows = [{"dminsttCd": str(i), "dminsttBizno": str(i)} for i in range(3)]
    assert NaraClient("k", session=s).institution_contacts(rows, fallback_limit=1) == {}
    code_calls = {p["dminsttCd"] for _, p in s.calls if p.get("inqryDiv") == "1"}
    assert len(code_calls) == 1


# ---- 보안: 네트워크 오류 메시지에 인증키가 섞여 화면에 노출되면 안 된다 -----------------
def test_network_error_message_does_not_leak_service_key(monkeypatch):
    import requests as _requests
    monkeypatch.setattr("narajangter.api.time.sleep", lambda s: None)

    class BrokenSession:
        def get(self, url, params=None, timeout=None):
            raise _requests.ConnectionError(
                f"HTTPSConnectionPool(host='apis.data.go.kr'): Max retries exceeded with url: "
                f"/x?serviceKey={params['serviceKey']}&type=json")

    with pytest.raises(ApiError) as exc:
        NaraClient("SECRET+KEY==", session=BrokenSession())._get("https://apis.data.go.kr/x", {})
    msg = str(exc.value)
    assert "SECRET" not in msg and "serviceKey=" not in msg
    assert "연결하지 못했습니다" in msg


def test_parse_unknown_payload_does_not_echo_key_like_text():
    with pytest.raises(ApiError) as exc:
        _parse("<html>serviceKey=SECRET123</html>")
    assert "SECRET123" not in str(exc.value)


# ---- Codex 리뷰: 최신 차수 집계 (실측 2026-12-08: 차수마다 접수일이 다를 수 있고, 금액은 변경 후 총액) ----
def _dl(no, chg, rcpt, amt, fnl, name="책상 구매"):
    return {"dlvrReqNo": no, "dlvrReqChgOrd": chg, "dlvrReqRcptDate": rcpt, "dlvrReqAmt": amt,
            "fnlDlvrReqYn": fnl, "dlvrReqNm": name, "dminsttCd": "1"}


def test_fetch_delivery_completes_change_made_after_period():
    # 실제 사례 R26TB02474590: 00차(11/02, 71,135,000, N) → 01차(11/26, 32,480,000, Y)
    def handler(url, params):
        if params["inqryDiv"] == "2":
            assert params["dlvrReqNo"] == "A" and "inqryBgnDate" not in params
            return ok([_dl("A", "00", "2026-11-02", "71135000", "N"), _dl("A", "01", "2026-11-26", "32480000", "Y")])
        return ok([_dl("A", "00", "2026-11-02", "71135000", "N"), _dl("B", "00", "2026-11-03", "1000", "Y")])

    s = FakeSession(handler)
    client = NaraClient("k", session=s)
    rows = client.fetch_delivery_requests(date(2026, 11, 1), date(2026, 11, 10))
    assert sorted((r["dlvrReqNo"], r["dlvrReqChgOrd"]) for r in rows) == [("A", "00"), ("A", "01"), ("B", "00")]
    assert sum(1 for _, p in s.calls if p["inqryDiv"] == "2") == 1  # 최종(Y)인 B는 재조회 안 함
    assert client.unverified_changes == 0


def test_fetch_delivery_complete_limit_reports_unverified():
    def handler(url, params):
        if params["inqryDiv"] == "2":
            return ok([])
        return ok([_dl(str(i), "00", "2026-11-02", "1", "N") for i in range(3)])

    client = NaraClient("k", session=FakeSession(handler))
    client.fetch_delivery_requests(date(2026, 11, 1), date(2026, 11, 2), complete_limit=1)
    assert client.unverified_changes == 2


def test_select_by_name_keeps_whole_history_when_any_change_matches():
    from narajangter.api import select_by_name
    rows = [_dl("A", "00", "d", "1", "N", name="책상 구매"), _dl("A", "01", "d", "2", "Y", name="사무가구 구매(변경)"),
            _dl("B", "00", "d", "1", "Y", name="복사용지")]
    out = select_by_name(rows, "책상")
    assert [(r["dlvrReqNo"], r["dlvrReqChgOrd"]) for r in out] == [("A", "00"), ("A", "01")]


# ---- 계약정보서비스: 수요기관 담당부서·담당자 ----
def contract(code, name, tel="051-1", date_="2026-12-01", dept="회계과", **kw):
    return {"cntrctInsttCd": code, "cntrctInsttChrgDeptNm": dept, "cntrctInsttOfclNm": name,
            "cntrctInsttOfclTelNo": tel, "cntrctCnclsDate": date_, "cntrctNm": "계약", **kw}


def test_institution_staff_uses_own_contracts_only_and_7_day_windows():
    def handler(url, params):
        if "Thng" in url and params["inqryEndDate"] == "20261207":
            return ok([contract("6260000", "가", tel="***-****"),     # 가려진 전화 → 빈칸
                       contract("9999999", "남"),                        # 다른 계약기관 → 제외
                       contract("6260000", "", dept="")])                # 담당 정보 없음 → 제외
        if "Cnstwk" in url and params["inqryEndDate"] == "20261207":
            return ok([contract("6260000", "나", date_="2026-12-05", cntrctNm="", cnstwkNm="도로공사")])
        return ok([])

    s = FakeSession(handler)
    rows = NaraClient("k", session=s).institution_staff("6260000", weeks=2, today=date(2026, 12, 7))
    assert [(r["name"], r["tel"], r["cntrctNm"]) for r in rows] == [("나", "051-1", "도로공사"), ("가", "", "계약")]
    assert {(p["inqryBgnDate"], p["inqryEndDate"]) for _, p in s.calls} == {("20261201", "20261207"),
                                                                           ("20261124", "20261130")}
    assert all(p["insttDivCd"] == "1" and p["insttCd"] == "6260000" for _, p in s.calls)
    assert len(s.calls) == 2 * 3  # 2주 × 물품·공사·용역


def test_latest_staff_stops_at_first_week_and_prefers_phone():
    def handler(url, params):
        if "Thng" in url and params["inqryEndDate"] == "20261207":
            return ok([contract("1", "전화없음", tel="", date_="2026-12-06"), contract("1", "전화있음", date_="2026-12-02")])
        return ok([])

    s = FakeSession(handler)
    staff = NaraClient("k", session=s).latest_staff(["1", "2"], weeks=3, today=date(2026, 12, 7))
    assert staff["1"]["name"] == "전화있음" and staff["2"] == {}
    calls_for_1 = [p for _, p in s.calls if p["insttCd"] == "1"]
    assert len(calls_for_1) == 3  # 첫 주에 찾아서 멈춤
    assert len([p for _, p in s.calls if p["insttCd"] == "2"]) == 3 * 3  # 못 찾으면 3주 모두


def test_staff_summary_and_add_staff():
    from narajangter.api import add_staff, staff_summary
    rows = [{"dept": "A", "name": "가", "tel": "1", "date": "2026-12-05"},
            {"dept": "A", "name": "가", "tel": "1", "date": "2026-12-01"},
            {"dept": "B", "name": "나", "tel": "2", "date": "2026-11-30"}]
    summary = staff_summary(rows)
    assert [(x["name"], x["count"], x["date"]) for x in summary] == [("가", 2, "2026-12-05"), ("나", 1, "2026-11-30")]
    out = add_staff([{"dminsttCd": "1"}, {"dminsttCd": "2"}], {"1": rows[0], "2": {}})
    assert out[0]["_staffNm"] == "가" and out[0]["_staffDept"] == "A" and out[1]["_staffNm"] == ""
    assert add_staff([{"dminsttCd": "1"}], {"1": {"fax": "055-1"}})[0]["_staffFax"] == "055-1"


def test_fill_staff_only_touches_found_institutions():
    from narajangter.api import fill_staff
    rows = [{"dminsttCd": "1", "_staffNm": "기존"}, {"dminsttCd": "2"}, {"dminsttCd": "2", "x": 1}]
    out = fill_staff(rows, {"2": {"dept": "재무과", "name": "박", "tel": "055", "fax": "056", "date": "2026-11-20"}})
    assert out[0] == rows[0]  # 다른 기관의 기존 담당자는 지우지 않는다
    assert [r["_staffNm"] for r in out[1:]] == ["박", "박"] and out[2]["x"] == 1 and out[1]["_staffDate"] == "2026-11-20"


# ---- 업체·품목 조달실적 (특정품목조달내역) ----
import threading

import requests

from narajangter.api import (WILDCARD_FAILED, CallBudget, clean_number, item_params, latest_order_rows,
                             not_final_count, validate_procurement_input)


def prow(no, order, sno, amt="100", fnl="Y", **kw):
    return {"cntrctDlvrReqNo": no, "cntrctDlvrReqChgOrd": order, "prdctSno": sno, "prdctAmt": amt,
            "fnlCntrctDlvrReqChgOrdYn": fnl, **kw}


def test_procurement_input_validation_and_item_params():
    assert clean_number(" 123-45-67890 ") == "1234567890"
    assert validate_procurement_input("", "") != ""
    assert validate_procurement_input("12345", "") != ""
    assert validate_procurement_input("", "123") != ""
    assert validate_procurement_input("1234567890", "") == ""
    assert validate_procurement_input("", "56101703") == ""
    assert item_params("5610170301") == {"inqryPrdctDiv": "2", "dtilPrdctClsfcNo": "5610170301"}
    assert item_params("56101703") == {"inqryPrdctDiv": "1", "prdctClsfcNo": "56101703"}  # 8자리는 품명번호 칸


def test_procurement_bizno_only_uses_wildcard_and_28_day_windows():
    s = FakeSession(lambda url, p: ok([]))
    NaraClient("k", session=s).search_procurement(date(2026, 11, 1), date(2026, 12, 7), bizno="1234567890")
    assert len(s.calls) == 2  # 37일 → 28일 + 9일
    for _, p in s.calls:
        assert p["inqryPrdctDiv"] == "1" and p["prdctClsfcNoNm"] == "%" and p["bizRegNo"] == "1234567890"
        assert "dtilPrdctClsfcNo" not in p
    assert sorted((p["inqryBgnDate"], p["inqryEndDate"]) for _, p in s.calls) == [("20261101", "20261128"),
                                                                           ("20261129", "20261207")]


def test_procurement_and_sends_both_conditions_in_one_query():
    s = FakeSession(lambda url, p: ok([prow("A", "00", "1")]))
    rows = NaraClient("k", session=s).search_procurement(date(2026, 11, 1), date(2026, 11, 7),
                                                         bizno="1234567890", item_no="5610170301", mode="and")
    assert len(s.calls) == 1
    p = s.calls[0][1]
    assert p["bizRegNo"] == "1234567890" and p["dtilPrdctClsfcNo"] == "5610170301" and "prdctClsfcNoNm" not in p
    assert rows[0]["_검색조건"] == "업체·품목"


def test_procurement_or_unions_and_labels_rows():
    def handler(url, p):
        if p.get("bizRegNo"):
            return ok([prow("A", "00", "1"), prow("B", "00", "1")])
        return ok([prow("B", "00", "1"), prow("C", "00", "2")])

    s = FakeSession(handler)
    rows = NaraClient("k", session=s).search_procurement(date(2026, 11, 1), date(2026, 11, 7),
                                                         bizno="1234567890", item_no="5610170301", mode="or")
    assert sorted("bizRegNo" in p for _, p in s.calls) == [False, True]  # 업체 1번 + 품목 1번
    assert {r["cntrctDlvrReqNo"]: r["_검색조건"] for r in rows} == {"A": "업체", "B": "업체·품목", "C": "품목"}


def test_procurement_wildcard_failure_gives_guidance_not_fallback():
    s = FakeSession(lambda url, p: {"response": {"header": {"resultCode": "08", "resultMsg": "필수값 입력 에러"}}})
    with pytest.raises(ApiError, match="품목번호"):
        NaraClient("k", session=s).search_procurement(date(2026, 11, 1), date(2026, 11, 7), bizno="1234567890")
    assert len(s.calls) == 1  # 다른 방법으로 자동 재조회하지 않음
    assert WILDCARD_FAILED.startswith("업체 전체 품목 조회를 사용할 수 없습니다")


def test_latest_order_rows_drops_items_removed_in_later_order():
    # 실측 형태: 01차는 전체 품목을 다시 주고, 빠진 품목은 0원, 새 품목은 새 순번
    rows = [prow("A", "00", "2", "266000", "N"), prow("A", "00", "3", "35600", "N"), prow("A", "00", "4", "53200", "N"),
            prow("A", "01", "2", "0"), prow("A", "01", "3", "35600"), prow("A", "01", "4", "106400"),
            prow("A", "01", "5", "266200"),
            prow("B", "00", "1", "500", "N"), prow("B", "00", "2", "300", "N")]  # B: 기간 뒤 변경 (최신이 N)
    latest = latest_order_rows(rows)
    assert sum(int(r["prdctAmt"]) for r in latest if r["cntrctDlvrReqNo"] == "A") == 0 + 35600 + 106400 + 266200
    assert {r["cntrctDlvrReqChgOrd"] for r in latest if r["cntrctDlvrReqNo"] == "A"} == {"01"}
    # 품목이 통째로 빠진 경우: 순번별 마지막 행을 쓰면 옛 금액이 살아남음 → 차수 단위라 남지 않음
    gone = latest_order_rows([prow("C", "00", "1", "900", "N"), prow("C", "00", "2", "100", "N"), prow("C", "01", "2", "100")])
    assert [(r["prdctSno"], r["prdctAmt"]) for r in gone] == [("2", "100")]
    assert not_final_count(rows) == 1


def test_procurement_budget_counts_pages_of_later_windows():
    # 첫 기간은 1페이지, 뒤 기간은 페이지가 많음 → 첫 기간 추정으로는 못 막는 경우
    def handler(url, p):
        if p["inqryBgnDate"] == "20261101":
            return ok([prow("X", "00", "1")])
        return ok([prow(f"{p['inqryBgnDate']}-{p['pageNo']}-{i}", "00", "1") for i in range(100)], total=4_000)

    s = FakeSession(handler)
    budget = CallBudget(10)
    client = NaraClient("k", session=s, budget=budget)
    rows = client.search_procurement(date(2026, 11, 1), date(2027, 2, 20), item_no="5610170301")
    assert len(s.calls) == 10 and budget.used == 10
    assert client.budget_exhausted and len(rows) > 1


def test_budget_counts_retries_and_is_shared_by_parallel_requests(monkeypatch):
    monkeypatch.setattr("narajangter.api.time.sleep", lambda s: None)
    lock = threading.Lock()
    state = {"n": 0}

    class Flaky(FakeSession):
        def get(self, url, params=None, timeout=None):
            with lock:
                state["n"] += 1
                fail = state["n"] % 2 == 0  # 두 번에 한 번 네트워크 오류 → 재시도
            self.calls.append((url, dict(params)))
            if fail:
                raise requests.ConnectionError("boom")
            return FakeResponse(self.handler(url, params))

    s = Flaky(lambda url, p: ok([prow(p["inqryBgnDate"], "00", "1")], total=1_000))
    budget = CallBudget(25)
    client = NaraClient("k", session=s, budget=budget)
    client.search_procurement(date(2026, 1, 1), date(2026, 12, 31), item_no="5610170301")  # 14구간 × 여러 페이지
    assert len(s.calls) == 25 == budget.used  # 실패한 시도도 1회로 셈, 병렬이어도 넘지 않음
    assert client.budget_exhausted


def test_normalize_period_handles_incomplete_range():
    from narajangter.api import normalize_period
    a, b = date(2026, 11, 1), date(2026, 11, 30)
    assert normalize_period((a, b)) == (a, b)
    assert normalize_period((a,)) == (a, a)  # 시작일만 고른 상태로 조회
    assert normalize_period(a) == (a, a)
    assert normalize_period(()) is None and normalize_period(None) is None  # 기간을 지운 상태


def test_institution_contacts_marks_fallbacks_skipped_by_limit():
    # 사업자번호로는 아무도 못 찾음 → 코드 재검색은 1곳만, 나머지 2곳은 '시도 안 함'
    s = FakeSession(lambda url, p: ok([]))
    client = NaraClient("k", session=s)
    rows = [{"dminsttCd": c, "dminsttBizno": "1"} for c in ("A", "B", "C")]
    found = client.institution_contacts(rows, fallback_limit=1)
    assert found == {}
    assert client.skipped_contacts == {"B", "C"}


def test_bizno_targets_and_fill_contacts():
    from narajangter.api import bizno_targets, fill_contacts
    rows = [{"dminsttCd": "A", "cntrctDlvrReqDate": "20261201", "cntrctDlvrDivNm": "계약"},
            {"dminsttCd": "A", "cntrctDlvrReqDate": "2026-12-07", "cntrctDlvrDivNm": "납품요구"},
            {"dminsttCd": "B", "cntrctDlvrReqDate": ""}, {"dminsttCd": "", "cntrctDlvrReqDate": "20261201"}]
    assert bizno_targets(rows) == {"A": "20261207"}  # 납품요구 행의 날짜 우선, 날짜 없는 기관은 제외
    out = fill_contacts([{"dminsttCd": "A"}, {"dminsttCd": "B", "_dminsttTelNo": "기존"}],
                        {"A": {"telNo": "02-385-5600", "faxNo": "02-351-2209"}})
    assert out[0]["_dminsttTelNo"] == "02-385-5600" and out[0]["_dminsttFaxNo"] == "02-351-2209"
    assert out[1] == {"dminsttCd": "B", "_dminsttTelNo": "기존"}


def test_institution_biznos_uses_one_delivery_call_per_institution():
    data = {"Z1": [{"dminsttCd": "Z1", "dminsttBizno": "7618200362"}], "Z2": []}
    s = FakeSession(lambda url, p: ok(data[p["dminsttCd"]]))
    out = NaraClient("k", session=s).institution_biznos({"Z1": "20261207", "Z2": "20261201"})
    assert sorted(out.items()) == [("Z1", "7618200362"), ("Z2", "")]
    assert len(s.calls) == 2
    assert all(p["inqryBgnDate"] == p["inqryEndDate"] and "getDlvrReqInfoList" in u for u, p in s.calls)


def test_institution_biznos_failure_is_not_recorded_as_missing_and_respects_budget():
    from narajangter.api import CallBudget

    def handler(url, p):
        if p["dminsttCd"] == "ERR":
            return {"response": {"header": {"resultCode": "99", "resultMsg": "오류"}}}
        return ok([{"dminsttCd": p["dminsttCd"], "dminsttBizno": "1" * 10}] if p["dminsttCd"] == "Z1" else [])

    client = NaraClient("k", session=FakeSession(handler))
    out = client.institution_biznos({"Z1": "20261207", "Z2": "20261207", "ERR": "20261207"})
    assert out == {"Z1": "1111111111", "Z2": ""}  # Z2는 확정 '없음', ERR은 빠짐
    assert client.failed_biznos == {"ERR"} and not client.budget_exhausted

    budget = CallBudget(1)  # 조달실적과 같이 쓰는 예산이 1회만 남음
    s = FakeSession(handler)
    client = NaraClient("k", session=s, budget=budget)
    out = client.institution_biznos({"Z1": "20261207", "Z2": "20261207"})
    assert len(s.calls) == 1 and budget.used == 1 and len(out) == 1
    assert client.budget_exhausted and len(client.failed_biznos) == 1


# ---- 업체 기준 3년 조회: 구간 단위 규모 확인·이어 받기 ----
def _paged_handler(totals: dict[str, int], calls_by_window: dict | None = None):
    """구간 시작일 → 전체 건수. 페이지마다 고유한 물품 행을 돌려준다."""
    def handler(url, p):
        total = totals.get(p["inqryBgnDate"], 0)
        page, size = int(p["pageNo"]), int(p["numOfRows"])
        n = max(min(size, total - (page - 1) * size), 0)
        items = [prow(f"{p['inqryBgnDate']}-{p['inqryEndDate']}-{page}-{i}", "00", "1") for i in range(n)]
        return ok(items, total=total)
    return handler


def test_probe_then_continue_resumes_without_refetching_pages():
    from narajangter.api import CallBudget, collect_rows, estimate_calls
    s = FakeSession(_paged_handler({"20260101": 250, "20260129": 50}))
    client = NaraClient("k", session=s, budget=CallBudget(100))
    windows = client.procurement_windows(date(2026, 1, 1), date(2026, 2, 25), bizno="1234567890")
    assert len(windows) == 2
    client.run_windows(windows, full=False)  # 규모 확인: 구간마다 첫 페이지만
    assert len(s.calls) == 2 and estimate_calls(windows) == 2  # Σ max(ceil(total/100) − 받은 페이지, 0) = 2 + 0
    assert len(collect_rows(windows)) == 150  # 첫 페이지 데이터는 버리지 않는다
    client.run_windows(windows, full=True)
    assert len(s.calls) == 4 and estimate_calls(windows) == 0
    assert [p["pageNo"] for _, p in s.calls[2:]] == [2, 3]  # 1페이지는 다시 부르지 않는다
    assert len(collect_rows(windows)) == 300
    client.run_windows(windows, full=True)  # 다 받은 뒤 다시 실행해도 호출 없음
    assert len(s.calls) == 4


def test_budget_stops_mid_window_and_next_run_continues_from_next_page():
    from narajangter.api import CallBudget, collect_rows
    s = FakeSession(_paged_handler({"20260101": 500}))
    windows = NaraClient("k").procurement_windows(date(2026, 1, 1), date(2026, 1, 28), bizno="1234567890")
    first = NaraClient("k", session=s, budget=CallBudget(2))
    first.run_windows(windows, full=True)
    assert first.budget_exhausted and len(collect_rows(windows)) == 200 and not windows[0].done
    second = NaraClient("k", session=s, budget=CallBudget(10))
    second.run_windows(windows, full=True)
    assert [p["pageNo"] for _, p in s.calls] == [1, 2, 3, 4, 5]
    assert windows[0].done and len(collect_rows(windows)) == 500


def test_big_window_is_split_without_double_counting():
    from narajangter.api import collect_rows, estimate_calls, leaf_windows
    # 28일 구간이 5,001건 → 14일 2개로 나눔. 첫 14일도 5,001건 → 7일 2개로 더 나눔
    totals_by_range = {("20260101", "20260128"): 5_001, ("20260101", "20260114"): 5_001,
                       ("20260115", "20260128"): 300, ("20260101", "20260107"): 100, ("20260108", "20260114"): 200}

    def handler(url, p):
        total = totals_by_range[(p["inqryBgnDate"], p["inqryEndDate"])]
        page = int(p["pageNo"])
        n = max(min(100, total - (page - 1) * 100), 0)
        return ok([prow(f"{p['inqryBgnDate']}-{p['inqryEndDate']}-{page}-{i}", "00", "1") for i in range(n)], total=total)

    s = FakeSession(handler)
    client = NaraClient("k", session=s)
    windows = client.procurement_windows(date(2026, 1, 1), date(2026, 1, 28), bizno="1234567890")
    client.run_windows(windows, full=False)
    leaves = leaf_windows(windows)
    assert [(w.start.day, w.end.day) for w in sorted(leaves, key=lambda w: w.start)] == [(1, 7), (8, 14), (15, 28)]
    assert estimate_calls(windows) == 0 + 1 + 2  # 7일(100건)은 끝, 8~14일 200건 1쪽 더, 15~28일 300건 2쪽 더
    client.run_windows(windows, full=True)
    rows = collect_rows(windows)
    assert len(rows) == 600 and not any(r["cntrctDlvrReqNo"].startswith("20260101-20260128") for r in rows)
    assert not any(r["cntrctDlvrReqNo"].startswith("20260101-20260114") for r in rows)  # 부모 첫 페이지는 버림


def test_seven_day_window_over_page_cap_is_truncated_not_split(monkeypatch):
    from narajangter.api import leaf_windows
    monkeypatch.setattr("narajangter.api.MAX_PAGES", 2)
    s = FakeSession(_paged_handler({"20260101": 900}))
    client = NaraClient("k", session=s)
    windows = client.procurement_windows(date(2026, 1, 1), date(2026, 1, 7), bizno="1234567890")
    client.run_windows(windows, full=True)
    assert len(s.calls) == 2 and client.truncated and leaf_windows(windows)[0].truncated


def test_stop_callback_halts_before_next_page():
    s = FakeSession(_paged_handler({"20260101": 500}))
    client = NaraClient("k", session=s)
    windows = client.procurement_windows(date(2026, 1, 1), date(2026, 1, 28), bizno="1234567890")
    client.run_windows(windows, full=True, stop=lambda: len(windows[0].rows) >= 200)
    assert len(s.calls) == 2 and not windows[0].done


def test_daily_counter_is_checked_on_every_call_and_rolls_over(monkeypatch):
    from narajangter import api
    from narajangter.api import CallBudget, DailyCounter
    day = [date(2026, 12, 9)]
    monkeypatch.setattr(api, "_today_kst", lambda: day[0])
    daily = DailyCounter(3)
    s = FakeSession(_paged_handler({"20260101": 1_000}))
    client = NaraClient("k", session=s, budget=CallBudget(150, parent=daily))
    windows = client.procurement_windows(date(2026, 1, 1), date(2026, 1, 28), bizno="1234567890")
    client.run_windows(windows, full=True)  # 실행 중에도 호출마다 하루 한도를 검사
    assert len(s.calls) == 3 and daily.used == 3 and client.budget_exhausted
    assert "오늘 하루" in client.budget.exhausted_by and client.budget.remaining == 0
    day[0] = date(2026, 12, 10)  # 날짜가 바뀌면 0부터
    assert daily.remaining == 3 and daily.take() and daily.used == 1


def test_key_id_is_same_for_encoding_and_decoding_key_and_hides_key():
    from narajangter.api import key_id
    decoded = "abc+def/ghi=="
    encoded = "abc%2Bdef%2Fghi%3D%3D"
    assert key_id(decoded) == key_id(encoded) == key_id(f"  {decoded} ")
    assert key_id(decoded) != key_id("other") and decoded not in key_id(decoded) and len(key_id(decoded)) == 16


def test_row_quota_is_never_exceeded_in_parallel():
    from narajangter.api import RowQuota, leaf_windows
    totals = {}
    windows = NaraClient("k").procurement_windows(date(2024, 1, 1), date(2026, 12, 8), bizno="1234567890")
    for w in windows:
        totals[f"{w.start:%Y%m%d}"] = 1_000
    s = FakeSession(_paged_handler(totals))
    quota = RowQuota(2_550)
    client = NaraClient("k", session=s)
    client.run_windows(windows, full=True, quota=quota)
    stored = sum(len(w.rows) for w in leaf_windows(windows))
    assert stored <= 2_550 and quota.hit and quota.used == stored


def test_row_quota_drops_page_bigger_than_reserved_and_resumes_from_it():
    from narajangter.api import RowQuota
    s = FakeSession(_paged_handler({"20260101": 300}))
    windows = NaraClient("k").procurement_windows(date(2026, 1, 1), date(2026, 1, 28), bizno="1234567890")
    client = NaraClient("k", session=s)
    client.run_windows(windows, full=True, quota=RowQuota(150))
    assert len(windows[0].rows) == 100 and windows[0].next_page == 2  # 2쪽은 예약(100)이 안 돼 받지 않음
    client.run_windows(windows, full=True, quota=RowQuota(1_000, used=100))
    assert len(windows[0].rows) == 300 and windows[0].done


def test_snapshots_are_independent_so_other_queries_cannot_grow_this_one():
    from narajangter.api import RowQuota
    s = FakeSession(_paged_handler({"20260101": 300}))
    stored = NaraClient("k").procurement_windows(date(2026, 1, 1), date(2026, 1, 28), bizno="1234567890")
    a = [w.snapshot() for w in stored]  # 조회 A
    NaraClient("k", session=s).run_windows(a, full=True, quota=RowQuota(200))
    assert a[0].row_count() == 200
    b = [w.snapshot() for w in a]  # 조회 B가 A의 저장본을 이어 받음
    NaraClient("k", session=s).run_windows(b, full=True, quota=RowQuota(1_000, used=200))
    assert b[0].row_count() == 300 and b[0].done
    assert a[0].row_count() == 200 and not a[0].done  # A는 그대로 (상한 유지)
    assert b[0].rows is not a[0].rows and b[0].lock is not a[0].lock


def test_fit_rows_keeps_recent_windows_and_empties_overflow():
    from narajangter.api import fit_rows
    s = FakeSession(_paged_handler({"20260101": 300, "20260129": 300, "20260226": 300}))
    ws = NaraClient("k").procurement_windows(date(2026, 1, 1), date(2026, 3, 25), bizno="1234567890")
    NaraClient("k", session=s).run_windows(ws, full=True)  # 서로 다른 조회가 저장한 구간들을 합친 상황
    fitted = fit_rows(ws, 650)
    assert [w.row_count() for w in fitted] == [0, 300, 300]  # 가장 오래된 구간은 비워 처음부터
    assert sum(w.row_count() for w in fitted) <= 650 and fitted[0].total is None and fitted[0].next_page == 1
    assert fitted[1] is ws[1]


def test_merge_by_key_and_snapshot_do_not_change_stored_rows():
    from narajangter.api import SPECIFIC_KEYS, Window, merge_by_key
    stored = [{**prow("A", "00", "1"), "_검색조건": "업체"}]
    other = [{**prow("A", "00", "1"), "_검색조건": "품목"}]
    merged = merge_by_key(stored + other, SPECIFIC_KEYS)
    assert merged[0]["_검색조건"] == "업체·품목" and stored[0]["_검색조건"] == "업체"  # 입력 행은 그대로
    w = Window("업체", {}, date(2026, 1, 1), date(2026, 1, 28), rows=stored)
    snap = w.snapshot()
    snap.rows[0]["_검색조건"] = "바뀜"
    assert w.rows[0]["_검색조건"] == "업체"  # 행 딕셔너리도 복사


def test_store_replacement_prefers_newer_generation_then_more_progress():
    from narajangter.api import Window

    def win(gen, rows, done):
        return Window("업체", {}, date(2026, 1, 1), date(2026, 1, 28), total=200, generation=gen,
                      rows=[{"i": i} for i in range(rows)], done=done)

    old_full, refreshed_partial = win(1, 200, True), win(2, 100, False)
    assert refreshed_partial.newer_than(old_full)  # 새로 받은 최신 100행이 옛 200행을 이긴다
    assert not old_full.newer_than(refreshed_partial)  # 옛 200행이 최신 결과를 덮어쓰지 못한다
    same_done, same_partial = win(3, 200, True), win(3, 100, False)
    assert not same_partial.newer_than(same_done)  # 같은 세대: 부분 결과가 완료본을 덮어쓰지 못한다
    assert same_done.newer_than(same_partial)
    assert not win(0, 0, False).newer_than(old_full)  # 아직 받지 않은 구간은 저장본을 지우지 않는다


def test_generation_is_set_on_first_page_and_kept_by_continue():
    s = FakeSession(_paged_handler({"20260101": 300}))
    ws = NaraClient("k").procurement_windows(date(2026, 1, 1), date(2026, 1, 28), bizno="1234567890")
    client = NaraClient("k", session=s)
    client.run_windows(ws, full=False)
    gen = ws[0].generation
    assert gen > 0
    snap = ws[0].snapshot()
    client.run_windows([snap], full=True)  # 이어 받기: 같은 세대, 더 많이 받음
    assert snap.generation == gen and snap.newer_than(ws[0])
    fresh = ws[0].fresh()
    client.run_windows([fresh], full=False)  # 새로 받기: 더 새 세대
    assert fresh.generation > gen and fresh.newer_than(snap)
