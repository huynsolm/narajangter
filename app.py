"""나라장터 수요기관 · 발주 조회 웹앱 (Streamlit)

실행:  streamlit run app.py
"""

from __future__ import annotations

import hmac
import os
from datetime import date, timedelta

import pandas as pd
import streamlit as st

from narajangter.api import BID_OPERATIONS, MAX_BID_DAYS, ApiError, NaraClient, split_periods
from narajangter.tables import bids_table, institutions_table, to_excel

st.set_page_config(page_title="나라장터 수요기관 조회", page_icon="🏛️", layout="wide")

MAX_PERIOD_DAYS = 180


# ------------------------------------------------------------------ 설정값
def setting(name: str) -> str:
    """Streamlit secrets → 환경변수 순서로 설정값을 읽는다."""
    try:
        value = st.secrets.get(name, "")
    except Exception:  # secrets.toml 파일이 없을 때
        value = ""
    return str(value or os.environ.get(name, "")).strip()


def check_password() -> bool:
    """APP_PASSWORD를 설정했으면 접속 비밀번호를 묻는다 (링크를 아는 누구나 쓰는 것 방지)."""
    password = setting("APP_PASSWORD")
    if not password or st.session_state.get("authed"):
        return True
    st.title("🏛️ 나라장터 수요기관 조회")
    entered = st.text_input("접속 비밀번호", type="password")
    if entered:
        # bytes로 비교: str끼리 비교하면 한글 비밀번호에서 TypeError가 난다
        if hmac.compare_digest(entered.encode("utf-8"), password.encode("utf-8")):
            st.session_state["authed"] = True
            st.rerun()
        st.error("비밀번호가 맞지 않습니다.")
    return False


def get_service_key() -> str:
    key = setting("SERVICE_KEY")
    if key:
        return key
    with st.sidebar:
        st.warning("인증키가 설정되지 않았습니다.")
        return st.text_input("공공데이터포털 인증키 (Decoding)", type="password",
                             help="README의 '1단계'를 참고해 발급받으세요. 여기 입력한 키는 저장되지 않습니다.")


# ------------------------------------------------------------------ API 호출 (1시간 캐시: 같은 조회는 호출 횟수 절약)
@st.cache_data(ttl=3600, show_spinner=False)
def fetch_institutions(key: str, name: str, code: str) -> pd.DataFrame:
    return institutions_table(NaraClient(key).search_institutions(name=name, code=code))


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_bids(key: str, start: date, end: date, kinds: tuple[str, ...], name: str, code: str,
               keyword: str) -> pd.DataFrame:
    rows = NaraClient(key).search_bids(start, end, list(kinds), dminstt_name=name,
                                       dminstt_code=code, keyword=keyword)
    return bids_table(rows)


def contacts_table(bids: pd.DataFrame) -> pd.DataFrame:
    """발주 목록에서 기관별 담당자 연락처만 모은 표."""
    cols = ["수요기관", "공고기관", "담당자", "담당자 전화", "담당자 이메일", "수요기관 담당자 이메일"]
    if bids.empty:
        return pd.DataFrame(columns=cols + ["공고 건수", "최근 공고일시"])
    grouped = (bids.groupby(cols, dropna=False)
               .agg(**{"공고 건수": ("공고번호", "count"), "최근 공고일시": ("공고일시", "max")})
               .reset_index()
               .sort_values(["수요기관", "최근 공고일시"], ascending=[True, False]))
    return grouped


# ------------------------------------------------------------------ 화면
def institution_tab(key: str) -> None:
    st.subheader("수요기관 찾기")
    st.caption("기관명 일부만 입력해도 됩니다. 예) 서울특별시, 교육청, 한국전력")
    with st.form("inst_form"):
        c1, c2 = st.columns([3, 1])
        name = c1.text_input("수요기관명")
        code = c2.text_input("수요기관코드 (선택)")
        submitted = st.form_submit_button("🔍 조회", type="primary")
    if submitted:
        if not (name.strip() or code.strip()):
            st.warning("수요기관명 또는 코드를 입력하세요.")
        else:
            with st.spinner("수요기관 정보를 가져오는 중…"):
                try:
                    st.session_state["inst_df"] = fetch_institutions(key, name.strip(), code.strip())
                except ApiError as e:
                    st.error(str(e))

    df: pd.DataFrame | None = st.session_state.get("inst_df")
    if df is None:
        return
    if df.empty:
        st.info("검색 결과가 없습니다. 기관명을 더 짧게 입력해 보세요.")
        return

    st.write(f"**{len(df):,}개 기관**  ·  행을 클릭해 선택하면 '발주 조회' 탭에 자동으로 채워집니다.")
    event = st.dataframe(
        df, use_container_width=True, hide_index=True, on_select="rerun", selection_mode="single-row",
        column_config={"홈페이지": st.column_config.LinkColumn("홈페이지")},
    )
    rows = event.selection.rows if event and event.selection else []
    if rows:
        picked = df.iloc[rows[0]]
        st.session_state["picked_inst"] = picked.to_dict()
        st.success(f"선택됨: **{picked['수요기관명']}** ({picked['수요기관코드']}) → '📋 발주 조회' 탭으로 이동하세요.")

    st.download_button("📥 엑셀 다운로드", to_excel({"수요기관정보": df}),
                       file_name="수요기관정보.xlsx", type="primary")


def bids_tab(key: str) -> None:
    st.subheader("발주(입찰공고) 조회")
    picked = st.session_state.get("picked_inst") or {}
    if picked:
        st.info(f"'수요기관 찾기'에서 선택한 기관: **{picked.get('수요기관명')}**")

    today = date.today()
    with st.form("bid_form"):
        c1, c2 = st.columns([3, 1])
        name = c1.text_input("수요기관명 (일부 입력 가능)", value=picked.get("수요기관명", ""))
        code = c2.text_input("수요기관코드 (선택)", value=picked.get("수요기관코드", ""),
                             help="코드를 넣으면 이름이 비슷한 다른 기관이 섞이지 않습니다.")
        c3, c4, c5 = st.columns([2, 2, 2])
        period = c3.date_input("공고게시 기간", value=(today - timedelta(days=30), today),
                               max_value=today, format="YYYY-MM-DD")
        kinds = c4.multiselect("업무구분", list(BID_OPERATIONS), default=["물품", "공사", "용역"])
        keyword = c5.text_input("공고명 키워드 (선택)")
        submitted = st.form_submit_button("🔍 조회", type="primary")

    if submitted:
        start, end = (period if isinstance(period, tuple) and len(period) == 2 else (period, period))
        if not (name.strip() or code.strip()):
            st.warning("수요기관명 또는 코드를 입력하세요.")
        elif not kinds:
            st.warning("업무구분을 하나 이상 고르세요.")
        elif (end - start).days + 1 > MAX_PERIOD_DAYS:
            st.warning(f"기간은 최대 {MAX_PERIOD_DAYS}일까지 조회할 수 있습니다.")
        else:
            calls = len(split_periods(start, end, MAX_BID_DAYS)) * len(kinds)
            with st.spinner(f"입찰공고를 가져오는 중… (API를 약 {calls}번 이상 호출합니다)"):
                try:
                    st.session_state["bid_df"] = fetch_bids(key, start, end, tuple(kinds),
                                                            name.strip(), code.strip(), keyword.strip())
                    st.session_state["bid_label"] = f"{name or code}_{start:%Y%m%d}-{end:%Y%m%d}"
                except ApiError as e:
                    st.error(str(e))

    df: pd.DataFrame | None = st.session_state.get("bid_df")
    if df is None:
        return
    if df.empty:
        st.info("해당 기간에 공고가 없습니다. 기간을 늘리거나 업무구분을 추가해 보세요.")
        return

    m1, m2, m3 = st.columns(3)
    m1.metric("공고 건수", f"{len(df):,}건")
    m2.metric("추정가격 합계", f"{df['추정가격(원)'].sum():,.0f}원")
    m3.metric("수요기관 수", f"{df['수요기관'].nunique():,}곳")

    contacts = contacts_table(df)
    t1, t2 = st.tabs(["공고 목록", "담당자 연락처"])
    with t1:
        st.dataframe(df, use_container_width=True, hide_index=True, column_config={
            "상세보기": st.column_config.LinkColumn("상세보기", display_text="열기"),
            "추정가격(원)": st.column_config.NumberColumn(format="localized"),
            "배정예산(원)": st.column_config.NumberColumn(format="localized"),
        })
    with t2:
        st.dataframe(contacts, use_container_width=True, hide_index=True)

    sheets = {"발주목록": df, "담당자연락처": contacts}
    if picked:
        sheets["수요기관정보"] = pd.DataFrame([picked])
    label = st.session_state.get("bid_label", "발주목록")
    st.download_button("📥 엑셀 다운로드 (발주목록 + 담당자연락처)", to_excel(sheets),
                       file_name=f"발주_{label}.xlsx", type="primary")


def main() -> None:
    if not check_password():
        return
    st.title("🏛️ 나라장터 수요기관 · 발주 조회")
    st.caption("자료: 조달청 나라장터 OpenAPI (공공데이터포털). 입찰공고는 7일 단위로 나눠 자동 조회합니다.")

    key = get_service_key()
    if not key:
        st.info("왼쪽 사이드바에 인증키를 입력하거나, 관리자가 SERVICE_KEY를 설정해야 사용할 수 있습니다.")
        return

    tab1, tab2 = st.tabs(["🏢 수요기관 찾기", "📋 발주 조회"])
    with tab1:
        institution_tab(key)
    with tab2:
        bids_tab(key)


main()
