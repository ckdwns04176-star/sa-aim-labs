-- ============================================================
-- SA Labs · 유저별 넥슨 API 조회 횟수 (v2.2.9)
--   Supabase Dashboard → SQL Editor → New query → 이 내용 → Run
--   프로젝트: ujnffbskudzkatskbmwc
-- ============================================================

-- 1) 사용자별 오늘/누적 카운터 (사용자당 한 줄)
create table if not exists public.user_api_usage (
  user_id    uuid        primary key references auth.users (id) on delete cascade,
  day        date        not null default ((now() at time zone 'Asia/Seoul')::date),
  today      bigint      not null default 0,
  total      bigint      not null default 0,
  updated_at timestamptz not null default now()
);

alter table public.user_api_usage enable row level security;

-- 2) 앱이 부르는 증가 함수 — auth.uid() 로 **본인 행만** 오른다
--    p_count 는 앱이 한 동작(전적 최신화·스카우팅·F8·선택 재조회)에서 쓴 호출 수
create or replace function public.user_api_usage_bump(p_count integer default 1)
returns void
language plpgsql
security definer
set search_path = public
as $$
declare
  v_uid uuid := auth.uid();
  v_day date := (now() at time zone 'Asia/Seoul')::date;
  v_cnt integer := greatest(1, least(coalesce(p_count, 1), 100));
begin
  if v_uid is null then
    return;                     -- 로그인 전(익명 키)은 기록하지 않는다
  end if;
  insert into public.user_api_usage as u (user_id, day, today, total, updated_at)
  values (v_uid, v_day, v_cnt, v_cnt, now())
  on conflict (user_id) do update
    set today      = case when u.day = excluded.day then u.today + excluded.today else excluded.today end,
        total      = u.total + excluded.total,
        day        = excluded.day,
        updated_at = now();
end;
$$;

-- 3) 권한 — 로그인 사용자만 함수 실행, 테이블 직접 접근은 막는다
grant execute on function public.user_api_usage_bump(integer) to authenticated;
revoke all on public.user_api_usage from anon;
revoke all on public.user_api_usage from authenticated;

-- 4) 확인 — 운영자는 SQL Editor(서비스 롤)에서 그대로 볼 수 있다
-- select u.user_id, p.email, u.day, u.today, u.total
--   from public.user_api_usage u
--   left join auth.users p on p.id = u.user_id
--  order by u.today desc;
select 'user_api_usage ready' as status,
       (select count(*) from public.user_api_usage) as rows;
