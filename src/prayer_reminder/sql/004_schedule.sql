-- Extra locations by weekday and time. The subscription's district is the
-- "home" district; a rule replaces it for the prayer times inside its window.
-- Rows are never deleted (removed_at is set), so the history is kept.
create table if not exists app.schedule_rules (
    id          bigint generated always as identity primary key,
    chat_id     bigint      not null,
    wilayah_id  integer     not null,
    days        smallint[]  not null check (cardinality(days) > 0 and days <@ '{1,2,3,4,5,6,7}'),  -- ISO, 1 = Monday
    start_time  time        not null,
    end_time    time        not null,  -- earlier than start = runs past midnight; equal = 24 hours
    created_at  timestamptz not null default now(),
    removed_at  timestamptz
);
create index if not exists schedule_rules_chat on app.schedule_rules (chat_id) where removed_at is null;

-- 'announcement': release notes sent with `prayer-reminder announce`.
-- 'location_change': a /schedule window started or ended.
-- init-db re-runs every file, so add new kinds to this list, not in a later file.
alter table app.deliveries drop constraint if exists deliveries_kind_check;
alter table app.deliveries add constraint deliveries_kind_check
    check (kind in ('reminder_before', 'reminder_start', 'nightly_schedule', 'announcement', 'location_change'));
