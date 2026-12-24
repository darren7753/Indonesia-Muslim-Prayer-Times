-- One-time locations ("26 Dec 18:00 to 27 Dec 10:00") next to the recurring ones.
-- A row is one or the other. The times are local to the district, like start_time
-- and end_time. ends_at is not included.
alter table app.schedule_rules
    add column if not exists starts_at timestamp,
    add column if not exists ends_at   timestamp,
    alter column days       drop not null,
    alter column start_time drop not null,
    alter column end_time   drop not null;
alter table app.schedule_rules drop constraint if exists schedule_rules_kind_check;
alter table app.schedule_rules add constraint schedule_rules_kind_check check (
    (num_nonnulls(days, start_time, end_time) = 3 and num_nonnulls(starts_at, ends_at) = 0)
    or (num_nonnulls(days, start_time, end_time) = 0 and num_nonnulls(starts_at, ends_at) = 2 and starts_at < ends_at)
);
