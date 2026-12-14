-- Module 2: a daily allowance of briefs the server refused (spec FR2.2.1, FR2.8.5).
--
-- A brief that fails the rule checks, or that the AI's check of a new outline
-- judges unusable (needs_clarification or rejected), is counted as one
-- ai_usage row of kind and bucket 'invalid_brief'. It uses no generation. The
-- row has gemini_requests = 0, so it never counts toward the project guard by
-- itself; the AI-judged case already has its refunded outline row, whose
-- Gemini requests do count. Same window (midnight Pacific) and the same lock as
-- reserve_ai_quota, so the limit resets with the other daily limits.
--
-- Only adds what the counter needs: the new kind and bucket, and one function.

alter table public.ai_usage drop constraint ai_usage_kind_check;
alter table public.ai_usage add constraint ai_usage_kind_check
  check (kind in ('outline', 'script', 'import_script', 'refine', 'points', 'invalid_brief'));

alter table public.ai_usage drop constraint ai_usage_bucket_check;
alter table public.ai_usage add constraint ai_usage_bucket_check
  check (bucket in ('generation', 'refine', 'invalid_brief'));

alter table public.ai_usage add constraint ai_usage_invalid_brief_check
  check ((kind = 'invalid_brief') = (bucket = 'invalid_brief'));

-- Counts one refused brief and returns its ai_usage id, or raises 'user_quota'
-- when the user has already sent p_limit of them since p_window_start.
create or replace function public.record_invalid_brief(
  p_user uuid,
  p_limit integer,
  p_window_start timestamptz
)
returns bigint
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_used integer;
  v_id bigint;
begin
  -- The same lock as reserve_ai_quota: two tabs can't both take the last one.
  perform pg_advisory_xact_lock(hashtext('intellispeak.reserve_ai_quota'));

  select count(*) into v_used
  from public.ai_usage
  where user_id = p_user and bucket = 'invalid_brief' and counted and created_at >= p_window_start;

  if v_used >= p_limit then
    raise exception 'user_quota' using errcode = 'P0001', hint = 'The user''s daily invalid briefs are used up.';
  end if;

  insert into public.ai_usage (user_id, kind, bucket, status, gemini_requests)
  values (p_user, 'invalid_brief', 'invalid_brief', 'ok', 0)
  returning id into v_id;

  return v_id;
end;
$$;

revoke execute on function public.record_invalid_brief(uuid, integer, timestamptz) from public, anon, authenticated;
grant execute on function public.record_invalid_brief(uuid, integer, timestamptz) to service_role;
