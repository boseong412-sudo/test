"""삼성닷컴 냉장고 모니터링 대시보드

실행 : streamlit run app.py
기획 : 대시보드_기획서.md
"""
import glob
import os
import re

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from google import genai
from google.genai import types

ROOT = os.path.dirname(os.path.abspath(__file__))

# 색 (기획서 6. UX 원칙)
C_NEW, C_GONE = "#2E9E5B", "#D64545"
C_CHEAP, C_EXP = "#2F6FDE", "#D64545"
PRICE_COLORS = {"최대 혜택가": "#2F6FDE", "구독": "#8E6BD6", "미표기": "#A0A4AB"}

st.set_page_config(page_title="삼성닷컴 냉장고 모니터링", page_icon="🧊", layout="wide")


# ── 데이터 읽기 ──────────────────────────────────────────────
@st.cache_data
def read_excel(path: str, mtime: float) -> pd.DataFrame:
    """mtime 이 캐시 키에 들어가므로 파일이 바뀌면 다시 읽는다."""
    return pd.read_excel(path)


def load(path: str) -> pd.DataFrame:
    return read_excel(path, os.path.getmtime(path))


def not_lock(f: str) -> bool:
    return not os.path.basename(f).startswith("~$")


def find_base_db() -> str | None:
    dated = sorted(f for f in glob.glob(os.path.join(ROOT, "삼성닷컴", "삼성닷컴Product_DB*.xlsx")) if not_lock(f))
    if dated:
        return dated[-1]
    p = os.path.join(ROOT, "삼성닷컴", "삼성닷컴_ProductDB.xlsx")
    return p if os.path.exists(p) else None


def price_kind(v) -> str:
    if isinstance(v, str) and "구독" in v:
        return "구독"
    if isinstance(v, str) and v.strip():
        return "최대 혜택가" if "혜택" in v else v.strip()
    return "미표기"


def base_code(model: str) -> str:
    """모델명 -> 기본 모델코드 (마지막 숫자까지 + 뒤 영문 1자). SM-F971NLVIKOO -> SM-F971N"""
    m = re.match(r"^(.*\d)([A-Z]?)", str(model).upper())
    return (m.group(1) + m.group(2)) if m else str(model).upper()


def norm(s) -> str:
    return re.sub(r"\s+", "", str(s)).upper()


base_path = find_base_db()
if base_path is None:
    st.error("삼성닷컴 상품 DB 파일을 찾지 못했습니다. (삼성닷컴/삼성닷컴_ProductDB.xlsx)")
    st.stop()

db = load(base_path).copy()
db["가격표기"] = db["가격표기방식"].map(price_kind)
db["소분류"] = db["소분류"].fillna("미분류")

change_path = os.path.join(ROOT, "변경사항", "변경사항.xlsx")
chg = load(change_path).copy() if os.path.exists(change_path) else pd.DataFrame(columns=["날짜"])
kind_col = next((c for c in chg.columns if str(c).startswith("변동사항")), "변동사항")
if kind_col not in chg.columns:
    chg[kind_col] = None
chg["날짜"] = pd.to_datetime(pd.to_numeric(chg["날짜"], errors="coerce").astype("Int64").astype(str),
                            format="%Y%m%d", errors="coerce")
chg = chg.dropna(subset=["날짜"])

mall_files = [f for f in glob.glob(os.path.join(ROOT, "*", "수집", "*_data_*.xlsx")) if not_lock(f)]
mall = pd.concat([load(f).assign(파일=os.path.relpath(f, ROOT)) for f in mall_files], ignore_index=True) \
    if mall_files else pd.DataFrame()


# ── 외부몰 동일 제품 판정 (기획서 2. 판정 규칙) ─────────────────────
def is_same(row) -> bool:
    name = norm(row.get("상품명"))
    if not name or name == "NAN":
        return False
    if base_code(row.get("모델명")) not in name:
        return False
    cap = row.get("용량")
    if isinstance(cap, str) and cap.strip() and norm(cap) not in name:
        return False
    return True


if len(mall):
    new_models = set(chg.loc[chg[kind_col] == "신규", "모델명"].dropna().astype(str))
    mall = mall[mall["모델명"].astype(str).isin(new_models)].copy()   # 변경사항 제품을 검색한 결과만
    mall["동일제품"] = mall.apply(is_same, axis=1)
    same = mall[mall["동일제품"]].copy()
else:
    same = pd.DataFrame()

sam_price = db.dropna(subset=["가격"]).drop_duplicates("모델명").set_index("모델명")["가격"]
if len(same):
    same["삼성닷컴가"] = same["모델명"].map(sam_price)
    same["가격차(%)"] = (same["할인가"] - same["삼성닷컴가"]) / same["삼성닷컴가"] * 100


# ── 사이드바 ─────────────────────────────────────────────────
with st.sidebar:
    st.header("필터")
    if len(chg):
        dmin, dmax = chg["날짜"].min().date(), chg["날짜"].max().date()
        period = st.date_input("기간 (신상품·단종 영역)", value=(dmin, dmax), min_value=dmin, max_value=dmax)
        if isinstance(period, tuple) and len(period) == 2:
            d1, d2 = pd.Timestamp(period[0]), pd.Timestamp(period[1])
        else:
            d1 = d2 = pd.Timestamp(period[0] if isinstance(period, tuple) else period)
    else:
        d1 = d2 = None
    subs = sorted({s.strip() for v in db["소분류"] for s in str(v).split(",")})
    pick = st.multiselect("소분류 (현재 현황 영역)", subs, default=subs)

    st.divider()
    st.caption("데이터 파일")
    st.caption(f"기준 DB : `{os.path.relpath(base_path, ROOT)}`")
    st.caption(f"변경사항 : `{os.path.relpath(change_path, ROOT)}`")
    st.caption("외부몰 : " + (", ".join(f"`{os.path.relpath(f, ROOT)}`" for f in mall_files) or "없음"))

chg_f = chg[(chg["날짜"] >= d1) & (chg["날짜"] <= d2)] if d1 is not None else chg
db_f = db[db["소분류"].apply(lambda v: any(s.strip() in pick for s in str(v).split(",")))]


# ── 헤더 + KPI ───────────────────────────────────────────────
st.title("🧊 삼성닷컴 냉장고 모니터링")
st.caption(f"기준 DB `{os.path.basename(base_path)}` · 갱신 "
           f"{pd.Timestamp(os.path.getmtime(base_path), unit='s', tz='UTC').tz_convert('Asia/Seoul'):%Y-%m-%d %H:%M}")

n_new = int((chg_f[kind_col] == "신규").sum())
n_gone = int((chg_f[kind_col] == "단종").sum())
last_day = chg["날짜"].max() if len(chg) else None
last = chg[chg["날짜"] == last_day] if last_day is not None else chg
gap_avg = same["가격차(%)"].mean() if len(same) and same["가격차(%)"].notna().any() else None

k1, k2, k3, k4 = st.columns(4)
k1.metric("현재 상품 수", f"{db['모델명'].nunique():,}개",
          f"가격 표기 {int(db['가격'].notna().sum())}개", delta_color="off", delta_arrow="off", border=True)
k2.metric("신상품 (기간)", f"{n_new}건",
          f"{last_day:%m/%d} 신규 {int((last[kind_col] == '신규').sum())}건" if last_day is not None else None,
          delta_color="off", delta_arrow="off", border=True)
k3.metric("단종 (기간)", f"{n_gone}건",
          f"{last_day:%m/%d} 단종 {int((last[kind_col] == '단종').sum())}건" if last_day is not None else None,
          delta_color="off", delta_arrow="off", border=True)
k4.metric("외부몰 동일제품", f"{len(same)}건",
          f"삼성닷컴가 대비 평균 {gap_avg:+.1f}%" if gap_avg is not None else "가격 비교 불가",
          delta_color="inverse" if gap_avg is not None else "off", delta_arrow="off", border=True)


def empty(msg: str):
    st.info(msg, icon="ℹ️")


# ── ① 현재 상품 현황 ─────────────────────────────────────────
st.subheader("① 현재 상품 현황")
c1, c5 = st.columns([3, 2])

with c1:
    ex = db_f.assign(소분류=db_f["소분류"].str.split(",")).explode("소분류")
    ex["소분류"] = ex["소분류"].str.strip()
    ex = ex[ex["소분류"].isin(pick)]
    g = ex.groupby(["소분류", "가격표기"]).size().reset_index(name="모델 수")
    if len(g):
        order = ex["소분류"].value_counts().index.tolist()
        fig = px.bar(g, x="소분류", y="모델 수", color="가격표기", barmode="group", text="모델 수",
                     color_discrete_map=PRICE_COLORS, category_orders={"소분류": order},
                     title="소분류별 모델 수 (가격표기방식)")
        fig.update_traces(textposition="outside", cliponaxis=False)
        fig.update_layout(legend_title_text="", margin=dict(t=60, b=10))
        st.plotly_chart(fig, width="stretch")
    else:
        empty("선택한 소분류에 상품이 없습니다.")

with c5:
    d = db_f["가격표기"].value_counts().reset_index()
    d.columns = ["가격표기", "모델 수"]
    if len(d):
        fig = px.pie(d, names="가격표기", values="모델 수", hole=0.6, color="가격표기",
                     color_discrete_map=PRICE_COLORS, title="가격표기방식 비중")
        fig.update_traces(textinfo="percent+label", sort=False)
        fig.update_layout(showlegend=False, margin=dict(t=60, b=10),
                          annotations=[dict(text=f"<b>{len(db_f)}</b><br>모델", showarrow=False, font_size=18)])
        st.plotly_chart(fig, width="stretch")
    else:
        empty("표시할 상품이 없습니다.")

sc = db_f.dropna(subset=["가격"]).copy()
if len(sc):
    sc["별점(크기)"] = sc["별점"].fillna(0).clip(lower=0.5)
    fig = px.scatter(sc, x="가격", y="리뷰", color="소분류", size="별점(크기)", size_max=14,
                     hover_name="상품명", hover_data={"모델명": True, "가격": ":,", "별점": True, "별점(크기)": False},
                     title="가격 × 리뷰수 (크기 = 별점, 가격이 표기된 상품만)")
    fig.update_layout(xaxis_tickformat=",", xaxis_title="가격(원)", yaxis_title="리뷰수",
                      legend_title_text="", margin=dict(t=60, b=10))
    st.plotly_chart(fig, width="stretch")
else:
    empty("가격이 표기된 상품이 없습니다.")


# ── ② 신상품 · 단종 변화 ──────────────────────────────────────
st.subheader("② 신상품 · 단종 변화")
c2, tb = st.columns([3, 2])

with c2:
    if len(chg_f):
        days = pd.DataFrame({"날짜": sorted(chg_f["날짜"].unique())})
        cnt = (chg_f[chg_f[kind_col].isin(["신규", "단종"])]
               .groupby(["날짜", kind_col]).size().unstack(fill_value=0)
               .reindex(columns=["신규", "단종"], fill_value=0).reset_index())
        line = days.merge(cnt, on="날짜", how="left").fillna(0)
        fig = go.Figure()
        for k, col in (("신규", C_NEW), ("단종", C_GONE)):
            fig.add_scatter(x=line["날짜"], y=line[k], name=k, mode="lines+markers",
                            line=dict(color=col, width=3), marker=dict(size=9))
        fig.update_layout(title="날짜별 신규 · 단종 건수 (변경 없는 점검일 = 0)", yaxis_title="건수",
                          yaxis=dict(rangemode="tozero", dtick=1), xaxis_tickformat="%Y-%m-%d",
                          legend=dict(orientation="h", y=1.08, x=1, xanchor="right"), margin=dict(t=70, b=10),
                          height=360)
        st.plotly_chart(fig, width="stretch")
    else:
        empty("선택한 기간에 변경사항이 없습니다.")

with tb:
    lst = chg_f[chg_f[kind_col].isin(["신규", "단종"])].sort_values("날짜", ascending=False)
    if len(lst):
        show = lst[["날짜", kind_col, "상품명", "모델명", "용량"]].rename(columns={kind_col: "구분"})
        show["날짜"] = show["날짜"].dt.strftime("%Y-%m-%d")
        st.markdown("**신규 · 단종 목록**")
        st.dataframe(
            show.style.map(lambda v: f"color:{C_NEW};font-weight:600" if v == "신규"
                           else (f"color:{C_GONE};font-weight:600" if v == "단종" else ""), subset=["구분"]),
            hide_index=True, width="stretch")
    else:
        empty("신규 · 단종 상품이 없습니다.")


# ── ③ 외부 쇼핑몰 현황 (동일 제품만) ──────────────────────────────
st.subheader("③ 외부 쇼핑몰 현황 (동일 제품만)")
st.caption("동일 제품 = 상품명에 기본 모델코드(예: SM-F971NLVIKOO → SM-F971N)와 같은 용량 표기가 모두 들어 있는 상품")

gp = same.dropna(subset=["가격차(%)"]) if len(same) else pd.DataFrame()
if len(gp):
    agg = (gp.groupby(["모델명", "쇼핑몰"])
             .agg(최저할인가=("할인가", "min"), 삼성닷컴가=("삼성닷컴가", "first"))
             .reset_index())
    agg["가격차(%)"] = (agg["최저할인가"] - agg["삼성닷컴가"]) / agg["삼성닷컴가"] * 100
    agg["항목"] = agg["모델명"] + " · " + agg["쇼핑몰"]
    agg = agg.sort_values("가격차(%)")
    lim = max(5, agg["가격차(%)"].abs().max() * 1.3)
    fig = go.Figure(go.Bar(
        x=agg["가격차(%)"], y=agg["항목"], orientation="h",
        marker_color=[C_CHEAP if v < 0 else C_EXP for v in agg["가격차(%)"]],
        text=[f"{v:+.1f}%" for v in agg["가격차(%)"]], textposition="outside", cliponaxis=False,
        customdata=agg[["최저할인가", "삼성닷컴가"]],
        hovertemplate="%{y}<br>외부몰 최저 %{customdata[0]:,.0f}원<br>삼성닷컴 %{customdata[1]:,.0f}원"
                      "<br>차이 %{x:+.1f}%<extra></extra>"))
    fig.add_vline(x=0, line_color="#888", line_width=1)
    fig.update_layout(title="삼성닷컴가 대비 외부몰 최저 할인가 차이 (← 외부몰이 저렴 | 외부몰이 비쌈 →)",
                      xaxis=dict(range=[-lim, lim], ticksuffix="%"), yaxis_title="",
                      height=max(260, 60 * len(agg) + 120), margin=dict(t=70, b=10))
    st.plotly_chart(fig, width="stretch")
else:
    empty("삼성닷컴 가격이 있는 동일 제품이 없어 가격 비교 차트를 그릴 수 없습니다.")

if len(same):
    cols = [c for c in ["쇼핑몰", "모델명", "용량", "검색어", "순위", "상품명", "할인가", "삼성닷컴가", "가격차(%)",
                        "별점", "리뷰수", "수집일자", "상품URL"] if c in same.columns]
    st.markdown(f"**동일 제품 상세** — 외부몰 수집 {len(mall)}건 중 {len(same)}건")
    st.dataframe(
        same[cols].sort_values(["모델명", "쇼핑몰", "순위"]),
        hide_index=True, width="stretch",
        column_config={
            "상품URL": st.column_config.LinkColumn("상품URL", display_text="열기"),
            "할인가": st.column_config.NumberColumn("할인가(원)", format="localized"),
            "삼성닷컴가": st.column_config.NumberColumn("삼성닷컴가(원)", format="localized"),
            "수집일자": st.column_config.NumberColumn(format="%d"),
            "가격차(%)": st.column_config.NumberColumn(format="%+.1f%%"),
            "순위": st.column_config.NumberColumn(format="%d"),
        })
else:
    empty("외부몰 수집 결과 중 변경사항 제품과 동일한 상품이 없습니다.")


# ── ④ 데이터 챗봇 (Gemini) ─────────────────────────────────────
# API 키는 코드에 넣지 않는다. .streamlit/secrets.toml (gitignore) 또는 환경변수 GEMINI_API_KEY 에서 읽는다.
# 배포(Streamlit Cloud)할 때는 앱 설정의 Secrets 에 GEMINI_API_KEY 를 넣는다.
GEMINI_MODEL = "gemini-3.5-flash"
# 첫 모델이 과부하(503)·한도초과(429)·시간초과면 다음 모델로 넘어간다
GEMINI_FALLBACKS = [GEMINI_MODEL, "gemini-3.5-flash-lite", "gemini-flash-lite-latest"]


def stream_answer(client: genai.Client, history, config):
    """응답을 조각(text)으로 내보낸다. 일시 오류면 다음 모델로 재시도."""
    last_err = None
    for model in GEMINI_FALLBACKS:
        try:
            stream = iter(client.models.generate_content_stream(model=model, contents=history, config=config))
            first = next(stream, None)
        except genai.errors.APIError as e:
            if e.code in (429, 500, 503, 504):
                last_err = e
                continue
            raise
        except Exception as e:                         # 네트워크 시간초과 등
            if "timeout" in type(e).__name__.lower():
                last_err = e
                continue
            raise
        st.session_state.chat_model = model
        if first is not None and first.text:
            yield first.text
        for chunk in stream:
            if chunk.text:
                yield chunk.text
        return
    raise last_err


def get_api_key() -> str | None:
    try:
        if "GEMINI_API_KEY" in st.secrets:
            return st.secrets["GEMINI_API_KEY"]
    except Exception:                                  # secrets.toml 이 없으면 예외
        pass
    return os.environ.get("GEMINI_API_KEY")


@st.cache_resource
def get_client(api_key: str) -> genai.Client:
    # 한 모델에서 오래 기다리지 않도록 시간 제한 40초, 자동 재시도 1회 (나머지는 다음 모델로)
    return genai.Client(api_key=api_key, http_options=types.HttpOptions(
        timeout=40_000, retry_options=types.HttpRetryOptions(attempts=2)))


def build_context() -> str:
    """대시보드 데이터를 챗봇이 읽을 수 있는 텍스트로. (사이드바 필터와 무관하게 전체 데이터)"""
    db_cols = [c for c in ["모델명", "상품명", "소분류", "가격", "가격표기", "별점", "리뷰", "용량", "옵션"] if c in db.columns]
    ch = chg[chg[kind_col].isin(["신규", "단종"])].copy()
    ch["날짜"] = ch["날짜"].dt.strftime("%Y-%m-%d")
    ch_cols = [c for c in ["날짜", kind_col, "상품명", "모델명", "용량"] if c in ch.columns]
    checked = sorted(chg["날짜"].dt.strftime("%Y-%m-%d").unique())
    sm_cols = [c for c in ["쇼핑몰", "모델명", "용량", "순위", "상품명", "할인가", "삼성닷컴가", "가격차(%)",
                           "별점", "리뷰수", "수집일자"] if len(same) and c in same.columns]
    parts = [
        "너는 삼성닷컴 냉장고 모니터링 대시보드의 데이터 분석 도우미다.",
        "아래 데이터에 있는 내용만 근거로 한국어로 간결하게 답한다. 데이터에 없으면 없다고 말하고 추측하지 않는다.",
        "금액은 원 단위에 천 단위 쉼표를 붙인다. 필요하면 표(마크다운)로 정리한다.",
        "",
        f"[기준 DB] 파일 {os.path.basename(base_path)}, 모델 {db['모델명'].nunique()}개 "
        f"(가격 표기 {int(db['가격'].notna().sum())}개). 가격은 삼성닷컴 목록의 최대 혜택가.",
        db[db_cols].to_csv(index=False),
        f"[변경사항] 모니터링 점검일: {', '.join(checked) or '없음'}. 신규·단종 목록:",
        ch[ch_cols].rename(columns={kind_col: "구분"}).to_csv(index=False) if len(ch) else "(없음)",
        "[외부 쇼핑몰 동일 제품] 변경사항의 신규 제품을 외부몰에서 검색한 결과 중 모델코드·용량이 일치하는 상품. "
        "가격차(%) = (외부몰 할인가 - 삼성닷컴가) / 삼성닷컴가.",
        same[sm_cols].to_csv(index=False) if len(same) else "(없음)",
    ]
    return "\n".join(parts)


st.subheader("④ 데이터 챗봇")
st.caption(f"Gemini(`{GEMINI_MODEL}`)가 이 대시보드의 데이터(상품 DB · 변경사항 · 외부몰 동일 제품)를 보고 답합니다. "
           "사이드바 필터와 관계없이 전체 데이터를 기준으로 합니다.")

api_key = get_api_key()
if not api_key:
    empty("GEMINI_API_KEY 가 없습니다. `.streamlit/secrets.toml` 에 `GEMINI_API_KEY = \"...\"` 를 넣어 주세요.")
else:
    if "chat" not in st.session_state:
        st.session_state.chat = []

    top = st.columns([6, 1])
    if top[1].button("대화 지우기", width="stretch", disabled=not st.session_state.chat):
        st.session_state.chat = []
        st.rerun()

    examples = ["가장 비싼 4도어 냉장고 3개는?", "리뷰가 가장 많은 상품은?", "외부몰 가격이 삼성닷컴보다 싼 곳이 있어?"]
    picked = None
    if not st.session_state.chat:
        cols = st.columns(len(examples))
        for col, q in zip(cols, examples):
            if col.button(q, width="stretch"):
                picked = q

    for m in st.session_state.chat:
        with st.chat_message(m["role"], avatar="🧑" if m["role"] == "user" else "🤖"):
            st.markdown(m["content"])

    prompt = st.chat_input("데이터에 대해 물어보세요 (예: 1도어 중 구독 전용 상품은 몇 개야?)") or picked
    if prompt:
        st.session_state.chat.append({"role": "user", "content": prompt})
        with st.chat_message("user", avatar="🧑"):
            st.markdown(prompt)

        history = [types.Content(role="user" if m["role"] == "user" else "model",
                                 parts=[types.Part(text=m["content"])])
                   for m in st.session_state.chat]
        config = types.GenerateContentConfig(
            system_instruction=build_context(),
            temperature=0.2,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        with st.chat_message("assistant", avatar="🤖"):
            try:
                answer = st.write_stream(stream_answer(get_client(api_key), history, config))
                if st.session_state.get("chat_model") not in (None, GEMINI_MODEL):
                    st.caption(f"`{GEMINI_MODEL}` 과부하로 `{st.session_state.chat_model}` 가 답했습니다.")
            except Exception as e:
                answer = None
                st.error(f"Gemini 호출 실패: {type(e).__name__}: {str(e)[:300]}")
        if answer:
            st.session_state.chat.append({"role": "assistant", "content": answer})
        else:
            st.session_state.chat.pop()                    # 실패한 질문은 기록에서 뺀다
