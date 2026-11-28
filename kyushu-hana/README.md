# 九州花カレンダー

九州7県の花・紅葉の開花状況と花火大会を、一覧・地図・カレンダーで見る自分用アプリ。
毎朝6時(JST)に GitHub Actions が Exa で新着を探し、AI で開花状況（5段階）に整理して Supabase に保存する。

| ファイル | 役割 |
|---|---|
| `schema.sql` | Supabase の SQL Editor で一度実行（テーブル・ビュー・RLS） |
| `app.py` | Streamlit 画面（絞り込み／一覧／地図／花火カレンダー） |
| `collect.py` | 毎朝の収集（Exa 検索 → AI 抽出 → 検証 → 保存 → Discord 通知） |
| `../.github/workflows/collect.yml` | 毎朝 JST6 時に `collect.py` を実行 |

## 開花状況の5段階

| status | 花 | 紅葉 |
|---|---|---|
| 1 | つぼみ | 青葉 |
| 2 | 咲き始め | 色づき始め |
| 3 | 見頃 | 見頃 |
| 4 | 散り始め | 色あせ始め |
| 5 | 終了 | 落葉 |

## セットアップ

1. **Supabase**：プロジェクトを作り、SQL Editor で `schema.sql` を実行。
   Table Editor で `spots` と `spot_flowers` にスポットを手入力（緯度経度は Google マップの右クリックでコピー）。
   `spot_flowers` に行が無いスポットは画面に出ないので、花の種類も必ず登録する。
2. **手元で画面確認**：
   ```bash
   cd kyushu-hana
   pip install -r requirements.txt
   streamlit run app.py          # secrets が無ければ見本データで表示
   ```
   本番データを見るには `.streamlit/secrets.toml.example` を `secrets.toml` にコピーし、
   Supabase の URL と **anon（publishable）キー** を入れる。
3. **収集を試す**（保存・通知はしない）：
   ```bash
   export EXA_API_KEY=... OPENAI_API_KEY=... SUPABASE_URL=... SUPABASE_KEY=<service_role>
   python collect.py --dry-run
   DISCORD_WEBHOOK=... python collect.py --test-notify   # 通知テスト
   ```
4. **自動化**：GitHub の Settings → Secrets and variables → Actions に次の5つを登録し、
   Actions 画面で「九州花カレンダー 収集」→ Run workflow（最初は dry_run にチェック）。
   - `EXA_API_KEY` / `OPENAI_API_KEY` / `SUPABASE_URL` / `SUPABASE_SERVICE_KEY`（service_role）/ `DISCORD_WEBHOOK`
5. **スマホで使う**：Streamlit Community Cloud の Create app で、このリポジトリ・ブランチ・
   `kyushu-hana/app.py` を指定。Settings → Secrets に `SUPABASE_URL` と `SUPABASE_KEY`（anon）を登録。
   スマホで開いて「ホーム画面に追加」。自分専用なら公開範囲を招待した人だけにする。

## キーの使い分け

- **service_role キー**は GitHub Secrets（`SUPABASE_SERVICE_KEY`）だけに置く。書き込みはこれだけが可能。
- **Streamlit には anon キー**。RLS で読み取りのみ許可しているので、漏れても書き換えはされない。
- `.streamlit/secrets.toml` は `.gitignore` 済み。キーをコードに書かない。

## 収集の決まりごと

- 検索するのは今の月の花だけ（11–12月=紅葉、1月=梅、2月=梅・菜の花、3–4月=桜・菜の花、7–8月=ひまわり、9–10月=コスモス）。
  1日最大 14 回の検索（2種×7県）。花火は 3–9 月だけ追加で 8 回。
- 取得済み URL は `sources` で除外。開花状況は上書きせず `bloom_reports` に履歴として追記。
- 検証：九州7県・花の種類・status 1–5・観測日が未来でなく30日以内。
- 「見頃」通知は **公式1件、または異なるドメイン2件の一致** を初めて満たした時だけ（毎朝の重複通知なし）。
- 花火の中止・延期は公式ドメイン以外の情報なら「確認中」にする。公式で確定した中止・延期は非公式情報で戻さない。
- 信頼度はURLから自動判定（自治体・県のドメイン=公式、地元紙・放送局=報道、X等=SNS、他=まとめ）。

### 定点観測

更新の多い公式ページは `sources` に `source_type = '定点'` で行を追加すると、毎朝 Jina Reader で取得し、
本文のハッシュが変わった時だけ AI に渡す。

```sql
insert into sources (url, source_type) values ('https://example.lg.jp/kaika.html', '定点');
```

### 自分の記録

行った時は Table Editor で `bloom_reports` に `source_rank = '自分'`、`memo` 付きで追加する（翌年の見頃予測用）。

## 注意

- Exa・OpenAI は従量課金。管理画面で利用上限を設定する。
- GitHub の定期実行は数十分遅れることがあり、60日間リポジトリ更新がないと停止する（Actions 画面で再開）。
- Supabase 無料プロジェクトは長期アクセスがないと一時停止される（毎朝の収集が動いていれば通常は問題ない）。
- 他サイトの文章・写真は保存しない。保存するのは5段階・日付・出典URLだけ。利用規約と robots.txt を守る。
