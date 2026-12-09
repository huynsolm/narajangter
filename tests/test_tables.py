import io

import pandas as pd

from openpyxl import load_workbook

from narajangter.tables import bids_table, institutions_table, to_excel

# 조달청 참고문서의 응답 예시를 바탕으로 만든 샘플
BID = {
    "bidNtceNo": "R25BK00932003", "bidNtceOrd": "000", "bidNtceNm": "문성고등학교 비탈면공사 수의계약 안내공고",
    "ntceInsttNm": "광주광역시교육청 문성고등학교", "dminsttCd": "7380065", "dminsttNm": "광주광역시교육청 문성고등학교",
    "bidNtceDt": "2025-07-01 06:23:47", "presmptPrce": "46363636", "ntceInsttOfclNm": "이건구",
    "ntceInsttOfclTelNo": "062-670-7502", "bidNtceDtlUrl": "https://www.g2b.go.kr/link", "_업무구분": "공사",
}


def test_bids_table_korean_columns_and_money():
    df = bids_table([BID, {**BID, "bidNtceNo": "X", "bidNtceDt": "2025-07-02 00:00:00", "presmptPrce": ""}])
    assert list(df.columns)[:5] == ["공고일시", "업무구분", "공고번호", "차수", "공고명"]
    assert df.iloc[0]["공고번호"] == "X"  # 최신 공고가 위로
    assert df.iloc[1]["추정가격(원)"] == 46363636
    assert df.iloc[1]["담당자 전화"] == "062-670-7502"
    assert pd.isna(df.iloc[1]["배정예산(원)"])  # 응답에 없는 필드는 빈칸


def test_institutions_table_dedupes():
    rows = [{"dminsttCd": "1", "dminsttNm": "나", "telNo": "02-1"}, {"dminsttCd": "1", "dminsttNm": "나"},
            {"dminsttCd": "2", "dminsttNm": "가"}]
    df = institutions_table(rows)
    assert list(df["수요기관명"]) == ["가", "나"]


def test_to_excel_sheets_and_formats():
    df = bids_table([BID])
    data = to_excel({"발주목록": df, "수요기관정보": institutions_table([{"dminsttCd": "1", "dminsttNm": "가"}])})
    wb = load_workbook(io.BytesIO(data))
    assert wb.sheetnames == ["발주목록", "수요기관정보"]
    ws = wb["발주목록"]
    assert ws["A1"].value == "공고일시" and ws["A1"].font.bold
    headers = [c.value for c in ws[1]]
    money = ws.cell(row=2, column=headers.index("추정가격(원)") + 1)
    assert money.value == 46363636 and money.number_format == "#,##0"
    link = ws.cell(row=2, column=headers.index("상세보기") + 1)
    assert link.hyperlink.target == "https://www.g2b.go.kr/link"


def test_delivery_table_and_latest_change_only():
    from narajangter.tables import delivery_table, latest_change_only

    rows = [
        {"dlvrReqNo": "R1", "dlvrReqChgOrd": "00", "dlvrReqRcptDate": "2026-01-08", "dlvrReqNm": "책상",
         "dlvrReqAmt": "30018190", "dlvrReqQty": "6316.357", "corpNm": "가업체"},
        {"dlvrReqNo": "R1", "dlvrReqChgOrd": "01", "dlvrReqRcptDate": "2026-01-08", "dlvrReqNm": "책상",
         "dlvrReqAmt": "31000000", "dlvrReqQty": "6400", "corpNm": "가업체"},
        {"dlvrReqNo": "R2", "dlvrReqChgOrd": "00", "dlvrReqRcptDate": "2026-01-09", "dlvrReqNm": "의자",
         "dlvrReqAmt": "1000", "dlvrReqQty": "1", "corpNm": "나업체"},
    ]
    df = delivery_table(rows)
    assert list(df.columns)[:4] == ["납품요구접수일자", "납품요구번호", "변경차수", "납품요구건명"]
    assert df.iloc[0]["납품요구번호"] == "R2"  # 최신 접수일이 위로
    assert df["납품요구수량"].iloc[1] == 6316.357
    latest = latest_change_only(df)
    assert len(latest) == 2
    assert latest["납품요구금액(원)"].sum() == 31001000  # R1은 01차 금액만


def test_institutions_table_exact_match_first():
    rows = [{"dminsttCd": "1", "dminsttNm": "(사)대한노인회 부산광역시연합회"},
            {"dminsttCd": "2", "dminsttNm": "부산광역시 해운대구"},
            {"dminsttCd": "3", "dminsttNm": "부산광역시"},
            {"dminsttCd": "4", "dminsttNm": "가나 부산광역시"}]
    df = institutions_table(rows, keyword="부산광역시")
    assert list(df["수요기관코드"]) == ["3", "2", "1", "4"]


def test_latest_change_only_uses_completed_history_amount():
    from narajangter.tables import delivery_table, latest_change_only
    rows = [{"dlvrReqNo": "A", "dlvrReqChgOrd": "00", "dlvrReqRcptDate": "2026-11-02", "dlvrReqAmt": "71135000"},
            {"dlvrReqNo": "A", "dlvrReqChgOrd": "01", "dlvrReqRcptDate": "2026-11-26", "dlvrReqAmt": "32480000"},
            {"dlvrReqNo": "B", "dlvrReqChgOrd": "01", "dlvrReqRcptDate": "2026-11-03", "dlvrReqAmt": "0"}]
    latest = latest_change_only(delivery_table(rows))
    assert latest["납품요구금액(원)"].sum() == 32480000  # A는 01차 총액, B는 취소(0원)


def test_staff_table_and_delivery_staff_columns():
    from narajangter.tables import delivery_table, staff_table
    df = staff_table([{"dept": "A", "name": "가", "tel": "1", "count": 2, "date": "2026-12-01", "url": "https://x"},
                      {"dept": "B", "name": "나", "tel": "2", "count": 5, "date": "2026-12-05", "url": ""}])
    assert list(df["담당자"]) == ["나", "가"] and df["계약 건수"].iloc[0] == 5
    data = to_excel({"담당자": df})
    ws = load_workbook(io.BytesIO(data))["담당자"]
    col = [c.value for c in ws[1]].index("계약 상세") + 1
    assert ws.cell(row=3, column=col).hyperlink.target == "https://x"
    d = delivery_table([{"dlvrReqNo": "R1", "_staffDept": "행정실", "_staffNm": "가", "_staffTel": "051"}])
    assert d.iloc[0]["담당부서(최근 계약)"] == "행정실" and d.iloc[0]["담당자(최근 계약)"] == "가"


def test_procurement_table_columns_and_order():
    from narajangter.tables import procurement_table
    rows = [{"cntrctDlvrReqDate": "20261110", "cntrctDlvrReqNo": "A", "cntrctDlvrReqChgOrd": "00", "prdctSno": "10",
             "prdctAmt": "844000", "prdctQty": "4", "bizno": "1321087958", "_검색조건": "업체"},
            {"cntrctDlvrReqDate": "20261110", "cntrctDlvrReqNo": "A", "cntrctDlvrReqChgOrd": "00", "prdctSno": "2",
             "prdctAmt": "100", "prdctQty": "1", "bizno": "1321087958", "_검색조건": "업체"},
            {"cntrctDlvrReqDate": "20261201", "cntrctDlvrReqNo": "B", "cntrctDlvrReqChgOrd": "00", "prdctSno": "1",
             "prdctAmt": "5", "prdctQty": "1", "bizno": "1", "_검색조건": "품목"}]
    df = procurement_table(rows)
    assert list(df["계약납품요구번호"]) == ["B", "A", "A"]
    assert list(df["물품순번"]) == ["1", "2", "10"]  # 순번은 숫자 순
    assert df["금액(원)"].sum() == 844105 and df.iloc[0]["검색조건"] == "품목"
    ws = load_workbook(io.BytesIO(to_excel({"조달실적": df})))["조달실적"]
    headers = [c.value for c in ws[1]]
    assert ws.cell(row=2, column=headers.index("업체사업자등록번호") + 1).value == "1"  # 번호는 문자열 유지


def test_procurement_summary_groups_items_per_request_and_detail():
    from narajangter.tables import procurement_items, procurement_summary, procurement_table
    base = {"cntrctDlvrReqDate": "20260709", "cntrctDlvrReqNo": "R1", "cntrctDlvrReqChgOrd": "01",
            "cntrctDlvrReqNm": "관급자재 구입", "dminsttNm": "경상남도 남해군", "dminsttCd": "C1",
            "_staffDept": "재무과", "_staffNm": "박성민", "_staffTel": "055", "_staffFax": "056",
            "_staffDate": "2026-11-20", "corpNm": "삼명테크"}
    rows = [{**base, "prdctSno": str(i), "prdctClsfcNoNm": "난방용전열관", "prdctAmt": "100", "prdctQty": str(i),
             "_검색조건": "업체·품목"} for i in range(1, 9)]
    rows += [{**base, "cntrctDlvrReqNo": "R2", "prdctSno": "1", "prdctClsfcNoNm": "책상", "prdctAmt": "5",
              "_검색조건": "업체"},
             {**base, "cntrctDlvrReqNo": "R2", "prdctSno": "2", "prdctClsfcNoNm": "의자", "prdctAmt": "7",
              "_검색조건": "품목"}]
    items = procurement_table(rows)
    summary = procurement_summary(items)
    assert list(summary["계약납품요구번호"]) == ["R1", "R2"]
    r1 = summary.iloc[0]
    assert r1["대표품명"] == "난방용전열관 외 7건" and r1["물품 수"] == 8 and r1["금액(원)"] == 800
    assert r1["총 수량"] == 36  # 1+2+…+8
    assert (r1["담당부서"], r1["담당자"], r1["담당자 전화"], r1["담당자 팩스"]) == ("재무과", "박성민", "055", "056")
    assert r1["담당자 확인 계약일"] == "2026-11-20"  # 요약에서 확인 계약일이 빠지지 않는다
    assert summary.iloc[1]["검색조건"] == "업체·품목" and summary.iloc[1]["대표품명"] == "책상 외 1건"
    detail = procurement_items(items, "R1", "01")
    assert len(detail) == 8 and list(detail["물품순번"]) == [str(i) for i in range(1, 9)]
    assert "수요기관" not in detail.columns
    assert procurement_summary(procurement_table([])).empty


def test_md_text_escapes_markdown_so_values_do_not_become_headings():
    from narajangter.tables import md_text
    assert md_text("") == "—" and md_text(None) == "—"
    assert md_text("-") == "\\-"  # 단독 '-'가 앞 줄을 큰 제목으로 만들지 않게
    assert md_text("02-385-5600") == "02\\-385\\-5600"
    assert md_text("*이정우*") == "\\*이정우\\*"


def test_summary_fills_empty_staff_numbers_with_institution_main_number():
    from narajangter.tables import procurement_summary, procurement_table, with_main_number
    base = {"cntrctDlvrReqDate": "20261207", "cntrctDlvrReqChgOrd": "00", "prdctSno": "1", "prdctAmt": "1",
            "dminsttCd": "Z038965", "_staffNm": "이정우"}
    rows = [{**base, "cntrctDlvrReqNo": "R1", "_dminsttTelNo": "02-385-5600", "_dminsttFaxNo": "02-351-2209"},
            {**base, "cntrctDlvrReqNo": "R2", "_staffTel": "055-1", "_dminsttTelNo": "02-385-5600"},
            {**base, "cntrctDlvrReqNo": "R3"}]
    summary = procurement_summary(procurement_table(rows)).set_index("계약납품요구번호")
    assert summary.loc["R1", "담당자 전화"] == "02-385-5600 (기관 대표번호)"
    assert summary.loc["R1", "담당자 팩스"] == "02-351-2209 (기관 대표번호)"
    assert summary.loc["R2", "담당자 전화"] == "055-1"  # 담당자 번호가 있으면 그대로
    assert summary.loc["R3", "담당자 전화"] == "" and summary.loc["R3", "담당자 팩스"] == ""
    assert summary.loc["R1", "수요기관 대표전화"] == "02-385-5600"  # 대표번호 열은 그대로 유지
    assert with_main_number("02-1 (기관 대표번호)", "02-1") == "02-1 (기관 대표번호)"  # 두 번 붙지 않음
