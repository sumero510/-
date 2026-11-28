"""九州花カレンダー（Streamlit）

  streamlit run app.py

.streamlit/secrets.toml に SUPABASE_URL / SUPABASE_KEY(anon か publishable) が無ければ
見本データで動く（デモ表示）。
"""
from __future__ import annotations

import datetime as dt
import math

import folium
import pandas as pd
import streamlit as st
from streamlit_calendar import calendar
from streamlit_folium import st_folium

JST = dt.timezone(dt.timedelta(hours=9))
KYUSHU = ["福岡県", "佐賀県", "長崎県", "熊本県", "大分県", "宮崎県", "鹿児島県"]
FLOWERS = ["梅", "桜", "菜の花", "ひまわり", "コスモス", "紅葉"]
LABEL_FLOWER = {1: "つぼみ", 2: "咲き始め", 3: "見頃", 4: "散り始め", 5: "終了"}
LABEL_MOMIJI = {1: "青葉", 2: "色づき始め", 3: "見頃", 4: "色あせ始め", 5: "落葉"}
# folium.Icon で使える色名
STATUS_COLOR = {1: "lightgreen", 2: "orange", 3: "red", 4: "purple", 5: "gray", None: "lightgray"}
STALE_DAYS = 7

st.set_page_config(page_title="九州花カレンダー", page_icon="🌸", layout="wide")


# ---------- データ ----------

def _has_secrets() -> bool:
    try:
        return bool(st.secrets.get("SUPABASE_URL") and st.secrets.get("SUPABASE_KEY"))
    except Exception:
        return False


@st.cache_resource
def _client():
    from supabase import create_client
    return create_client(st.secrets["SUPABASE_URL"], st.secrets["SUPABASE_KEY"])


@st.cache_data(ttl=600)
def load_bloom() -> pd.DataFrame:
    rows = _client().table("bloom_overview").select("*").execute().data
    return pd.DataFrame(rows)


@st.cache_data(ttl=600)
def load_events() -> pd.DataFrame:
    rows = _client().table("events").select("*").order("event_date").execute().data
    return pd.DataFrame(rows)


def demo_data() -> tuple[pd.DataFrame, pd.DataFrame]:
    t = dt.datetime.now(JST).date()
    d = lambda n: (t - dt.timedelta(days=n)).isoformat()  # noqa: E731
    bloom = pd.DataFrame([
        # name, pref, city, lat, lon, flower, status, observed
        ("九年庵", "佐賀県", "神埼市", 33.3367, 130.3880, "紅葉", 3, d(1)),
        ("秋月城跡", "福岡県", "朝倉市", 33.4630, 130.6954, "紅葉", 4, d(2)),
        ("耶馬渓 一目八景", "大分県", "中津市", 33.4570, 131.1340, "紅葉", 4, d(3)),
        ("菊池渓谷", "熊本県", "菊池市", 33.0090, 130.8870, "紅葉", 5, d(4)),
        ("高千穂峡", "宮崎県", "高千穂町", 32.7030, 131.3000, "紅葉", 3, d(10)),
        ("仙巌園", "鹿児島県", "鹿児島市", 31.6170, 130.5770, "紅葉", 2, d(2)),
        ("雲仙 仁田峠", "長崎県", "雲仙市", 32.7490, 130.2730, "紅葉", 5, d(6)),
        ("舞鶴公園", "福岡県", "福岡市中央区", 33.5845, 130.3830, "桜", None, None),
    ], columns=["name", "prefecture", "city", "latitude", "longitude", "flower_type", "status", "observed_date"])
    bloom["official_url"] = None
    bloom["source_url"] = None
    events = pd.DataFrame([
        ("関門海峡花火大会", d(-250), "福岡県", "門司港", 15000, "開催予定"),
        ("筑後川花火大会", d(-261), "福岡県", "久留米市 筑後川河畔", 18000, "開催予定"),
        ("かごしま錦江湾サマーナイト大花火大会", d(-240), "鹿児島県", "鹿児島港", 15000, "確認中"),
    ], columns=["name", "event_date", "prefecture", "venue", "shots", "status"])
    events["latitude"] = [33.9450, 33.3150, 31.5960]
    events["longitude"] = [130.9620, 130.5080, 130.5640]
    events["official_url"] = None
    return bloom, events


def status_label(flower: str, status) -> str:
    if status is None or pd.isna(status):
        return "情報なし"
    return (LABEL_MOMIJI if flower == "紅葉" else LABEL_FLOWER).get(int(status), "?")


def haversine_km(lat1, lon1, lat2, lon2) -> float:
    if any(v is None or pd.isna(v) for v in (lat1, lon1, lat2, lon2)):
        return math.nan
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


# ---------- 画面 ----------

demo = not _has_secrets()
if demo:
    bloom, events = demo_data()
else:
    try:
        bloom, events = load_bloom(), load_events()
    except Exception as e:
        st.error(f"Supabase から読み込めませんでした: {e}")
        st.stop()

today = dt.datetime.now(JST).date()
st.title("🌸 九州花カレンダー")
if demo:
    st.info("見本データで表示中です。.streamlit/secrets.toml に SUPABASE_URL と SUPABASE_KEY を入れると本番データになります。")

with st.sidebar:
    st.header("絞り込み")
    prefs = st.multiselect("県", KYUSHU, default=KYUSHU)
    month_flowers = {1: ["梅"], 2: ["梅", "菜の花"], 3: ["桜", "菜の花"], 4: ["桜", "菜の花"],
                     7: ["ひまわり"], 8: ["ひまわり"], 9: ["コスモス"], 10: ["コスモス"],
                     11: ["紅葉"], 12: ["紅葉"]}.get(today.month, FLOWERS)
    flowers = st.multiselect("花の種類", FLOWERS, default=month_flowers)
    only_peak = st.checkbox("見頃だけ")
    near = st.checkbox("現在地から近い順")
    here = None
    if near:
        from streamlit_js_eval import get_geolocation
        loc = get_geolocation()
        if loc and "coords" in loc:
            here = (loc["coords"]["latitude"], loc["coords"]["longitude"])
            st.caption(f"現在地: {here[0]:.3f}, {here[1]:.3f}")
        else:
            st.caption("位置情報の許可を待っています…")
    if st.button("再読み込み"):
        st.cache_data.clear()
        st.rerun()

df = bloom.copy()
if not df.empty:
    df = df[df["prefecture"].isin(prefs) & df["flower_type"].isin(flowers)]
    if only_peak:
        df = df[df["status"] == 3]
    df["状況"] = [status_label(f, s) for f, s in zip(df["flower_type"], df["status"])]
    obs = pd.to_datetime(df["observed_date"], errors="coerce").dt.date
    df["最終確認日"] = obs
    df["古い"] = [(o is None or pd.isna(o) or (today - o).days >= STALE_DAYS) for o in obs]
    df["状況"] = [f"{s}（情報が古い）" if old and s != "情報なし" else s for s, old in zip(df["状況"], df["古い"])]
    if here:
        df["距離km"] = [round(haversine_km(here[0], here[1], la, lo), 1) for la, lo in zip(df["latitude"], df["longitude"])]
        df = df.sort_values("距離km", na_position="last")
    else:
        # 見頃→咲き始め→散り始め→つぼみ→終了→情報なし の順
        df["_order"] = df["status"].map({3: 0, 2: 1, 4: 2, 1: 3, 5: 4}).fillna(9)
        df = df.sort_values(["_order", "最終確認日"], ascending=[True, False], na_position="last")

# --- 一覧 ---
st.subheader(f"スポット一覧（{len(df)}件）")
if df.empty:
    st.write("条件に合うスポットがありません。")
else:
    cols = ["name", "prefecture", "city", "flower_type", "状況", "最終確認日"] + (["距離km"] if here else []) + ["official_url", "source_url"]
    view = df[cols].rename(columns={"name": "名前", "prefecture": "県", "city": "市町村", "flower_type": "花",
                                    "official_url": "公式", "source_url": "出典"})
    stale = df["古い"].tolist()
    styled = view.reset_index(drop=True).style.apply(
        lambda r: ["color: #999" if stale[r.name] else "" for _ in r], axis=1)
    st.dataframe(
        styled, hide_index=True, width="stretch",
        column_config={
            "公式": st.column_config.LinkColumn("公式", display_text="開く"),
            "出典": st.column_config.LinkColumn("出典", display_text="出典"),
        },
    )
    st.caption(f"最終確認日から{STALE_DAYS}日以上たったものは灰色。料金・駐車場・時間は必ず公式で確認してください。")

# --- 地図 ---
st.subheader("地図")
m = folium.Map(location=[here[0], here[1]] if here else [32.8, 130.8], zoom_start=10 if here else 7, tiles="OpenStreetMap")
for _, r in df.dropna(subset=["latitude", "longitude"]).iterrows() if not df.empty else []:
    s = None if pd.isna(r["status"]) else int(r["status"])
    folium.Marker(
        [r["latitude"], r["longitude"]],
        tooltip=f"{r['name']}（{r['flower_type']}：{r['状況']}）",
        popup=folium.Popup(f"<b>{r['name']}</b><br>{r['prefecture']}{r['city'] or ''}<br>{r['flower_type']}：{r['状況']}<br>確認日 {r['最終確認日'] or '-'}", max_width=250),
        icon=folium.Icon(color=STATUS_COLOR.get(s, "lightgray"), icon="leaf"),
    ).add_to(m)
ev_show = events[(events["status"] != "中止") & events["prefecture"].isin(prefs)] if not events.empty else events
if not ev_show.empty:
    for _, e in ev_show.dropna(subset=["latitude", "longitude"]).iterrows():
        folium.Marker([e["latitude"], e["longitude"]], tooltip=f"🎆 {e['name']} {e['event_date']}",
                      icon=folium.Icon(color="blue", icon="star")).add_to(m)
if here:
    folium.CircleMarker(here, radius=8, color="#1e88e5", fill=True, tooltip="現在地").add_to(m)
st_folium(m, height=450, use_container_width=True, returned_objects=[])
st.caption("赤=見頃 / 橙=咲き始め・色づき始め / 紫=散り始め / 緑=つぼみ / 灰=終了・情報なし / 青★=花火")

# --- カレンダー ---
st.subheader("花火カレンダー")
cal_events = []
for _, e in ev_show.iterrows() if not ev_show.empty else []:
    title = e["name"] + ("（確認中）" if e["status"] == "確認中" else "") + ("（延期）" if e["status"] == "延期" else "")
    cal_events.append({
        "title": title, "start": str(e["event_date"])[:10], "allDay": True,
        "color": "#9e9e9e" if e["status"] in ("確認中", "延期", "終了") else "#e65100",
    })
cal_events.sort(key=lambda c: c["start"])
first = next((c["start"] for c in cal_events if c["start"] >= today.isoformat()), today.isoformat())
calendar(
    events=cal_events,
    options={"initialView": "dayGridMonth", "initialDate": first, "locale": "ja",
             "headerToolbar": {"left": "prev,next today", "center": "title", "right": "dayGridMonth,listMonth"},
             "height": 600},
    key="fireworks",
)
if ev_show.empty:
    st.caption("花火の登録はまだありません。")
