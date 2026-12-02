-- ============================================================
-- SA Labs · 선택 재조회 OCR 피드백 (v2.2.7)
--   Supabase Dashboard → SQL Editor → New query → 이 내용 → Run
--   프로젝트: ujnffbskudzkatskbmwc
--
-- 앱은 사용자가 매치 보드에서 [선택 재조회] 로 닉네임을 **고쳐** 넥슨 조회에
-- 성공한 칸만, 그 칸의 크롭 JPEG(base64)과 정답·OCR 원문을 익명으로 보냅니다.
-- 사용자 식별자(계정·내 닉네임·파일 경로)는 저장하지 않습니다.
--
-- ※ 테이블 직접 쓰기 권한은 주지 않고, security definer 함수로만 넣습니다
--   (배너 통계 banner_stats 와 같은 방식).
-- ============================================================

create table if not exists public.ocr_feedback (
  id          bigserial   primary key,
  created_at  timestamptz not null default now(),
  app_version text        not null default '',
  layout      text        not null default '',   -- match10 / lobby
  team        text        not null default '',   -- ours / theirs
  slot        integer     not null default 0,
  name        text        not null,              -- 정답 (넥슨 API 로 확인된 닉네임)
  ocr_text    text        not null default '',   -- 앱이 읽었던 글자
  width       integer     not null default 0,
  height      integer     not null default 0,
  image_b64   text        not null default '',   -- 크롭 JPEG
  image_sha   text        not null default '',   -- 같은 그림 중복 방지
  image_bytes integer     not null default 0
);

create index if not exists ocr_feedback_created_idx on public.ocr_feedback (created_at desc);
create unique index if not exists ocr_feedback_sha_idx on public.ocr_feedback (image_sha);

alter table public.ocr_feedback enable row level security;

-- 앱(익명 키)이 부르는 추가 함수 — 직접 insert/select 권한은 없다
create or replace function public.ocr_feedback_add(
  p_name        text,
  p_ocr_text    text default '',
  p_image_b64   text default '',
  p_image_sha   text default '',
  p_layout      text default '',
  p_team        text default '',
  p_slot        integer default 0,
  p_width       integer default 0,
  p_height      integer default 0,
  p_app_version text default ''
) returns void
language plpgsql
security definer
set search_path = public
as $$
declare
  v_name  text := left(coalesce(btrim(p_name), ''), 24);
  v_ocr   text := left(coalesce(btrim(p_ocr_text), ''), 24);
  v_img   text := coalesce(p_image_b64, '');
  v_sha   text := left(coalesce(btrim(p_image_sha), ''), 64);
begin
  -- 정답이 없거나 그림이 비었거나 크면 버린다 (남용·오류 방지)
  if v_name = '' or v_img = '' then
    return;
  end if;
  if length(v_img) > 200000 then
    return;
  end if;
  insert into public.ocr_feedback as f
    (app_version, layout, team, slot, name, ocr_text, width, height,
     image_b64, image_sha, image_bytes)
  values
    (left(coalesce(p_app_version, ''), 16),
     left(coalesce(p_layout, ''), 16),
     left(coalesce(p_team, ''), 8),
     greatest(0, least(coalesce(p_slot, 0), 20)),
     v_name, v_ocr,
     greatest(0, least(coalesce(p_width, 0), 20000)),
     greatest(0, least(coalesce(p_height, 0), 20000)),
     v_img, v_sha,
     (length(v_img) * 3) / 4)
  on conflict (image_sha) do nothing;
end;
$$;

revoke all on function public.ocr_feedback_add(text, text, text, text, text, text, integer, integer, integer, text) from public;
grant execute on function public.ocr_feedback_add(text, text, text, text, text, text, integer, integer, integer, text) to anon, authenticated;

-- (선택) 확인용 — 관리자만 볼 수 있게 service_role 로만 조회한다.
--   select count(*) from public.ocr_feedback;
--   select name, ocr_text, layout, created_at
--     from public.ocr_feedback order by created_at desc limit 20;
