"""
NFL Prop Edge Finder website. No password: it refreshes itself when a visitor
arrives and the data is older than REFRESH_HOURS (set in Streamlit Secrets).
"""
import datetime as dt
import os
import threading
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
# 120 hours keeps a full NFL slate roughly inside the free 500 credits a month.
REFRESH_HOURS = float(secret("REFRESH_HOURS", 120))
EASTERN = ZoneInfo("America/New_York")
NAMES = {
    "player_pass_yds": "Passing yards",
    "player_pass_tds": "Passing TDs",
    "player_rush_yds": "Rushing yards",
    "player_reception_yds": "Receiving yards",
    "player_receptions": "Receptions",
}


@st.cache_resource
def store_v3():
    """Latest results, shared by every visitor."""
    return {"rows": [], "when": None, "tried": None, "failed": False, "error": "", "stats": {}, "lock": threading.Lock()}


@st.cache_data(ttl=3600, show_spinner=False)
def injuries():
    return pef.get_injuries()


def refresh_if_stale(s):
    if s["lock"].locked():
        st.info("New lines are still being pulled. Reload in a few minutes.")
        if not s["rows"]:
            st.stop()
        return
    now = dt.datetime.now(EASTERN)
    # Retry soon after a failure or an empty pull.
    hours = 1 if s["failed"] else REFRESH_HOURS if s["rows"] else 3
    if s["tried"] and now - s["tried"] < dt.timedelta(hours=hours):
        return
    if not s["lock"].acquire(blocking=False):
        st.info("New lines are being pulled right now. Reload in a few minutes.")
        return
    try:
        s["tried"] = now
        with st.spinner("Pulling fresh lines and player history. This takes a few minutes..."):
            rows, _, _ = pef.find_edges(min_edge=0.02, max_gap=99, log=lambda m: None)
        s["rows"], s["when"], s["failed"], s["error"] = rows, now, False, ""
    except Exception as e:
        s["failed"] = True
        # Never show the raw error: it can contain your API key.
        print("Refresh failed:", type(e).__name__)
        code = getattr(getattr(e, "response", None), "status_code", None)
        reason = {401: "The Odds API rejected the request: check your key and remaining credits.",
                  429: "The Odds API says requests are coming too fast."}.get(code)
        s["error"] = reason or f"{type(e).__name__}" + (f" (code {code})" if code else "")
    finally:
        s["stats"] = dict(pef.STATS)
        s["lock"].release()


st.markdown("""<style>
@import url('https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@700&display=swap');
h1, h2, h3 { font-family: 'Barlow Condensed', sans-serif !important; }
.block-container { max-width: 1100px; }
.hero { background: #14532d; color: #fff; padding: 1.5rem; border-radius: 6px;
        border-bottom: 6px solid #facc15; margin-bottom: 1rem; }
.hero h1 { color: #fff; margin: 0; padding: 0; font-size: 2.8rem; }
.hero p { margin: .3rem 0 0; }
</style>
<div class="hero"><h1>NFL Prop Edge Finder</h1>
<p>Where FanDuel player props disagree most with recent form and matchup history.</p></div>
""", unsafe_allow_html=True)

s = store_v3()
if not pef.ODDS_KEY:
    st.error("ODDS_API_KEY is missing from Secrets.")
    st.stop()
refresh_if_stale(s)

# Drop games that have already kicked off.
now_utc = pd.Timestamp.now(tz="UTC")
rows = [r for r in s["rows"] if pd.Timestamp(r["kickoff"]) > now_utc]
try:
    report = injuries()
except Exception:
    report = None
    st.warning("Injury data couldn't be loaded. Check injuries before trusting any pick.")

# Hide players who are unlikely to play, and note each pick's own status.
kept = []
for r in rows:
    own = pef.injury_context(r, report)[0] if report else None
    if not own or own["status"] not in pef.SIT:
        kept.append({**r, "status": own["status"] if own else ""})
rows = kept

if not rows:
    if s["error"]:
        st.error(f"The last pull failed. {s['error']} It will retry after an hour.")
    else:
        st.info("The last pull produced no upcoming picks. The site will retry after 3 hours.")
    st.write("Details from the last pull:", s["stats"])
    st.stop()

st.caption(f"Lines pulled {s['when']:%a %b %d, %I:%M %p} ET. Check the current price on FanDuel.")

search = st.text_input("Search for a player", placeholder="Player name")
market = st.pills("Stat", ["All"] + list(NAMES.values()), default="All") or "All"
with st.expander("More filters"):
    min_edge = st.slider("Minimum edge (%)", 3, 30, 5)
    max_gap = st.slider("Max gap between line and projection (%)", 10, 100, 35,
                        help="Big gaps often mean injury or role news the model can't see.")

view = [r for r in rows
        if r["edge"] * 100 >= min_edge and r["gap"] * 100 <= max_gap
        and market in ("All", NAMES[r["market"]])
        and search.lower() in r["player"].lower()]

if not view:
    st.info("Nothing matches. Try a lower minimum edge or a different stat.")
    st.stop()

st.subheader("Biggest gaps")
for col, r in zip(st.columns(3), view[:3]):
    with col.container(border=True):
        st.markdown(f"### {r['player']}")
        st.markdown(f"**{r['side']} {r['line']}** {NAMES[r['market']].lower()} at {r['odds']:+d}")
        st.metric("Edge", f"{r['edge']:.1%}")
        st.caption(f"Projection {r['projection']:.1f} against {r['opponent']}")
        if r["status"]:
            st.warning(f"Listed as {r['status'].lower()}")

st.subheader("Why the lines look off")
st.caption("Possible reasons based on stats and injuries. FanDuel doesn't publish why it sets a line.")
for r in view[:15]:
    with st.expander(f"{r['player']}: {r['side']} {r['line']} {NAMES[r['market']].lower()} "
                     f"({r['edge']:.1%} edge)"):
        st.markdown("\n".join(f"- {t}" for t in pef.explain(r, report)))

st.subheader(f"All {len(view)} picks")
table = pd.DataFrame([{
    "Player": r["player"], "Stat": NAMES[r["market"]], "Pick": f"{r['side']} {r['line']}",
    "Odds": r["odds"], "Projection": r["projection"], "Edge": r["edge"] * 100,
    "EV per $1": r["ev"], "Opponent": r["opponent"], "Games vs opp": r["games_vs_opp"],
    "Injury": r["status"],
} for r in view])
st.dataframe(table, hide_index=True, width="stretch", column_config={
    "Edge": st.column_config.ProgressColumn(format="%.1f%%", min_value=0, max_value=30),
    "Odds": st.column_config.NumberColumn(format="%+d"),
    "Projection": st.column_config.NumberColumn(format="%.1f"),
    "EV per $1": st.column_config.NumberColumn(format="%.2f"),
})

st.caption("A research tool, not betting advice. The model is untested, and big edges "
           "usually mean it's missing something.")
