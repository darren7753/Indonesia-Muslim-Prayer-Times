-- One row per message the sender sends (or tries to send). The unique key
-- makes sending idempotent: a reminder is claimed by inserting its row
-- first, so a restart or a second process can't send it twice.
-- sent_at - scheduled_for gives delivery lag.
create table if not exists app.deliveries (
    id             bigint generated always as identity primary key,
    chat_id        bigint      not null,
    kind           text        not null check (kind in ('reminder_before', 'reminder_start', 'nightly_schedule')),
    ref            text        not null,   -- jadwal_key for reminders, the schedule's date for nightly_schedule
    wilayah_id     integer     not null,
    scheduled_for  timestamptz not null,
    status         text        not null default 'pending' check (status in ('pending', 'sent', 'failed')),
    attempts       integer     not null default 1,
    error          text,
    sent_at        timestamptz,
    created_at     timestamptz not null default now(),
    unique (chat_id, kind, ref)
);
create index if not exists deliveries_scheduled on app.deliveries (scheduled_for);

-- 'blocked': the user blocked the bot, so the sender deactivated them.
alter table app.subscription_events drop constraint if exists subscription_events_event_check;
alter table app.subscription_events add constraint subscription_events_event_check
    check (event in ('subscribe', 'change_region', 'resubscribe', 'unsubscribe', 'blocked'));
