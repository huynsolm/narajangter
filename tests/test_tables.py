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
