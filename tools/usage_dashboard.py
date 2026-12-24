"""How the bot is being used right now. Internal, runs on your own computer, and
only reads the database.

    uv run --with streamlit streamlit run tools/usage_dashboard.py
"""

from __future__ import annotations

import altair as alt
import pandas as pd
import psycopg
import streamlit as st

from prayer_reminder.db import database_url

BLUE = "#257de0"
KINDS = {
    "reminder_before": "Reminder, 30 minutes before",
    "reminder_start": "Reminder, at the start",
    "nightly_schedule": "Tomorrow's schedule (21:00)",
    "location_change": "Location change",
    "announcement": "Announcement",
}
EVENTS = {
    "subscribe": "Subscribed",
    "resubscribe": "Came back",
    "change_region": "Changed district",
    "unsubscribe": "Stopped",
    "blocked": "Blocked the bot",
}

QUERIES = {
    "people": """
        select count(*) filter (where s.is_active) as active,
               count(*) filter (where not s.is_active) as stopped,
               count(*) filter (where s.is_active and s.created_at > now() - interval '7 days') as new_7d,
               count(*) filter (where s.is_active and exists (
                   select 1 from app.schedule_rules r
                   where r.chat_id = s.chat_id and r.removed_at is null
                     and (r.ends_at is null or r.ends_at > now() at time zone 'Asia/Jakarta'))) as with_rules
        from app.subscriptions s""",
    # The delay leaves out announcements, which are sent by hand.
    "sending": """
        select count(*) filter (where status = 'sent') as sent,
               count(*) filter (where status = 'failed') as failed,
               percentile_cont(0.5) within group (order by extract(epoch from sent_at - scheduled_for))
                   filter (where status = 'sent' and kind <> 'announcement') as delay,
               (select max(sent_at) from app.deliveries) as last_sent
        from app.deliveries where scheduled_for between now() - interval '24 hours' and now()""",
    "places": """
        select replace(coalesce(w.kabupaten_nama, w.nama), 'Administrasi', 'Adm.') as place, count(*) as people
        from app.subscriptions s join gold.dm_wilayah w on w.wilayah_id = s.wilayah_id
        where s.is_active group by 1 order by 2 desc, 1 limit 10""",
    "kinds": """
        select kind, count(*) filter (where status = 'sent') as sent,
               count(*) filter (where status = 'failed') as failed
        from app.deliveries where scheduled_for between now() - interval '24 hours' and now()
        group by 1 order by 2 desc""",
    "events": """
        select e.created_at at time zone 'Asia/Jakarta' as at, e.event,
               concat_ws(', ', w.nama, replace(w.kabupaten_nama, 'Administrasi', 'Adm.')) as district
        from app.subscription_events e left join gold.dm_wilayah w on w.wilayah_id = e.wilayah_id
        order by e.created_at desc limit 10""",
    "jobs": """
        select distinct on (job) job, started_at at time zone 'Asia/Jakarta' as at, status, n_ok, n_failed
        from ops.ingestion_runs order by job, started_at desc""",
}


@st.cache_data(ttl=60, show_spinner="Reading the database...")
def load() -> tuple[pd.Timestamp, dict[str, pd.DataFrame]]:
    with psycopg.connect(database_url()) as conn:
        conn.read_only = True
        found = {}
        for name, sql in QUERIES.items():
            cur = conn.execute(sql)
            found[name] = pd.DataFrame(cur.fetchall(), columns=[c.name for c in cur.description])
    return pd.Timestamp.now(tz="Asia/Jakarta"), found


def ago(then: pd.Timestamp | None, now: pd.Timestamp) -> str:
    if pd.isna(then):
        return "never"
    minutes = int((now - then).total_seconds() // 60)
    if minutes < 1:
        return "just now"
    return f"{minutes} min ago" if minutes < 60 else f"{minutes // 60} h {minutes % 60} min ago"


def table(df: pd.DataFrame, **columns) -> None:
    st.dataframe(df, hide_index=True, width="stretch", column_config=columns)


st.set_page_config(page_title="Bot usage", page_icon="🕌", layout="wide")
title, button = st.columns([5, 1], vertical_alignment="bottom")
title.title("Bot usage")
if button.button("Refresh", width="stretch"):
    load.clear()
now, data = load()
people, sending = data["people"].iloc[0], data["sending"].iloc[0]
st.caption(f"As of {now:%d %b %Y, %H:%M} WIB. Last message sent {ago(sending.last_sent, now)}.")

if sending.failed:
    st.error(f"{sending.failed} messages failed in the last 24 hours.", icon="⚠️")
for job in data["jobs"].itertuples():
    if job.status in ("failed", "partial"):
        st.error(f"The last {job.job} run ended as {job.status} ({job.at:%d %b, %H:%M}).", icon="⚠️")

cards = st.columns(5)
cards[0].metric("Active subscribers", f"{people.active:,}", border=True)
cards[1].metric("Joined in the last 7 days", f"{people.new_7d:,}", border=True)
cards[2].metric("Using /schedule", f"{people.with_rules:,}", border=True)
cards[3].metric("Messages sent, 24 h", f"{sending.sent:,}", border=True)
cards[4].metric("Typical delay, 24 h", "-" if pd.isna(sending.delay) else f"{sending.delay:.1f} s", border=True)

left, right = st.columns(2, gap="large")
with left:
    st.subheader("Where active subscribers live")
    places = data["places"]
    if places.empty:
        st.info("No active subscribers.")
    else:
        base = alt.Chart(places).encode(
            x=alt.X("people:Q", axis=None, scale=alt.Scale(domainMin=0)),
            y=alt.Y("place:N", sort=None, title=None,
                    axis=alt.Axis(labelLimit=260, ticks=False, domain=False, labelPadding=8)),
            tooltip=[alt.Tooltip("place:N", title="Regency or city"), alt.Tooltip("people:Q", title="Subscribers")],
        )
        bars = base.mark_bar(color=BLUE, size=20, cornerRadiusEnd=4)
        labels = base.mark_text(align="left", dx=6, color="gray").encode(text="people:Q")
        st.altair_chart((bars + labels).properties(height=alt.Step(36)), width="stretch")
        st.caption("Home district, by regency or city. Top 10.")
with right:
    st.subheader("Messages in the last 24 hours")
    kinds = data["kinds"].assign(kind=data["kinds"]["kind"].replace(KINDS))
    table(kinds, kind="Message", sent="Sent", failed="Failed")

left, right = st.columns(2, gap="large")
when = st.column_config.DatetimeColumn("When (WIB)", format="D MMM, HH:mm")
with left:
    st.subheader("Latest subscription changes")
    table(data["events"].assign(event=data["events"]["event"].replace(EVENTS)), at=when, event="Change", district="District")
with right:
    st.subheader("Latest run of each job")
    table(data["jobs"], job="Job", at=when, status="Result", n_ok="OK", n_failed="Failed")
