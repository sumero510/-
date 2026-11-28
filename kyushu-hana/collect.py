"""九州花カレンダー 毎朝の自動収集（GitHub Actions から実行）

  python collect.py            # 収集して保存・通知
  python collect.py --dry-run  # 保存も通知もせず、抽出結果を表示するだけ

必要な環境変数: EXA_API_KEY, OPENAI_API_KEY, SUPABASE_URL, SUPABASE_KEY(service_role)
任意: DISCORD_WEBHOOK, OPENAI_MODEL（既定 gpt-4.1-mini）
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import os
import sys
import time
from urllib.parse import urlparse

import requests
from pydantic import BaseModel

JST = dt.timezone(dt.timedelta(hours=9))
KYUSHU = ["福岡県", "佐賀県", "長崎県", "熊本県", "大分県", "宮崎県", "鹿児島県"]
FLOWERS = ["梅", "桜", "菜の花", "ひまわり", "コスモス", "紅葉"]
SEASON = {
    1: ["梅"], 2: ["梅", "菜の花"], 3: ["桜", "菜の花"], 4: ["桜", "菜の花"],
    7: ["ひまわり"], 8: ["ひまわり"], 9: ["コスモス"], 10: ["コスモス"],
    11: ["紅葉"], 12: ["紅葉"],
}
FIREWORKS_MONTHS = {3, 4, 5, 6, 7, 8, 9}  # 告知・中止発表が出る時期だけ検索
EVENT_STATUSES = ["開催予定", "確認中", "中止", "延期", "終了"]
STATUS_LABEL = {1: "つぼみ", 2: "咲き始め", 3: "見頃", 4: "散り始め", 5: "終了"}
MAX_AGE_DAYS = 30  # これより古い観測日は捨てる
TEXT_LIMIT = 15000

BLOOM_PROMPT = """あなたは九州の花・紅葉の開花情報を整理する係です。
次のページ本文から、九州7県（福岡・佐賀・長崎・熊本・大分・宮崎・鹿児島）の
スポットごとの開花（紅葉）状況を抜き出してください。

規則:
- 本文に書いていないことは推測しない。状況が読み取れないスポットは出さない。
- flower_type は 梅/桜/菜の花/ひまわり/コスモス/紅葉 のどれか。
- status は必ず次の番号から選ぶ。
  1=つぼみ(紅葉:青葉) 2=咲き始め(色づき始め) 3=見頃 4=散り始め(色あせ始め) 5=終了(落葉)
- observed_date はその状況が観測・更新された日付 YYYY-MM-DD。分からなければページの公開日 {published}。
- prefecture は「福岡県」のように県まで書く。city は市区町村名（例 久留米市）。
- official_url は本文に施設や自治体の公式URLが明記されていれば入れ、無ければ null。
- 該当がなければ items は空配列。"""

EVENT_PROMPT = """次のページ本文から、九州7県で開催される花火大会の情報を抜き出してください。

規則:
- 本文に書いていないことは推測しない。開催日が特定できない大会は出さない。
- event_date は YYYY-MM-DD。prefecture は「福岡県」のように県まで書く。
- status は 開催予定/確認中/中止/延期/終了 のどれか。
  中止・延期は本文にはっきり書いてある場合だけ。
- shots は打ち上げ発数（不明なら null）。official_url は主催者の公式URLが明記されていれば入れる。
- 該当がなければ items は空配列。"""


class Report(BaseModel):
    spot_name: str
    prefecture: str
    city: str
    flower_type: str
    status: int
    observed_date: str
    official_url: str | None


class Reports(BaseModel):
    items: list[Report]


class Event(BaseModel):
    name: str
    event_date: str
    prefecture: str
    venue: str | None
    shots: int | None
    status: str
    official_url: str | None


class Events(BaseModel):
    items: list[Event]


# ---------- 純粋関数（テストしやすいよう外部に依存しない） ----------

def today() -> dt.date:
    return dt.datetime.now(JST).date()


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse_date(s: str) -> dt.date | None:
    try:
        return dt.date.fromisoformat(s[:10])
    except (ValueError, TypeError):
        return None


def source_rank(url: str) -> str:
    """URL から情報源の信頼度をざっくり判定する（公式＞報道＞まとめ＞SNS）。"""
    host = (urlparse(url).hostname or "").lower()
    if host.endswith((".lg.jp", ".go.jp")) or ".pref." in host or host.startswith(("www.city.", "www.town.", "www.vill.", "city.", "town.")):
        return "公式"
    if any(k in host for k in ("kanko", "kankou", "tourism", "visit", "jalan-kanko")) and not host.endswith((".com", ".net")):
        return "公式"
    if host in {"x.com", "twitter.com", "www.instagram.com", "instagram.com", "www.facebook.com", "facebook.com"} or host.endswith(("ameblo.jp", "note.com")):
        return "SNS"
    news = ("nhk.or.jp", "nishinippon.co.jp", "kumanichi.com", "oita-press.co.jp", "the-miyanichi.co.jp",
            "373news.com", "saga-s.co.jp", "nagasaki-np.co.jp", "asahi.com", "yomiuri.co.jp",
            "mainichi.jp", "nikkei.com", "kyodonews", "tnc.co.jp", "rkb.jp", "kbc.co.jp", "fbs.co.jp",
            "tvq.co.jp", "kab.co.jp", "tku.co.jp", "rkk.jp", "mrt.jp", "umk.co.jp", "mbc.co.jp", "kkb.co.jp")
    if any(host.endswith(n) for n in news):
        return "報道"
    return "まとめ"


def valid_report(x: Report, flowers: list[str], ref: dt.date) -> bool:
    d = parse_date(x.observed_date)
    return (
        x.prefecture in KYUSHU
        and x.flower_type in flowers
        and 1 <= x.status <= 5
        and bool(x.spot_name.strip())
        and d is not None
        and ref - dt.timedelta(days=MAX_AGE_DAYS) <= d <= ref
    )


def valid_event(x: Event, ref: dt.date) -> bool:
    d = parse_date(x.event_date)
    return (
        x.prefecture in KYUSHU
        and x.status in EVENT_STATUSES
        and bool(x.name.strip())
        and d is not None
        and ref - dt.timedelta(days=7) <= d <= ref + dt.timedelta(days=400)
    )


def peak_confirmed(reports: list[dict]) -> bool:
    """「見頃」を通知してよいか：公式1件、または異なるドメイン2件以上の一致。"""
    peak = [r for r in reports if r.get("status") == 3]
    if any(r.get("source_rank") in ("公式", "自分") for r in peak):
        return True
    hosts = {urlparse(r.get("source_url") or "").hostname for r in peak}
    hosts.discard(None)
    return len(hosts) >= 2


# ---------- 外部サービス ----------

class Collector:
    def __init__(self, dry_run: bool):
        from exa_py import Exa
        from openai import OpenAI

        self.dry = dry_run
        self.exa = Exa(os.environ["EXA_API_KEY"])
        self.ai = OpenAI()
        self.model = os.environ.get("OPENAI_MODEL", "gpt-4.1-mini")
        self.webhook = os.environ.get("DISCORD_WEBHOOK")
        self.ref = today()
        self.stats = {"search": 0, "pages": 0, "ai": 0, "saved": 0, "notified": 0}
        self.sb = None
        if os.environ.get("SUPABASE_URL") and os.environ.get("SUPABASE_KEY"):
            from supabase import create_client
            self.sb = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_KEY"])
        elif not dry_run:
            sys.exit("SUPABASE_URL / SUPABASE_KEY が未設定です")

    # --- sources ---
    def seen(self, url: str) -> bool:
        if not self.sb:
            return False
        r = self.sb.table("sources").select("url").eq("url", url).limit(1).execute()
        return bool(r.data)

    def mark_seen(self, url: str, text: str, source_type: str = "検索") -> None:
        if self.dry or not self.sb:
            return
        self.sb.table("sources").upsert({
            "url": url, "source_type": source_type,
            "last_fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "last_hash": text_hash(text),
        }).execute()

    # --- AI ---
    def extract(self, schema, prompt: str, text: str, url: str):
        self.stats["ai"] += 1
        try:
            r = self.ai.responses.parse(
                model=self.model, text_format=schema, instructions=prompt,
                input=f"URL: {url}\n\n{text[:TEXT_LIMIT]}",
            )
            return r.output_parsed.items if r.output_parsed else []
        except Exception as e:  # 1ページの失敗で全体を止めない
            print(f"  ! 抽出失敗 {url}: {e}")
            return []

    # --- 保存 ---
    def spot_id(self, x: Report) -> int:
        q = self.sb.table("spots").select("id").eq("name", x.spot_name).eq("city", x.city).limit(1).execute()
        if q.data:
            return q.data[0]["id"]
        row = {"name": x.spot_name, "prefecture": x.prefecture, "city": x.city}
        if x.official_url:
            row["official_url"] = x.official_url
        ins = self.sb.table("spots").upsert(row, on_conflict="name,city").execute()
        return ins.data[0]["id"]

    def recent_reports(self, spot_id: int, flower: str) -> list[dict]:
        since = (self.ref - dt.timedelta(days=7)).isoformat()
        r = (self.sb.table("bloom_reports").select("status,source_url,source_rank")
             .eq("spot_id", spot_id).eq("flower_type", flower).gte("observed_date", since).execute())
        return r.data or []

    def save_report(self, x: Report, url: str) -> None:
        rank = source_rank(url)
        label = STATUS_LABEL[x.status] if x.flower_type != "紅葉" else ["", "青葉", "色づき始め", "見頃", "色あせ始め", "落葉"][x.status]
        print(f"  + {x.prefecture} {x.city} {x.spot_name} [{x.flower_type}] {label} {x.observed_date} ({rank})")
        if self.dry:
            return
        sid = self.spot_id(x)
        self.sb.table("spot_flowers").upsert(
            {"spot_id": sid, "flower_type": x.flower_type},
            on_conflict="spot_id,flower_type", ignore_duplicates=True,
        ).execute()
        before = peak_confirmed(self.recent_reports(sid, x.flower_type))
        self.sb.table("bloom_reports").insert({
            "spot_id": sid, "flower_type": x.flower_type, "status": x.status,
            "observed_date": x.observed_date[:10], "source_url": url, "source_rank": rank,
        }).execute()
        self.stats["saved"] += 1
        # 見頃の条件を「今回はじめて満たした」時だけ通知（毎朝の重複通知を防ぐ）
        if x.status == 3 and not before and peak_confirmed(self.recent_reports(sid, x.flower_type)):
            icon = "🍁" if x.flower_type == "紅葉" else "🌸"
            self.notify(f"{icon} {x.spot_name}（{x.prefecture}{x.city}）の{x.flower_type}が見頃\n{url}")

    def save_event(self, x: Event, url: str) -> None:
        rank = source_rank(url)
        status = x.status
        # 中止・延期は主催者の公式発表まで「確認中」
        if status in ("中止", "延期") and rank != "公式":
            status = "確認中"
        print(f"  + 花火 {x.event_date} {x.prefecture} {x.name} [{status}] ({rank})")
        if self.dry:
            return
        prev = (self.sb.table("events").select("status").eq("name", x.name)
                .eq("event_date", x.event_date[:10]).limit(1).execute().data)
        old = prev[0]["status"] if prev else None
        # 公式で確定した中止・延期を、公式でない情報で戻さない
        if old in ("中止", "延期") and rank != "公式":
            return
        row = {"name": x.name, "event_date": x.event_date[:10], "prefecture": x.prefecture,
               "status": status, "source_url": url,
               "updated_at": dt.datetime.now(dt.timezone.utc).isoformat()}
        for k in ("venue", "shots", "official_url"):
            if getattr(x, k) is not None:
                row[k] = getattr(x, k)
        self.sb.table("events").upsert(row, on_conflict="name,event_date").execute()
        self.stats["saved"] += 1
        if status != old and status in ("中止", "延期", "確認中") and old is not None:
            self.notify(f"🎆 {x.name}（{x.event_date[:10]}）: {old} → {status}\n{url}")
        elif old is None and status in ("中止", "延期"):
            self.notify(f"🎆 {x.name}（{x.event_date[:10]}）は{status}\n{url}")

    def notify(self, msg: str) -> None:
        print(f"  🔔 {msg.splitlines()[0]}")
        if self.dry or not self.webhook:
            return
        try:
            requests.post(self.webhook, json={"content": msg}, timeout=10).raise_for_status()
            self.stats["notified"] += 1
        except requests.RequestException as e:
            print(f"  ! Discord 通知失敗: {e}")

    # --- 検索 ---
    def search(self, query: str, since: dt.date):
        self.stats["search"] += 1
        try:
            res = self.exa.search(
                query, num_results=5,
                start_published_date=f"{since.isoformat()}T00:00:00.000Z",
                contents={"text": {"max_characters": TEXT_LIMIT}},
            )
            return res.results
        except Exception as e:
            print(f"  ! 検索失敗 {query}: {e}")
            return []

    def handle_page(self, p, flowers: list[str] | None) -> None:
        if not p.text or self.seen(p.url):
            return
        self.stats["pages"] += 1
        published = (p.published_date or self.ref.isoformat())[:10]
        if flowers is None:
            for x in self.extract(Events, EVENT_PROMPT, p.text, p.url):
                if valid_event(x, self.ref):
                    self.save_event(x, p.url)
        else:
            for x in self.extract(Reports, BLOOM_PROMPT.format(published=published), p.text, p.url):
                if valid_report(x, flowers, self.ref):
                    self.save_report(x, p.url)
        self.mark_seen(p.url, p.text)

    def collect_bloom(self) -> None:
        flowers = SEASON.get(self.ref.month, [])
        since = self.ref - dt.timedelta(days=7)
        for flower in flowers:
            for pref in KYUSHU:
                print(f"[検索] {pref} {flower}")
                for p in self.search(f"{pref} {flower} 開花状況 見頃", since):
                    self.handle_page(p, flowers)

    def collect_events(self) -> None:
        if self.ref.month not in FIREWORKS_MONTHS:
            return
        since = self.ref - dt.timedelta(days=7)
        year = self.ref.year
        for pref in KYUSHU:
            print(f"[検索] {pref} 花火大会 {year}")
            for p in self.search(f"{pref} 花火大会 {year} 開催", since):
                self.handle_page(p, None)
        print("[検索] 九州 花火 中止 延期")
        for p in self.search(f"九州 花火大会 {year} 中止 延期", since):
            self.handle_page(p, None)

    def collect_fixed(self) -> None:
        """定点観測：sources に source_type='定点' で登録した公式ページを Jina Reader で取得。"""
        if not self.sb:
            return
        rows = self.sb.table("sources").select("url,last_hash").eq("source_type", "定点").execute().data or []
        flowers = SEASON.get(self.ref.month, [])
        for row in rows:
            url = row["url"]
            try:
                text = requests.get("https://r.jina.ai/" + url, timeout=60).text
            except requests.RequestException as e:
                print(f"  ! 定点取得失敗 {url}: {e}")
                continue
            time.sleep(3)  # Jina 無料枠のレート制限に配慮
            h = text_hash(text)
            if h == row.get("last_hash"):
                continue
            print(f"[定点] 更新あり {url}")
            self.stats["pages"] += 1
            if flowers:
                for x in self.extract(Reports, BLOOM_PROMPT.format(published=self.ref.isoformat()), text, url):
                    if valid_report(x, flowers, self.ref):
                        self.save_report(x, url)
            if not self.dry:
                self.sb.table("sources").update({
                    "last_hash": h, "last_fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                }).eq("url", url).execute()

    def run(self) -> None:
        print(f"== {self.ref} 収集開始{'（dry-run）' if self.dry else ''} 季節の花: {SEASON.get(self.ref.month, [])}")
        self.collect_fixed()
        self.collect_bloom()
        self.collect_events()
        print(f"== 完了 {self.stats}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="保存・通知せず結果を表示するだけ")
    ap.add_argument("--test-notify", action="store_true", help="Discord に試験メッセージを送って終了")
    args = ap.parse_args()
    if args.test_notify:
        r = requests.post(os.environ["DISCORD_WEBHOOK"], json={"content": "九州花カレンダー: 通知テスト 🌸"}, timeout=10)
        print(r.status_code)
        return
    Collector(args.dry_run).run()


if __name__ == "__main__":
    main()
