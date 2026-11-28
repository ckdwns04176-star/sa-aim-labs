-- ============================================================
-- SA Labs · 배너 광고 통계 (v2.1.0)
--   Supabase Dashboard → SQL Editor → New query → 이 내용 → Run
--   프로젝트: ujnffbskudzkatskbmwc
-- ============================================================

-- 1) 지면·일자별 카운터 (앱이 하루 한 번 노출, 클릭마다 클릭을 +1)
create table if not exists public.banner_stats (
  banner_id   text        not null,
  slot        text        not null default '',
  day         date        not null default ((now() at time zone 'Asia/Seoul')::date),
  impressions bigint      not null default 0,
  clicks      bigint      not null default 0,
  updated_at  timestamptz not null default now(),
  primary key (banner_id, slot, day)
);

create index if not exists banner_stats_day_idx on public.banner_stats (day desc);

alter table public.banner_stats enable row level security;

-- 2) 앱(익명 키)이 부르는 증가 함수 — 직접 쓰기 권한은 주지 않는다
create or replace function public.banner_stat_add(
  p_banner_id text,
  p_slot      text default '',
  p_event     text default 'impression',
  p_count     integer default 1
) returns void
language plpgsql
security definer
set search_path = public
as $$
declare
  v_day date := (now() at time zone 'Asia/Seoul')::date;
  v_id  text := left(coalesce(btrim(p_banner_id), ''), 64);
  v_slot text := left(coalesce(btrim(p_slot), ''), 24);
  v_cnt integer := greatest(1, least(coalesce(p_count, 1), 50));
  v_imp bigint := 0;
  v_clk bigint := 0;
begin
  if v_id = '' then
    return;
  end if;
  if coalesce(p_event, 'impression') = 'click' then
    v_clk := v_cnt;
  else
    v_imp := v_cnt;
  end if;
  insert into public.banner_stats as b (banner_id, slot, day, impressions, clicks, updated_at)
  values (v_id, v_slot, v_day, v_imp, v_clk, now())
  on conflict (banner_id, slot, day) do update
    set impressions = b.impressions + excluded.impressions,
        clicks      = b.clicks + excluded.clicks,
        updated_at  = now();
end;
$$;

-- 3) /admin 리포트 — 관리자 이메일로 로그인한 토큰만 값을 본다
create or replace function public.banner_stats_report(p_days integer default 30)
returns table (
  banner_id   text,
  slot        text,
  days        bigint,
  impressions bigint,
  clicks      bigint,
  last_at     timestamptz
)
language sql
security definer
set search_path = public
as $$
  select b.banner_id,
         b.slot,
         count(*)::bigint          as days,
         sum(b.impressions)::bigint as impressions,
         sum(b.clicks)::bigint      as clicks,
         max(b.updated_at)          as last_at
  from public.banner_stats b
  where (auth.jwt() ->> 'email') = 'ckdwns04176@gmail.com'
    and (coalesce(p_days, 0) <= 0
         or b.day >= ((now() at time zone 'Asia/Seoul')::date - (p_days - 1)))
  group by b.banner_id, b.slot
  order by sum(b.impressions) desc, b.banner_id asc
$$;

-- 4) 권한 — 앱은 함수만, 테이블 직접 접근은 막는다
grant execute on function public.banner_stat_add(text, text, text, integer) to anon, authenticated;
grant execute on function public.banner_stats_report(integer) to authenticated;
revoke all on public.banner_stats from anon;
revoke all on public.banner_stats from authenticated;

-- 5) 확인
select 'banner_stats ready' as status,
       (select count(*) from public.banner_stats) as rows;
