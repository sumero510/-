-- 九州花カレンダー：Supabase SQL Editor で一度だけ実行する
-- 書き込みは GitHub Actions の service_role キーのみ（RLS をバイパス）
-- Streamlit 画面は anon / publishable キーで読み取りのみ

create table if not exists spots (
  id bigint generated always as identity primary key,
  name text not null,
  prefecture text not null check (prefecture in
    ('福岡県','佐賀県','長崎県','熊本県','大分県','宮崎県','鹿児島県')),
  city text not null default '',
  latitude double precision, longitude double precision,
  admission_fee text, parking text, official_url text,
  unique (name, city)
);

create table if not exists spot_flowers (
  spot_id bigint references spots(id) on delete cascade,
  flower_type text not null check (flower_type in
    ('梅','桜','菜の花','ひまわり','コスモス','紅葉')),
  usual_start text, usual_end text,  -- 例 '03-25'
  primary key (spot_id, flower_type)
);

create table if not exists bloom_reports (
  id bigint generated always as identity primary key,
  spot_id bigint references spots(id) on delete cascade,
  flower_type text not null,
  status smallint not null check (status between 1 and 5),
  observed_date date not null, source_url text,
  source_rank text check (source_rank in ('公式','報道','まとめ','SNS','自分')),
  memo text,  -- 自分の記録用
  created_at timestamptz default now()
);
create index if not exists bloom_reports_spot_idx
  on bloom_reports (spot_id, flower_type, observed_date desc);

create table if not exists events (
  id bigint generated always as identity primary key,
  name text not null, event_date date not null,
  prefecture text not null, venue text,
  latitude double precision, longitude double precision,
  shots integer,
  status text not null default '開催予定'
    check (status in ('開催予定','確認中','中止','延期','終了')),
  official_url text, source_url text,
  updated_at timestamptz default now(),
  unique (name, event_date)
);

create table if not exists sources (
  url text primary key,
  source_type text,          -- '検索' = Exa で取得済み / '定点' = 毎朝ハッシュ比較
  last_fetched_at timestamptz, last_hash text
);

-- スポットごと・花ごとの最新状況
create or replace view latest_bloom with (security_invoker = true) as
select distinct on (r.spot_id, r.flower_type)
  r.spot_id, r.flower_type, r.status, r.observed_date, r.source_url, r.source_rank,
  s.name, s.prefecture, s.city, s.latitude, s.longitude, s.official_url
from bloom_reports r join spots s on s.id = r.spot_id
order by r.spot_id, r.flower_type, r.observed_date desc, r.created_at desc;

-- 画面用：報告がまだ無い手入力スポットも出すため spot_flowers を起点に結合
create or replace view bloom_overview with (security_invoker = true) as
select s.id as spot_id, s.name, s.prefecture, s.city, s.latitude, s.longitude,
  s.official_url, s.admission_fee, s.parking,
  f.flower_type, f.usual_start, f.usual_end,
  l.status, l.observed_date, l.source_url, l.source_rank
from spot_flowers f
join spots s on s.id = f.spot_id
left join latest_bloom l on l.spot_id = f.spot_id and l.flower_type = f.flower_type;

-- RLS：誰でも読めるが書けない（書き込みは service_role のみ）
alter table spots enable row level security;
alter table spot_flowers enable row level security;
alter table bloom_reports enable row level security;
alter table events enable row level security;
alter table sources enable row level security;  -- policy 無し＝anon からは見えない

drop policy if exists read_all on spots;
drop policy if exists read_all on spot_flowers;
drop policy if exists read_all on bloom_reports;
drop policy if exists read_all on events;
create policy read_all on spots for select using (true);
create policy read_all on spot_flowers for select using (true);
create policy read_all on bloom_reports for select using (true);
create policy read_all on events for select using (true);
