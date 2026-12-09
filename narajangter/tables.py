"""API 결과(영문 필드)를 보기 좋은 한글 표로 바꾸고 엑셀 파일로 만든다."""

from __future__ import annotations

import io
import re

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

# 납품요구(나라장터쇼핑몰): 화면/엑셀에 보여줄 열
DELIVERY_COLUMNS = {
    "dlvrReqRcptDate": "납품요구접수일자",
    "dlvrReqNo": "납품요구번호",
    "dlvrReqChgOrd": "변경차수",
    "dlvrReqNm": "납품요구건명",
    "dminsttNm": "수요기관",
    "_dminsttTelNo": "수요기관 전화",
    "_dminsttFaxNo": "수요기관 팩스",
    "_dminsttAdrs": "수요기관 주소",
    "_staffDept": "담당부서(최근 계약)",
    "_staffNm": "담당자(최근 계약)",
    "_staffTel": "담당자 전화(최근 계약)",
    "_staffDate": "담당자 확인 계약일",
    "dminsttRgnNm": "수요기관지역",
    "dmndInsttDivNm": "수요기관구분",
    "corpNm": "업체명",
    "corpBizno": "업체사업자등록번호",
    "corpEntrprsDivNm": "업체기업구분",
    "rprsntPrdctClsfcNoNm": "대표품명",
    "rprsntDtilPrdctClsfcNoNm": "대표세부품명",
    "dlvrReqQty": "납품요구수량",
    "dlvrReqAmt": "납품요구금액(원)",
    "maxDlvrTmlmtDate": "최대납품기한",
    "cntrctCnclsStleNm": "계약체결형태",
    "masYn": "다수공급자계약",
    "exclcProdctYn": "우수제품",
    "fnlDlvrReqYn": "최종납품요구",
    "cntrctNo": "계약번호",
    "dminsttCd": "수요기관코드",
    "dminsttBizno": "수요기관사업자등록번호",
}

# 업체·품목 조달실적 (특정품목조달내역): 1행 = 계약·납품요구의 물품 1개
PROCUREMENT_COLUMNS = {
    "cntrctDlvrReqDate": "계약납품요구일자",
    "cntrctDlvrReqNo": "계약납품요구번호",
    "cntrctDlvrReqChgOrd": "변경차수",
    "prdctSno": "물품순번",
    "cntrctDlvrReqNm": "계약명",
    "_검색조건": "검색조건",
    "prcrmntDivNm": "조달구분",
    "cntrctDivNm": "계약구분",
    "cntrctDlvrDivNm": "계약납품구분",
    "dminsttNm": "수요기관",
    "_staffDept": "담당부서",
    "_staffNm": "담당자",
    "_staffTel": "담당자 전화",
    "_staffFax": "담당자 팩스",
    "_staffDate": "담당자 확인 계약일",
    "_dminsttTelNo": "수요기관 대표전화",
    "_dminsttFaxNo": "수요기관 대표팩스",
    "dminsttRgnNm": "수요기관지역",
    "dmndInsttDivNm": "수요기관구분",
    "corpNm": "업체명",
    "bizno": "업체사업자등록번호",
    "corpEntrprsDivNmNm": "업체기업구분",
    "prdctClsfcNoNm": "품명",
    "dtilPrdctClsfcNoNm": "세부품명",
    "dtilPrdctClsfcNo": "세부품명번호",
    "prdctIdntNoNm": "물품규격명",
    "prdctUprc": "단가(원)",
    "prdctQty": "수량",
    "prdctUnit": "단위",
    "prdctAmt": "금액(원)",
    "incdecQty": "증감수량",
    "incdecAmt": "증감금액(원)",
    "fnlCntrctDlvrReqChgOrdYn": "최종변경차수",
    "masYn": "다수공급자계약",
    "exclcProdctYn": "우수제품",
    "cntrctMthdNm": "계약방법",
    "dlvrTmlmtDate": "납품기한",
    "dminsttCd": "수요기관코드",
    "prdctIdntNo": "물품식별번호",
}

# 수요기관 담당자 (계약정보서비스: 기관이 직접 맺은 계약의 계약 담당자)
STAFF_COLUMNS = {
    "dept": "담당부서",
    "name": "담당자",
    "tel": "담당자 전화",
    "fax": "담당자 팩스",
    "count": "계약 건수",
    "date": "최근 계약일",
    "kind": "최근 계약 업무",
    "cntrctNm": "최근 계약명",
    "url": "계약 상세",
}

MONEY_COLUMNS = {"추정가격(원)", "배정예산(원)", "납품요구금액(원)", "단가(원)", "금액(원)", "증감금액(원)"}
NUMBER_COLUMNS = {"납품요구수량", "계약 건수", "수량", "증감수량", "물품 수", "총 수량"}
URL_COLUMNS = {"상세보기", "홈페이지", "계약 상세"}


def to_table(rows: list[dict], columns: dict[str, str]) -> pd.DataFrame:
    """정해진 열만 골라 한글 이름으로 바꾼 표를 만든다. 없는 필드는 빈칸."""
    df = pd.DataFrame(rows)
    for field in columns:
        if field not in df.columns:
            df[field] = ""
    df = df[list(columns)].rename(columns=columns).fillna("")
    for col in MONEY_COLUMNS & set(df.columns):
        df[col] = pd.to_numeric(df[col].astype(str).str.replace(",", ""), errors="coerce")
    for col in NUMBER_COLUMNS & set(df.columns):
        df[col] = pd.to_numeric(df[col].astype(str).str.replace(",", ""), errors="coerce")
    return df


def institutions_table(rows: list[dict], keyword: str = "") -> pd.DataFrame:
    """수요기관 표. keyword를 주면 이름이 정확히 같은 기관 → 그 이름으로 시작하는 기관 → 나머지 순."""
    df = to_table(rows, INSTITUTION_COLUMNS)
    if df.empty:
        return df
    df = df.drop_duplicates(subset=["수요기관코드"])
    key = keyword.replace(" ", "")
    names = df["수요기관명"].astype(str).str.replace(" ", "")
    rank = (names != key).astype(int) + (~names.str.startswith(key)).astype(int) if key else 0
    return (df.assign(_rank=rank).sort_values(["_rank", "수요기관명"])
            .drop(columns="_rank").reset_index(drop=True))


def bids_table(rows: list[dict]) -> pd.DataFrame:
    df = to_table(rows, BID_COLUMNS)
    if not df.empty:
        df = df.sort_values("공고일시", ascending=False).reset_index(drop=True)
    return df


def delivery_table(rows: list[dict]) -> pd.DataFrame:
    df = to_table(rows, DELIVERY_COLUMNS)
    if not df.empty:
        df = df.sort_values(["납품요구접수일자", "납품요구번호", "변경차수"],
                            ascending=[False, True, True]).reset_index(drop=True)
    return df


def latest_change_only(df: pd.DataFrame) -> pd.DataFrame:
    """납품요구번호마다 가장 큰 변경차수 행만 남긴다 (금액 합계를 중복 없이 내기 위해)."""
    if df.empty:
        return df
    return (df.sort_values("변경차수").drop_duplicates("납품요구번호", keep="last")
            .sort_values("납품요구접수일자", ascending=False).reset_index(drop=True))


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


def staff_table(summary: list[dict]) -> pd.DataFrame:
    """담당자 요약(staff_summary 결과) → 표. 최근 계약일 → 계약 건수 순."""
    df = to_table(summary, STAFF_COLUMNS)
    if df.empty:
        return df
    return df.sort_values(["최근 계약일", "계약 건수"], ascending=False).reset_index(drop=True)


def procurement_table(rows: list[dict]) -> pd.DataFrame:
    """업체·품목 조달실적 표. 최신 일자 → 번호 → 차수 → 물품순번 순."""
    df = to_table(rows, PROCUREMENT_COLUMNS)
    if df.empty:
        return df
    order = pd.to_numeric(df["물품순번"], errors="coerce")
    return (df.assign(_sno=order)
            .sort_values(["계약납품요구일자", "계약납품요구번호", "변경차수", "_sno"],
                         ascending=[False, True, True, True])
            .drop(columns="_sno").reset_index(drop=True))


# 건별 요약표에서 보여줄 열 (같은 번호·차수 안에서는 값이 같은 열)
_SUMMARY_FIRST = ["계약명", "조달구분", "계약구분", "계약납품구분", "수요기관", "담당부서", "담당자", "담당자 전화",
                  "담당자 팩스", "담당자 확인 계약일", "수요기관 대표전화", "수요기관 대표팩스", "수요기관지역", "수요기관구분", "업체명", "업체사업자등록번호", "최종변경차수",
                  "계약방법", "납품기한", "수요기관코드"]
# 클릭했을 때 보여줄 요청물품목록 열
ITEM_DETAIL_COLUMNS = ["물품순번", "품명", "세부품명", "세부품명번호", "물품식별번호", "물품규격명",
                       "단가(원)", "수량", "단위", "금액(원)", "증감수량", "증감금액(원)", "검색조건"]


def procurement_summary(items: pd.DataFrame) -> pd.DataFrame:
    """물품 행(procurement_table 결과) → 계약·납품요구(번호·차수) 1건당 1행.

    대표품명은 '첫 물품 품명 외 N건', 금액은 그 차수 물품 금액의 합이다.
    """
    keys = ["계약납품요구일자", "계약납품요구번호", "변경차수"]
    if items.empty:
        return pd.DataFrame(columns=keys + ["대표품명", "물품 수", "총 수량", "금액(원)", "검색조건"] + _SUMMARY_FIRST)
    first = {c: (c, "first") for c in _SUMMARY_FIRST if c in items.columns}
    df = (items.groupby(keys, sort=False, dropna=False)
          .agg(_품명=("품명", "first"), **{"물품 수": ("물품순번", "count"), "총 수량": ("수량", "sum"), "금액(원)": ("금액(원)", "sum")},
               검색조건=("검색조건", lambda s: "·".join(dict.fromkeys(x for v in s for x in str(v).split("·") if x))),
               **first)
          .reset_index())
    extra = df["물품 수"] - 1
    df.insert(4, "대표품명", df["_품명"].astype(str) + extra.map(lambda n: f" 외 {n}건" if n else ""))
    df = df.drop(columns="_품명")
    # 담당자 번호가 비어 있으면 수요기관 대표번호로 채운다 (상세 카드와 같은 표시)
    for staff_col, main_col in (("담당자 전화", "수요기관 대표전화"), ("담당자 팩스", "수요기관 대표팩스")):
        if staff_col in df.columns and main_col in df.columns:
            df[staff_col] = [with_main_number(s, m) for s, m in zip(df[staff_col], df[main_col])]
    cols = keys + ["계약명", "대표품명", "물품 수", "총 수량", "금액(원)", "검색조건"] + [c for c in _SUMMARY_FIRST if c != "계약명"]
    return df[[c for c in cols if c in df.columns]].reset_index(drop=True)


MAIN_NUMBER_MARK = " (기관 대표번호)"


def with_main_number(staff: str, main: str) -> str:
    """담당자 번호가 없으면 기관 대표번호에 표시를 붙여 쓴다. 둘 다 없으면 빈칸."""
    staff, main = str(staff or "").strip(), str(main or "").strip()
    return staff or (main + MAIN_NUMBER_MARK if main else "")


def procurement_items(items: pd.DataFrame, number: str, order: str) -> pd.DataFrame:
    """한 건(번호·차수)의 요청물품목록."""
    one = items[(items["계약납품요구번호"] == number) & (items["변경차수"] == order)]
    return one[[c for c in ITEM_DETAIL_COLUMNS if c in one.columns]].reset_index(drop=True)


def md_text(value) -> str:
    """API 값을 마크다운에 그대로 넣으면 '-' 한 줄이 큰 제목이 되는 등 모양이 깨진다 → 특수문자를 이스케이프."""
    text = str(value or "").strip()
    if not text:
        return "—"
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|<>~])", r"\\\1", text)
