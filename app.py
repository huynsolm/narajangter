"""나라장터 수요기관 · 발주 조회 웹앱 (Streamlit)

실행:  streamlit run app.py
"""

from __future__ import annotations

import hmac
import os
from datetime import date, timedelta

import pandas as pd
import streamlit as st

from narajangter.api import (BID_OPERATIONS, CONTRACT_OPERATIONS, MAX_BID_DAYS, MAX_DELIVERY_DAYS, MAX_PAGES,
                             MAX_SPECIFIC_DAYS, PAGE_SIZE, ApiError, CallBudget, NaraClient, add_contacts, add_staff,
                             bizno_targets, clean_number, fill_contacts, fill_staff, latest_order_rows, normalize_period, not_final_count, select_by_name,
                             split_periods,
                             staff_summary, unique_institution_count, validate_procurement_input)
from narajangter.tables import (bids_table, delivery_table, institutions_table, latest_change_only,
                                md_text, procurement_items, procurement_summary, procurement_table, staff_table,
                                to_excel)

st.set_page_config(page_title="나라장터 수요기관 조회", page_icon="🏛️", layout="wide")

MAX_PERIOD_DAYS = 180
MAX_DELIVERY_PERIOD_DAYS = 365
MAX_CONTACT_LOOKUPS = 300  # 연락처 조회는 수요기관 1곳당 1회 → 너무 많으면 건너뜀 (사용자정보 API 일 10,000회)
STAFF_WEEKS = 8  # 수요기관 탭: 최근 8주 계약에서 담당자 찾기 (1곳당 최대 8주 × 3업무 = 24회)
STAFF_WEEKS_BULK = 4  # 납품요구 탭: 최근 4주, 찾으면 바로 멈춤 (1곳당 최대 12회)
MAX_STAFF_LOOKUPS = 30  # 납품요구 탭에서 담당자를 새로 찾을 최대 기관 수 (계약정보 API 하루 한도 보호)
STAFF_HELP = ("수요기관정보 API에는 담당자가 없어, 이 기관이 직접 맺은 최근 계약(계약정보 API)의 "
              "계약 담당부서·담당자를 보여줍니다. 조달청이 대신 계약한 건은 포함되지 않습니다.")
MAX_PROCUREMENT_PERIOD_DAYS = 365  # 특정품목조달내역 명세: 최대 12개월
MAX_PROCUREMENT_CALLS = 150  # 업체·품목 조회 1번에 쓰는 실제 호출 수 상한 (쇼핑몰 API 일 1,000회를 납품요구 탭과 같이 씀)
TOTAL_QTY_HELP = "총 수량은 물품 단위(개, EA, m 등)를 구분하지 않고 수량 숫자만 더한 값입니다."
TRUNCATED_MSG = (f"⚠️ 결과가 너무 많아 한 기간당 최대 {MAX_PAGES * PAGE_SIZE:,}건까지만 가져왔습니다. "
                 "일부가 빠졌을 수 있으니 기간을 줄이거나 수요기관을 지정해 다시 조회하세요.")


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
# 반환값: (표, 일부만 가져왔는지 여부)
@st.cache_data(ttl=3600, show_spinner=False)
def fetch_institutions(key: str, name: str, code: str) -> tuple[pd.DataFrame, bool]:
    client = NaraClient(key)
    return institutions_table(client.search_institutions(name=name, code=code), keyword=name), client.truncated


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_bids(key: str, start: date, end: date, kinds: tuple[str, ...], name: str, code: str,
               keyword: str) -> tuple[pd.DataFrame, bool]:
    client = NaraClient(key)
    rows = client.search_bids(start, end, list(kinds), dminstt_name=name, dminstt_code=code, keyword=keyword)
    return bids_table(rows), client.truncated


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_delivery_rows(key: str, start: date, end: date, name: str,
                        code: str) -> tuple[list[dict], bool, int]:
    """기간·수요기관 기준 납품요구 원자료(모든 변경차수). 건명은 여기서 거르지 않는다
    → 검색어만 바꿔 다시 조회하면 API를 다시 부르지 않고 캐시를 쓴다.
    반환값: (행, 일부만 가져왔는지, 기간 밖 변경을 확인하지 못한 건수)"""
    client = NaraClient(key)
    rows = client.fetch_delivery_requests(start, end, dminstt_name=name, dminstt_code=code)
    return rows, client.truncated, client.unverified_changes


@st.cache_resource(ttl=3600)
def contact_store() -> dict[str, dict]:
    """수요기관코드 → 연락처(못 찾았으면 빈 dict). 공개 정보라 사용자 간에 같이 써도 된다."""
    return {}


def lookup_contacts(key: str, rows: list[dict]) -> tuple[dict[str, dict], str]:
    """처음 보는 수요기관만 조회하고 결과를 저장해 둔다. 반환값: (연락처, 안내문)"""
    store = contact_store()
    todo = [r for r in rows if r.get("dminsttCd") and r.get("dminsttBizno") and r["dminsttCd"] not in store]
    n = unique_institution_count(todo)
    note = ""
    if n > MAX_CONTACT_LOOKUPS:
        note = (f"새로 조회할 수요기관이 {n:,}곳이라 전화번호 조회를 건너뛰었습니다(최대 {MAX_CONTACT_LOOKUPS}곳). "
                "수요기관명을 넣거나 기간을 줄여 다시 조회하세요.")
    elif n:
        try:
            client = NaraClient(key)
            found = client.institution_contacts(todo)
            # 재검색 상한 때문에 시도하지 않은 기관은 '없음'으로 저장하지 않는다 → 다음 조회에서 다시 시도
            for code in {r["dminsttCd"] for r in todo} - client.skipped_contacts:
                store[code] = found.get(code, {})
        except ApiError as e:
            note = f"납품요구는 가져왔지만 수요기관 전화번호는 가져오지 못했습니다: {e}"
    return {r["dminsttCd"]: store[r["dminsttCd"]] for r in rows if r.get("dminsttCd") in store}, note


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_staff(key: str, code: str) -> pd.DataFrame:
    """수요기관 1곳의 최근 STAFF_WEEKS주 자체계약 담당자 목록."""
    return staff_table(staff_summary(NaraClient(key).institution_staff(code, STAFF_WEEKS)))


@st.cache_resource(ttl=3600)
def staff_store() -> dict[str, dict]:
    """수요기관코드 → 최근 계약 담당자(못 찾았으면 빈 dict). 공개 정보라 사용자 간에 같이 써도 된다."""
    return {}


def lookup_staff(key: str, rows: list[dict]) -> tuple[dict[str, dict], str]:
    """처음 보는 수요기관만 계약정보 API로 찾아 저장해 둔다. 반환값: (담당자, 안내문)"""
    store = staff_store()
    todo = sorted({r["dminsttCd"] for r in rows if r.get("dminsttCd")} - store.keys())
    note = ""
    if len(todo) > MAX_STAFF_LOOKUPS:
        # 납품요구가 많은 기관부터 찾는다
        counts = {c: sum(r.get("dminsttCd") == c for r in rows) for c in todo}
        todo = sorted(todo, key=lambda c: -counts[c])
        note = (f"새로 찾을 수요기관이 {len(todo):,}곳이라 납품요구가 많은 {MAX_STAFF_LOOKUPS}곳만 담당자를 찾았습니다. "
                "나머지는 같은 조건으로 한 번 더 조회하면 이어서 찾습니다.")
        todo = todo[:MAX_STAFF_LOOKUPS]
    if todo:
        try:
            store.update(NaraClient(key).latest_staff(todo, STAFF_WEEKS_BULK))
        except ApiError as e:
            note = f"수요기관 담당자는 가져오지 못했습니다(계약정보 API 활용신청 확인): {e}"
    return {r["dminsttCd"]: store[r["dminsttCd"]] for r in rows if r.get("dminsttCd") in store}, note


def lookup_procurement_contacts(key: str, rows: list[dict], budget: CallBudget) -> tuple[dict[str, dict], str]:
    """업체·품목 행의 수요기관 대표 전화·팩스. 응답에 사업자번호가 없어 납품요구 API로 먼저 찾는다(1곳 2회).

    납품요구 API는 조달실적과 같은 쇼핑몰 서비스(하루 1,000회)라 조달실적과 같은 호출 예산(budget)을 쓴다.
    확정 결과(사업자번호·기관 없음 포함)만 저장하고, 호출 실패는 저장하지 않아 다음에 다시 시도한다.
    """
    store = contact_store()
    wanted = bizno_targets(rows)
    todo = {c: d for c, d in wanted.items() if c not in store}
    notes = []
    if len(todo) > MAX_STAFF_LOOKUPS:
        counts = {c: sum(r.get("dminsttCd") == c for r in rows) for c in todo}
        keep = sorted(todo, key=lambda c: -counts[c])[:MAX_STAFF_LOOKUPS]
        notes.append(f"새로 찾을 수요기관이 {len(todo):,}곳이라 건수가 많은 {MAX_STAFF_LOOKUPS}곳만 대표 전화·팩스를 찾았습니다. "
                     "나머지는 같은 조건으로 한 번 더 조회하면 이어서 찾습니다.")
        todo = {c: todo[c] for c in keep}
    if todo:
        client = NaraClient(key, budget=budget)
        biznos = client.institution_biznos(todo)
        for c, b in biznos.items():
            if not b:  # 그날 그 기관 납품요구에 사업자번호가 없음 → 확정 '없음' (코드 재검색은 1곳 약 47회라 하지 않음)
                store[c] = {}
        pairs = [{"dminsttCd": c, "dminsttBizno": b} for c, b in biznos.items() if b]
        if pairs:
            try:  # 사용자정보 API는 다른 서비스(하루 한도 별도)라 예산 밖
                found = NaraClient(key).institution_contacts(pairs, fallback_limit=0)
                for p in pairs:
                    store[p["dminsttCd"]] = found.get(p["dminsttCd"], {})
            except ApiError as e:
                notes.append(f"수요기관 대표 전화·팩스를 가져오지 못했습니다: {e}")
        if client.failed_biznos:
            why = (f"조달실적과 같이 쓰는 호출 상한({MAX_PROCUREMENT_CALLS}회)에 도달해" if client.budget_exhausted
                   else "일시적인 오류로")
            notes.append(f"{len(client.failed_biznos):,}곳은 {why} 대표 전화·팩스를 찾지 못했습니다. "
                         "다시 조회하거나 행을 클릭해 '이 기관 담당자·전화 찾기'를 누르면 이어서 찾습니다.")
    return {c: store[c] for c in wanted if c in store}, " ".join(notes)


def enrich_procurement(key: str, rows: list[dict], budget: CallBudget) -> tuple[list[dict], list[str]]:
    """행에 수요기관 담당자(최근 계약)와 대표 전화·팩스를 붙인다. 찾은 것은 실패와 상관없이 붙인다.
    반환값: (행, 안내문)"""
    staff, staff_note = lookup_staff(key, rows)
    contacts, contact_note = lookup_procurement_contacts(key, rows, budget)
    rows = fill_contacts(fill_staff(rows, staff), contacts)
    return rows, [n for n in (staff_note, contact_note) if n]


def procurement_budget() -> CallBudget:
    """이번 조회 결과에 남은 쇼핑몰 API 호출 예산 (조달실적 + 대표번호용 납품요구 조회 합계 150회)."""
    return CallBudget(max(MAX_PROCUREMENT_CALLS - st.session_state.get("proc_used", 0), 0))


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_procurement(key: str, start: date, end: date, bizno: str, item_no: str, mode: str,
                      name: str) -> tuple[list[dict], bool, bool, int]:
    """반환값: (행, 페이지 상한으로 잘림, 호출 상한으로 일부만, 실제 호출 수)"""
    budget = CallBudget(MAX_PROCUREMENT_CALLS)
    client = NaraClient(key, budget=budget)
    rows = client.search_procurement(start, end, bizno=bizno, item_no=item_no, mode=mode, dminstt_name=name)
    return rows, client.truncated, client.budget_exhausted, budget.used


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
            with st.spinner("수요기관 정보를 가져오는 중… (1980년~올해 등록 기관을 1년씩 나눠 찾아서 10~20초 걸립니다)"):
                try:
                    st.session_state["inst_df"], st.session_state["inst_cut"] = fetch_institutions(
                        key, name.strip(), code.strip())
                except ApiError as e:
                    st.error(str(e))

    df: pd.DataFrame | None = st.session_state.get("inst_df")
    if df is None:
        return
    if df.empty:
        st.info("검색 결과가 없습니다. 기관명을 더 짧게 입력해 보세요.")
        return

    if st.session_state.get("inst_cut"):
        st.warning(TRUNCATED_MSG)
    st.write(f"**{len(df):,}개 기관**  ·  행을 클릭해 선택하면 '발주 조회' 탭에 자동으로 채워집니다.")
    event = st.dataframe(
        df, use_container_width=True, hide_index=True, on_select="rerun", selection_mode="single-row",
        column_config={"홈페이지": st.column_config.LinkColumn("홈페이지")},
    )
    rows = event.selection.rows if event and event.selection else []
    sheets = {"수요기관정보": df}
    if rows:
        picked = df.iloc[rows[0]]
        st.session_state["picked_inst"] = picked.to_dict()
        st.success(f"선택됨: **{picked['수요기관명']}** ({picked['수요기관코드']}) → '📋 발주 조회' 탭으로 이동하세요.")
        staff = institution_staff_section(key, picked)
        if staff is not None and not staff.empty:
            sheets["담당자(최근계약)"] = staff.assign(수요기관명=picked["수요기관명"])

    st.download_button("📥 엑셀 다운로드", to_excel(sheets), file_name="수요기관정보.xlsx", type="primary")


def institution_staff_section(key: str, picked: pd.Series) -> pd.DataFrame | None:
    """선택한 기관의 담당부서·담당자 (버튼을 눌렀을 때만 API 호출)."""
    code = str(picked["수요기관코드"])
    st.markdown("#### 👤 담당부서 · 담당자")
    st.caption(STAFF_HELP + f" 최근 {STAFF_WEEKS}주 계약 기준.")
    staff_by_code: dict = st.session_state.setdefault("staff_by_code", {})
    calls = STAFF_WEEKS * len(CONTRACT_OPERATIONS)
    if code not in staff_by_code and st.button(f"담당자 찾기 (계약정보 API 약 {calls}회 호출)", key=f"staff_{code}"):
        with st.spinner("최근 계약에서 담당자를 찾는 중… (20~40초)"):
            try:
                staff_by_code[code] = fetch_staff(key, code)
            except ApiError as e:
                st.error(f"담당자를 가져오지 못했습니다(계약정보 API 활용신청 확인): {e}")
    staff = staff_by_code.get(code)
    if staff is None:
        return None
    if staff.empty:
        st.info(f"최근 {STAFF_WEEKS}주 동안 이 기관이 직접 맺은 계약이 없어 담당자를 찾지 못했습니다. "
                "상위 기관이나 조달청이 대신 계약했을 수 있습니다.")
        return staff
    st.dataframe(staff, use_container_width=True, hide_index=True, column_config={
        "계약 상세": st.column_config.LinkColumn("계약 상세", display_text="열기")})
    return staff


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
        start, end = normalize_period(period) or (None, None)
        if not (name.strip() or code.strip()):
            st.warning("수요기관명 또는 코드를 입력하세요.")
        elif not kinds:
            st.warning("업무구분을 하나 이상 고르세요.")
        elif start is None:
            st.warning("조회 기간을 선택하세요.")
        elif (end - start).days + 1 > MAX_PERIOD_DAYS:
            st.warning(f"기간은 최대 {MAX_PERIOD_DAYS}일까지 조회할 수 있습니다.")
        else:
            calls = len(split_periods(start, end, MAX_BID_DAYS)) * len(kinds)
            with st.spinner(f"입찰공고를 가져오는 중… (API를 약 {calls}번 이상 호출합니다)"):
                try:
                    st.session_state["bid_df"], st.session_state["bid_cut"] = fetch_bids(
                        key, start, end, tuple(kinds), name.strip(), code.strip(), keyword.strip())
                    st.session_state["bid_label"] = f"{name or code}_{start:%Y%m%d}-{end:%Y%m%d}"
                except ApiError as e:
                    st.error(str(e))

    df: pd.DataFrame | None = st.session_state.get("bid_df")
    if df is None:
        return
    if df.empty:
        st.info("해당 기간에 공고가 없습니다. 기간을 늘리거나 업무구분을 추가해 보세요.")
        return

    if st.session_state.get("bid_cut"):
        st.warning(TRUNCATED_MSG)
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


def delivery_tab(key: str) -> None:
    st.subheader("납품요구 검색 (나라장터쇼핑몰)")
    st.caption("납품요구건명에 들어간 단어로 찾습니다. 여러 단어를 띄어 쓰면 모두 포함된 건만 보여줍니다. "
               "예) 책상 의자 · 자료는 접수일 하루 뒤부터 조회됩니다.")
    picked = st.session_state.get("picked_inst") or {}
    today = date.today()
    with st.form("dlvr_form"):
        keyword = st.text_input("납품요구건명 (필수)")
        c1, c2, c3 = st.columns([2, 1, 2])
        name = c1.text_input("수요기관명 (선택, 넣으면 빨라집니다)", value=picked.get("수요기관명", ""))
        code = c2.text_input("수요기관코드 (선택)", value=picked.get("수요기관코드", ""), key="dlvr_code")
        period = c3.date_input("납품요구접수 기간", value=(today - timedelta(days=30), today),
                               max_value=today, format="YYYY-MM-DD", key="dlvr_period")
        with_contacts = st.checkbox("수요기관 전화·팩스·주소 함께 가져오기", value=True,
                                    help="수요기관 1곳당 사용자정보 API를 1번 더 호출합니다.")
        with_staff = st.checkbox("수요기관 담당부서·담당자 함께 찾기 (최근 계약 기준)", value=True,
                                 help=STAFF_HELP + f" 수요기관 1곳당 계약정보 API를 최대 {STAFF_WEEKS_BULK * len(CONTRACT_OPERATIONS)}번 "
                                 f"호출합니다(최근 {STAFF_WEEKS_BULK}주).")
        submitted = st.form_submit_button("🔍 조회", type="primary")

    if submitted:
        start, end = normalize_period(period) or (None, None)
        if not keyword.strip():
            st.warning("납품요구건명에 찾을 단어를 입력하세요.")
        elif start is None:
            st.warning("조회 기간을 선택하세요.")
        elif (end - start).days + 1 > MAX_DELIVERY_PERIOD_DAYS:
            st.warning(f"기간은 최대 {MAX_DELIVERY_PERIOD_DAYS}일까지 조회할 수 있습니다.")
        else:
            if not (name.strip() or code.strip()):
                st.info("수요기관을 지정하지 않으면 전국 납품요구를 모두 받아서 거르므로 오래 걸리고 "
                        "하루 호출 한도를 많이 씁니다. 가능하면 기간을 짧게 잡으세요.")
            calls = len(split_periods(start, end, MAX_DELIVERY_DAYS))
            with st.spinner(f"납품요구를 가져오는 중… (API를 최소 {calls}번 호출합니다)"):
                try:
                    rows, cut, unverified = fetch_delivery_rows(key, start, end, name.strip(), code.strip())
                    rows = select_by_name(rows, keyword.strip())
                    contacts, note = lookup_contacts(key, rows) if with_contacts else ({}, "")
                    if with_staff:
                        staff, staff_note = lookup_staff(key, rows)
                        rows, note = add_staff(rows, staff), f"{note} {staff_note}"
                    if unverified:
                        note = (f"{unverified:,}건은 기간 이후의 변경 내역을 확인하지 못해 금액이 최신이 아닐 수 있습니다. "
                                "기간을 줄여 다시 조회하세요. ") + note
                    st.session_state["dlvr_df"] = delivery_table(add_contacts(rows, contacts))
                    st.session_state["dlvr_cut"], st.session_state["dlvr_note"] = cut, note.strip()
                    st.session_state["dlvr_label"] = f"{keyword.strip()}_{start:%Y%m%d}-{end:%Y%m%d}"
                except ApiError as e:
                    st.error(str(e))

    df: pd.DataFrame | None = st.session_state.get("dlvr_df")
    if df is None:
        return
    if st.session_state.get("dlvr_cut"):
        st.warning(TRUNCATED_MSG)
    if st.session_state.get("dlvr_note"):
        st.warning(st.session_state["dlvr_note"])
    if df.empty:
        st.info("조건에 맞는 납품요구가 없습니다. 단어를 줄이거나 기간을 늘려 보세요.")
        return

    latest = latest_change_only(df)
    m1, m2, m3 = st.columns(3)
    m1.metric("납품요구 건수", f"{len(latest):,}건", help="같은 납품요구번호의 변경차수는 1건으로 셉니다.")
    m2.metric("납품요구금액 합계", f"{latest['납품요구금액(원)'].sum():,.0f}원", help="각 건의 최종 변경차수 금액 기준")
    m3.metric("업체 수", f"{latest['업체명'].nunique():,}곳")

    only_latest = st.toggle("변경차수는 최신 것만 보기", value=True)
    shown = latest if only_latest else df
    st.dataframe(shown, use_container_width=True, hide_index=True, column_config={
        "납품요구금액(원)": st.column_config.NumberColumn(format="localized"),
        "납품요구수량": st.column_config.NumberColumn(format="localized"),
    })
    label = st.session_state.get("dlvr_label", "납품요구")
    st.download_button("📥 엑셀 다운로드", to_excel({"납품요구": shown}),
                       file_name=f"납품요구_{label}.xlsx", type="primary")


def procurement_tab(key: str) -> None:
    st.subheader("업체·품목 조달실적")
    st.caption("업체사업자등록번호나 세부품명번호 중 **하나만 넣어도** 됩니다. 나라장터쇼핑몰 납품요구와 총액계약의 "
               "물품별 실적을 보여줍니다. 자료는 등록일 하루 뒤부터 조회됩니다.")
    today = date.today()
    with st.form("proc_form"):
        c1, c2 = st.columns(2)
        bizno = c1.text_input("업체사업자등록번호", placeholder="예) 123-45-67890")
        item_no = c2.text_input("세부품명번호", placeholder="예) 5610170301 (10자리, 품명번호 8자리도 가능)")
        c3, c4 = st.columns([2, 3])
        yesterday = today - timedelta(days=1)  # 자료는 등록일 하루 뒤부터 → 기본은 어제까지 최근 30일(양 끝 포함)
        period = c3.date_input("계약·납품요구 기간", value=(yesterday - timedelta(days=29), yesterday),
                               max_value=today, format="YYYY-MM-DD", key="proc_period")
        name = c4.text_input("수요기관명 (선택)", key="proc_name")
        with_staff = st.checkbox("수요기관 담당부서·담당자·전화·팩스 함께 찾기", value=True, key="proc_staff",
                                 help=STAFF_HELP + f" 수요기관 1곳당 계약정보 API 최대 {STAFF_WEEKS_BULK * len(CONTRACT_OPERATIONS)}회"
                                 f"(최근 {STAFF_WEEKS_BULK}주)와, 대표 전화·팩스용으로 납품요구 API 1회 + 사용자정보 API 1회를 "
                                 f"더 씁니다. 한 번에 최대 {MAX_STAFF_LOOKUPS}곳. 조달실적 호출 수(150회)와는 따로 셉니다.")
        mode_label = st.radio("둘 다 입력했을 때", ["이 업체의 이 품목만 (AND)", "업체 또는 품목에 해당하는 전체 실적 (OR)"],
                              horizontal=True, help="하나만 입력하면 이 선택은 쓰지 않습니다.")
        submitted = st.form_submit_button("🔍 조회", type="primary")

    if submitted:
        bizno, item_no = clean_number(bizno), clean_number(item_no)
        start, end = normalize_period(period) or (None, None)
        mode = "or" if "OR" in mode_label else "and"
        problem = validate_procurement_input(bizno, item_no)
        if problem:
            st.warning(problem)
        elif start is None:
            st.warning("조회 기간을 선택하세요.")
        elif (end - start).days + 1 > MAX_PROCUREMENT_PERIOD_DAYS:
            st.warning(f"기간은 최대 {MAX_PROCUREMENT_PERIOD_DAYS}일까지 조회할 수 있습니다.")
        else:
            windows = len(split_periods(start, end, MAX_SPECIFIC_DAYS))
            with st.spinner(f"조달실적을 가져오는 중… ({MAX_SPECIFIC_DAYS}일씩 {windows}구간, 최대 {MAX_PROCUREMENT_CALLS}회 호출)"):
                try:
                    rows, cut, partial, used = fetch_procurement(key, start, end, bizno, item_no, mode, name.strip())
                    notes = []
                    if partial:
                        notes.append(f"⚠️ 호출 상한({MAX_PROCUREMENT_CALLS}회)에 도달해 **일부만** 가져왔습니다. "
                                     "기간을 줄이거나 수요기관명·업체·품목을 함께 넣어 다시 조회하세요.")
                    if cut:
                        notes.append(TRUNCATED_MSG)
                    stale = not_final_count(rows)
                    if stale:
                        notes.append(f"{stale:,}건은 조회 기간 뒤에 변경이 있어, 금액이 현재 최종 금액과 다를 수 있습니다.")
                    st.session_state["proc_used"] = used
                    st.session_state["proc_detail_notes"] = {}
                    if with_staff and rows:
                        budget = procurement_budget()
                        rows, more = enrich_procurement(key, rows, budget)
                        notes += more
                        used += budget.used
                        st.session_state["proc_used"] = used
                    st.session_state["proc_rows"] = rows
                    st.session_state["proc_run"] = st.session_state.get("proc_run", 0) + 1
                    st.session_state["proc_notes"] = notes
                    st.session_state["proc_cond"] = {
                        "업체사업자등록번호": bizno, "세부품명번호": item_no,
                        "둘 다 입력 시": mode_label if (bizno and item_no) else "",
                        "기간": f"{start:%Y-%m-%d} ~ {end:%Y-%m-%d}", "수요기관명": name.strip(),
                        "API 호출 수": used, "안내": " / ".join(n.replace("**", "").replace("⚠️ ", "") for n in notes),
                    }
                except ApiError as e:
                    st.error(str(e))

    rows: list[dict] | None = st.session_state.get("proc_rows")
    if rows is None:
        return
    for note in st.session_state.get("proc_notes", []):
        st.warning(note)
    if not rows:
        st.info("조건에 맞는 실적이 없습니다. 기간을 늘리거나 번호를 확인해 보세요.")
        return

    latest = procurement_table(latest_order_rows(rows))
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("계약·납품요구 건수", f"{latest['계약납품요구번호'].nunique():,}건")
    m2.metric("금액 합계", f"{latest['금액(원)'].sum():,.0f}원",
              help="각 건의 '조회 기간 안 최신 차수' 금액 합계입니다. 기간 뒤 변경은 반영되지 않습니다.")
    m3.metric("업체 수", f"{latest['업체사업자등록번호'].nunique():,}곳")
    m4.metric("수요기관 수", f"{latest['수요기관'].nunique():,}곳")

    only_latest = st.toggle("조회 기간 안 최신 차수만 보기", value=True, key="proc_latest",
                            help="끄면 변경 이력(이전 차수)까지 모두 보여줍니다.")
    items = latest if only_latest else procurement_table(rows)
    summary = procurement_summary(items)
    st.write(f"**{len(summary):,}건**  ·  행을 클릭하면 아래에 수요기관정보와 요청물품목록이 나옵니다.")
    money = {c: st.column_config.NumberColumn(format="localized") for c in ("단가(원)", "금액(원)", "증감금액(원)", "수량", "물품 수")}
    money["총 수량"] = st.column_config.NumberColumn(format="localized", help=TOTAL_QTY_HELP)
    event = st.dataframe(summary, use_container_width=True, hide_index=True, on_select="rerun",
                         selection_mode="single-row", key=f"proc_pick_{st.session_state.get('proc_run', 0)}_{only_latest}", column_config=money)
    picked = event.selection.rows if event and event.selection else []
    if picked:
        procurement_detail(key, items, summary.iloc[picked[0]], money)

    cond = pd.DataFrame([{**st.session_state.get("proc_cond", {}),
                          "표시 기준": ("조회 기간 안 최신 차수만 (금액 합계 기준과 같음)" if only_latest
                                    else "전체 변경 이력 (이전 차수 포함, 행을 더하면 중복 집계됨)"),
                          "총 수량": TOTAL_QTY_HELP}])
    st.download_button("📥 엑셀 다운로드", to_excel({"조달실적(건별)": summary, "요청물품목록": items, "조회조건": cond}),
                       file_name="업체품목_조달실적.xlsx", type="primary")


def procurement_detail(key: str, items: pd.DataFrame, row: pd.Series, money: dict) -> None:
    """선택한 1건의 수요기관정보와 요청물품목록."""
    st.markdown(f"#### 📄 {row['계약명']}")
    st.caption(f"{row['계약납품요구번호']} · 변경차수 {row['변경차수']} · 계약납품요구일자 {row['계약납품요구일자']} · "
               f"{row['업체명']} ({row['업체사업자등록번호']})")
    st.markdown("##### 🏛️ 수요기관정보")
    code = str(row.get("수요기관코드", ""))
    looked_up = code in staff_store() and code in contact_store()
    if code and not looked_up:
        calls = STAFF_WEEKS_BULK * len(CONTRACT_OPERATIONS) + 2
        if st.button(f"이 기관 담당자·전화 찾기 (API 최대 {calls}회)", key=f"proc_staff_{code}"):
            rows = st.session_state["proc_rows"]
            budget = procurement_budget()
            with st.spinner("최근 계약과 수요기관 정보에서 찾는 중…"):
                filled, notes = enrich_procurement(key, [r for r in rows if r.get("dminsttCd") == code], budget)
            st.session_state["proc_used"] = st.session_state.get("proc_used", 0) + budget.used
            # 찾은 것은 실패와 상관없이 목록·엑셀에 반영 (같은 기관의 다른 건 포함, 다른 기관 행은 그대로)
            it = iter(filled)
            st.session_state["proc_rows"] = [next(it) if r.get("dminsttCd") == code else r for r in rows]
            st.session_state["proc_detail_notes"] = {code: notes}  # rerun 뒤에도 안내가 보이게
            st.rerun()
    for n in st.session_state.get("proc_detail_notes", {}).get(code, []):
        st.warning(n)
    tel, fax = row.get("담당자 전화", ""), row.get("담당자 팩스", "")
    if not tel and row.get("수요기관 대표전화"):
        tel = f"{row['수요기관 대표전화']} (기관 대표번호)"
    if not fax and row.get("수요기관 대표팩스"):
        fax = f"{row['수요기관 대표팩스']} (기관 대표번호)"
    pairs = [("기관명", row["수요기관"]), ("수요기관구분", row.get("수요기관구분", "")),
             ("담당부서명", row.get("담당부서", "")), ("담당자성명", row.get("담당자", "")),
             ("담당자전화번호", tel), ("담당자 FAX", fax)]
    with st.container(border=True):
        for i in range(0, len(pairs), 2):
            cols = st.columns(2)
            for col, (label, value) in zip(cols, pairs[i:i + 2]):
                col.markdown(f"**{label}**  \n{md_text(value)}")
    if looked_up and not row.get("담당자"):
        st.caption(f"최근 {STAFF_WEEKS_BULK}주 동안 이 기관이 직접 맺은 계약이 없어 담당자를 찾지 못했습니다. "
                   "'수요기관 찾기' 탭에서 더 긴 기간으로 찾아볼 수 있습니다.")
    else:
        date_note = f" (확인 계약일 {row['담당자 확인 계약일']})" if row.get("담당자 확인 계약일") else ""
        st.caption(STAFF_HELP + date_note + " 담당자 번호가 비어 있으면 수요기관 대표번호를 대신 보여줍니다.")
    detail = procurement_items(items, row["계약납품요구번호"], row["변경차수"])
    st.markdown(f"##### 📦 요청물품목록 ({len(detail):,}개)")
    st.dataframe(detail, use_container_width=True, hide_index=True, column_config=money)


def main() -> None:
    if not check_password():
        return
    st.title("🏛️ 나라장터 수요기관 · 발주 조회")
    st.caption("자료: 조달청 나라장터 OpenAPI (공공데이터포털). 입찰공고는 7일 단위로 나눠 자동 조회합니다.")

    key = get_service_key()
    if not key:
        st.info("왼쪽 사이드바에 인증키를 입력하거나, 관리자가 SERVICE_KEY를 설정해야 사용할 수 있습니다.")
        return

    tab1, tab2, tab3, tab4 = st.tabs(["🏢 수요기관 찾기", "📋 발주 조회", "📦 납품요구 검색", "🔎 업체·품목 조달실적"])
    with tab1:
        institution_tab(key)
    with tab2:
        bids_tab(key)
    with tab3:
        delivery_tab(key)
    with tab4:
        procurement_tab(key)


main()
