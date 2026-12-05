-- Module 2, Phase 7 follow-up: slide images in the import script (spec 7.2).
--
--   * ai_usage.images_sent: how many slide images the import script's request
--     carried (0 when it went as text only, or for every other kind), next to
--     the real input_tokens Gemini reported, so the free-plan cost of images
--     can be checked. The backend sends it only for import_script rows.
--
-- ai_usage stays service-role only (no policies, no grants), as before.

alter table public.ai_usage
  add column if not exists images_sent smallint not null default 0
    constraint ai_usage_images_sent_check check (images_sent between 0 and 20);

comment on column public.ai_usage.images_sent is
  'Slide images sent inline with an import_script request (IMPORT_IMAGES_MAX caps it at 20).';
