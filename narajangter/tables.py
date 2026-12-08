"""API 결과(영문 필드)를 보기 좋은 한글 표로 바꾸고 엑셀 파일로 만든다."""

from __future__ import annotations

import io

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

# 수요기관 정보: 화면/엑셀에 보여줄 열 (영문 필드 → 한글 이름), 순서대로
INSTITUTION_COLUMNS = {
    "dminsttNm": "수요기관명",
    "dminsttCd": "수요기관코드",
    "telNo": "전화번호",
    "faxNo": "팩스번호",
    "ofclFaxNo": "담당자팩스번호",
    "zip": "우편번호",
    "adrs": "주소",
    "dtlAdrs": "상세주소",
    "hmpgAdrs": "홈페이지",
    "rgnNm": "지역",
    "insttTyCdLrgclsfcNm": "기관유형(대)",
    "insttTyCdMidclsfcNm": "기관유형(중)",
    "insttTyCdSmlclsfcNm": "기관유형(소)",
    "jrsdctnDivNm": "소관구분",
    "toplvlInsttNm": "최상위기관",
    "bizno": "사업자등록번호",
    "dminsttAbrvtNm": "약어명",
    "rgstDt": "등록일시",
    "chgDt": "변경일시",
}

# 입찰공고(발주): 화면/엑셀에 보여줄 열
BID_COLUMNS = {
    "bidNtceDt": "공고일시",
    "_업무구분": "업무구분",
    "bidNtceNo": "공고번호",
    "bidNtceOrd": "차수",
    "bidNtceNm": "공고명",
    "dminsttNm": "수요기관",
    "ntceInsttNm": "공고기관",
    "presmptPrce": "추정가격(원)",
    "asignBdgtAmt": "배정예산(원)",
    "cntrctCnclsMthdNm": "계약방법",
    "sucsfbidMthdNm": "낙찰방법",
    "bidClseDt": "입찰마감일시",
    "opengDt": "개찰일시",
    "ntceInsttOfclNm": "담당자",
    "ntceInsttOfclTelNo": "담당자 전화",
    "ntceInsttOfclEmailAdrs": "담당자 이메일",
    "dminsttOfclEmailAdrs": "수요기관 담당자 이메일",
    "ntceKindNm": "공고종류",
    "dminsttCd": "수요기관코드",
    "bidNtceDtlUrl": "상세보기",
}

MONEY_COLUMNS = {"추정가격(원)", "배정예산(원)"}
URL_COLUMNS = {"상세보기", "홈페이지"}


def to_table(rows: list[dict], columns: dict[str, str]) -> pd.DataFrame:
    """정해진 열만 골라 한글 이름으로 바꾼 표를 만든다. 없는 필드는 빈칸."""
    df = pd.DataFrame(rows)
    for field in columns:
        if field not in df.columns:
            df[field] = ""
    df = df[list(columns)].rename(columns=columns).fillna("")
    for col in MONEY_COLUMNS & set(df.columns):
        df[col] = pd.to_numeric(df[col].astype(str).str.replace(",", ""), errors="coerce")
    return df


def institutions_table(rows: list[dict]) -> pd.DataFrame:
    df = to_table(rows, INSTITUTION_COLUMNS)
    if not df.empty:
        df = df.drop_duplicates(subset=["수요기관코드"]).sort_values("수요기관명").reset_index(drop=True)
    return df


def bids_table(rows: list[dict]) -> pd.DataFrame:
    df = to_table(rows, BID_COLUMNS)
    if not df.empty:
        df = df.sort_values("공고일시", ascending=False).reset_index(drop=True)
    return df


def to_excel(sheets: dict[str, pd.DataFrame]) -> bytes:
    """여러 표를 시트별로 담은 엑셀(.xlsx) 파일 내용을 돌려준다."""
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        for name, df in sheets.items():
            df.to_excel(writer, sheet_name=name[:31], index=False)
            ws = writer.sheets[name[:31]]
            _style_sheet(ws, df)
    return buf.getvalue()


def _style_sheet(ws, df: pd.DataFrame) -> None:
    header_fill = PatternFill("solid", fgColor="DDEBF7")
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.freeze_panes = "A2"
    if ws.max_row > 1:
        ws.auto_filter.ref = ws.dimensions

    for idx, col in enumerate(df.columns, start=1):
        letter = get_column_letter(idx)
        values = [str(col)] + [str(v) for v in df[col].head(200).tolist()]
        width = max(len(v.encode("utf-8")) * 0.7 for v in values) + 2  # 한글 폭 보정
        ws.column_dimensions[letter].width = min(max(width, 8), 60)
        if col in MONEY_COLUMNS:
            for cell in ws[letter][1:]:
                cell.number_format = "#,##0"
        if col in URL_COLUMNS:
            for cell in ws[letter][1:]:
                if isinstance(cell.value, str) and cell.value.startswith("http"):
                    cell.hyperlink = cell.value
                    cell.style = "Hyperlink"
