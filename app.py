"""
NFL Prop Edge Finder website: top picks across the NFL, plus a page per game.
The full slate refreshes every REFRESH_HOURS. Single games can be updated by button.
"""
import datetime as dt
import html
import inspect
import os
import threading
import time
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

import prop_edge_finder as pef

st.set_page_config(page_title="NFL Prop Edge Finder", page_icon="🏈", layout="wide")


def secret(name, default=""):
    try:
        return st.secrets[name]
    except Exception:
        return os.environ.get(name, default)


pef.ODDS_KEY = secret("ODDS_API_KEY")
REFRESH_HOURS = float(secret("REFRESH_HOURS", 168))  # weekly leaves credits for game updates
DAILY_UPDATES, GAME_WAIT_HOURS = 3, 6                # limits, since there is no password
EASTERN = ZoneInfo("America/New_York")
NAMES = {"player_pass_yds": "Passing yards", "player_pass_tds": "Passing TDs",
         "player_rush_yds": "Rushing yards", "player_reception_yds": "Receiving yards",
         "player_receptions": "Receptions"}

st.markdown("""<style>
@import url('https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@600;800&display=swap');
h1,h2,h3 {font-family:'Barlow Condensed',sans-serif !important}
.block-container {max-width:1100px}
.hero {background:repeating-linear-gradient(90deg,#14532d 0 80px,#166534 80px 160px);
  color:#fff;padding:2rem;border-radius:16px;border-bottom:6px solid #facc15}
.hero h1 {color:#fff;margin:0;padding:0;font-size:3.2rem;text-transform:uppercase}
.card {background:#0f1f17;color:#f8fafc;border:1px solid #2f5d43;border-top:5px solid #facc15;
  border-radius:14px;padding:1.1rem;margin-bottom:1rem;min-height:215px}
.card .who {font:800 1.7rem 'Barlow Condensed',sans-serif}
.card .muted {color:#a7b8ad;font-size:.85rem}
.tag {display:inline-block;padding:.15rem .7rem;border-radius:99px;font-weight:700;margin:.5rem 0}
.over {background:#4ade80;color:#052e16} .under {background:#60a5fa;color:#0b1f3a}
.edge {font:800 2.4rem 'Barlow Condensed',sans-serif;color:#facc15}
div.stButton > button {width:100%;border-radius:12px;padding:.8rem;border:1px solid #2f5d43}
div.stButton > button p {white-space:pre-line}
</style>
<div class="hero"><h1>🏈 NFL Prop Edge Finder</h1>
<div>FanDuel player props compared with recent form, matchup history and injuries.</div></div>
""", unsafe_allow_html=True)

if "event_ids" not in inspect.signature(pef.find_edges).parameters:
    st.error("prop_edge_finder.py is out of date. Replace it in GitHub, then reboot the app.")
    st.stop()
if not pef.ODDS_KEY:
    st.error("ODDS_API_KEY is missing from Secrets.")
    st.stop()


@st.cache_resource
def store_v6():
    return {"rows": [], "when": None, "tried": None, "failed": False, "error": "",
            "credits": None, "updates": [], "game_pulled": {}, "lock": threading.Lock()}


@st.cache_data(ttl=3600, show_spinner=False)
def injuries():
    return pef.get_injuries()


@st.cache_data(ttl=1800, show_spinner=False)
def games():
    return pef.list_games()


def pull(s, event_id=None):
    """Background pull of every game, or just one. No st. calls here."""
    try:
        rows, _, _ = pef.find_edges(min_edge=0.02, max_gap=99, log=lambda m: None,
                                    event_ids=[event_id] if event_id else None)
        now = dt.datetime.now(EASTERN)
        if event_id:
            s["rows"] = [r for r in s["rows"] if r["event_id"] != event_id] + rows
            s["game_pulled"][event_id] = now
        else:
            s["rows"], s["when"], s["failed"], s["game_pulled"] = rows, now, False, {}
        s["error"] = ""
    except Exception as e:
        if not event_id:
            s["failed"] = True
        # Never show the raw error: it can contain your API key.
        code = getattr(getattr(e, "response", None), "status_code", None)
        s["error"] = ("The Odds API rejected the request. Check your key and remaining credits."
                      if code == 401 else f"The last pull failed ({code or type(e).__name__}).")
    finally:
        s["credits"] = pef.STATS.get("credits left", s["credits"])
        s["lock"].release()


def start(s, event_id=None):
    if s["lock"].acquire(blocking=False):
        if not event_id:
            s["tried"] = dt.datetime.now(EASTERN)
        threading.Thread(target=pull, args=(s, event_id), daemon=True).start()


def cards(picks):
    good = [r for r in picks if not (r.get("adjust") or {}).get("unresolved")][:3]
    for col, r in zip(st.columns(3), good):
        flag = f"⚠️ {r['status']}" if r["status"] else ("⚠️ Check news" if r["edge"] > .2 else "")
        col.markdown(f"""<div class="card"><div class="who">{html.escape(r['player'])}</div>
<div class="muted">{NAMES[r['market']]} · vs {html.escape(str(r['opponent']))}</div>
<span class="tag {r['side'].lower()}">{r['side']} {r['line']} ({r['odds']:+d})</span>
<div><span class="edge">{r['edge']:.1%}</span> edge</div>
<div class="muted">Projection {r['projection']:.1f} {flag}</div></div>""", unsafe_allow_html=True)


def details(picks, report):
    table, why = st.tabs(["All picks", "Why the lines look off"])
    with table:
        st.dataframe(pd.DataFrame([{
            "Player": r["player"], "Stat": NAMES[r["market"]], "Pick": f"{r['side']} {r['line']}",
            "Odds": r["odds"], "Projection": r["projection"], "Edge": r["edge"] * 100,
            "Injury": r["status"]} for r in picks]), hide_index=True, width="stretch",
            column_config={"Edge": st.column_config.ProgressColumn(format="%.1f%%", min_value=0, max_value=30),
                           "Odds": st.column_config.NumberColumn(format="%+d"),
                           "Projection": st.column_config.NumberColumn(format="%.1f")})
    with why:
        for r in picks[:10]:
            with st.expander(f"{r['player']}: {r['side']} {r['line']} {NAMES[r['market']].lower()}"):
                st.markdown("\n".join(f"- {t}" for t in pef.explain(r, report)))


s = store_v6()
now = dt.datetime.now(EASTERN)
hours = 1 if s["failed"] else REFRESH_HOURS if s["rows"] else 3
if not s["tried"] or now - s["tried"] >= dt.timedelta(hours=hours):
    start(s)
busy = s["lock"].locked()
if busy:
    st.info("Pulling lines. This page updates by itself.")
    st.caption(" · ".join(f"{k}: {v}" for k, v in dict(pef.STATS).items()))
if s["error"]:
    st.error(s["error"])

try:
    report = injuries()
except Exception:
    report = None
    st.warning("Injury data couldn't be loaded. Check injuries before trusting any pick.")
try:
    slate = games()
except Exception:
    slate = []
    st.warning("Couldn't load the game list.")

c1, c2 = st.columns([1, 2])
search = c1.text_input("Search for a player")
market = c2.pills("Stat", ["All"] + list(NAMES.values()), default="All") or "All"
with st.expander("More filters"):
    min_edge = st.slider("Minimum edge (%)", 3, 30, 5)
    max_gap = st.slider("Max gap between line and projection (%)", 10, 100, 35)

now_utc = pd.Timestamp.now(tz="UTC")
view = []
for r in s["rows"]:
    own = pef.injury_context(r, report)[0] if report else None
    status = own["status"] if own else ""
    if (pd.Timestamp(r["kickoff"]) > now_utc and status not in pef.SIT
            and r["edge"] * 100 >= min_edge and r["gap"] * 100 <= max_gap
            and market in ("All", NAMES[r["market"]]) and search.lower() in r["player"].lower()):
        view.append({**r, "status": status})
view.sort(key=lambda r: r["edge"], reverse=True)

st.header("Top 3 across the NFL")
if view:
    cards(view)
else:
    st.info("No picks to show yet, or nothing matches your filters.")
if s["when"]:
    st.caption(f"Full slate pulled {s['when']:%a %b %d, %I:%M %p} ET"
               + (f" · {s['credits']} credits left" if s["credits"] else ""))

st.header("Pick a game")
slate = [g for g in slate if pd.Timestamp(g["commence_time"]) > now_utc]
cols = st.columns(3)
for i, g in enumerate(slate):
    kick = pd.Timestamp(g["commence_time"]).tz_convert(EASTERN)
    n = sum(r["event_id"] == g["id"] for r in view)
    label = f"{g['away_team']} @ {g['home_team']}\n{kick:%a %b %d, %I:%M %p} · {n} picks"
    if cols[i % 3].button(label, key=g["id"]):
        st.session_state["game"] = g["id"]

game = next((g for g in slate if g["id"] == st.session_state.get("game")), None)
if game:
    st.header(f"{game['away_team']} @ {game['home_team']}")
    picks = [r for r in view if r["event_id"] == game["id"]]
    last = s["game_pulled"].get(game["id"]) or s["when"]
    s["updates"] = [t for t in s["updates"] if now - t < dt.timedelta(days=1)]
    fresh = last is not None and now - last < dt.timedelta(hours=GAME_WAIT_HOURS)
    a, b = st.columns(2)
    if a.button("Update this game (up to 5 credits)",
                disabled=busy or fresh or len(s["updates"]) >= DAILY_UPDATES):
        s["updates"].append(now)
        start(s, game["id"])
        st.rerun()
    if b.button("Close game"):
        del st.session_state["game"]
        st.rerun()
    if last:
        st.caption(f"These lines are from {last:%a %I:%M %p} ET. Updates unlock after "
                   f"{GAME_WAIT_HOURS} hours, up to {DAILY_UPDATES} a day.")
    if picks:
        cards(picks)
        details(picks, report)
    else:
        st.info("No picks for this game with these filters.")
elif view:
    st.header("Every pick")
    details(view, report)

st.caption("A research tool, not betting advice. The model is untested.")
if busy:
    time.sleep(8)
    st.rerun()
