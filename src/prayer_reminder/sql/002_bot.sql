-- Every subscription change the bot makes, append-only. app.subscriptions
-- holds the current state; this table keeps the history for analysis
-- (sign-ups over time, churn, which regions people move between).
create table if not exists app.subscription_events (
    id           bigint generated always as identity primary key,
    chat_id      bigint      not null,
    event        text        not null check (event in ('subscribe', 'change_region', 'resubscribe', 'unsubscribe')),
    wilayah_id   integer,
    via          text        check (via in ('picker', 'location')),
    created_at   timestamptz not null default now()
);
create index if not exists subscription_events_chat
    on app.subscription_events (chat_id, created_at);
