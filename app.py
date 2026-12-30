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

import checks
import prop_edge_finder as pef

st.set_page_config(page_title="NFL Prop Edge Finder", page_icon="🏈", layout="wide", initial_sidebar_state="expanded")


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
.stApp {background:radial-gradient(circle at 10% 0%,#4c1d95 0,transparent 45%),
  radial-gradient(circle at 95% 20%,#0e7490 0,transparent 40%),#0b0b23}
h1,h2,h3 {font-family:'Barlow Condensed',sans-serif !important;text-transform:uppercase}
.block-container {max-width:1100px}
.hero {background:linear-gradient(110deg,#ff2e88,#ff8a00 55%,#ffd600);color:#16062b;
  padding:2rem;border-radius:22px;font-weight:600;box-shadow:0 12px 40px #ff2e8855}
.hero h1 {color:#16062b;margin:0;padding:0;font-size:3.4rem}
.card {background:#fff;color:#14142b;border-radius:18px;padding:1.1rem;margin-bottom:1rem;
  min-height:215px;border-top:8px solid #ff2e88;box-shadow:0 10px 30px #0007}
.card .who {font:800 1.8rem 'Barlow Condensed',sans-serif}
.card .muted {color:#55557a;font-size:.85rem}
.tag {display:inline-block;padding:.2rem .8rem;border-radius:99px;font-weight:800;margin:.5rem 0}
.over {background:#b6ff3b;color:#14300a} .under {background:#29e3ff;color:#062a3a}
.edge {font:800 2.5rem 'Barlow Condensed',sans-serif;color:#e0006c}
.match {display:flex;align-items:center;justify-content:space-between;border-radius:20px 20px 0 0;
  padding:1.1rem;border:2px solid #ffffff55;color:#fff;text-shadow:0 2px 6px #000}
.team {width:42%;text-align:center;font:800 1.35rem 'Barlow Condensed',sans-serif;text-transform:uppercase}
.logo {width:86px;height:86px;margin:0 auto .5rem;border-radius:50%;background:#fff;
  display:flex;align-items:center;justify-content:center;box-shadow:0 6px 18px #0008}
.logo img {width:72px;height:72px}
.vs {font:800 1.6rem 'Barlow Condensed',sans-serif}
.kick {background:#fff;color:#14142b;text-align:center;font-weight:700;padding:.45rem;
  border-radius:0 0 20px 20px;margin-bottom:.5rem}
div.stButton > button {width:100%;border-radius:99px;font-weight:700;border:0;color:#16062b;
  background:linear-gradient(90deg,#ffd600,#ff8a00)}
div.stButton > button:disabled {background:#4a4a70;color:#cfcfe6}
.why {background:#1c1c45;border-left:6px solid #ffd600;border-radius:10px;color:#fff;
  padding:.7rem .9rem;margin:-.5rem 0 1rem;font-size:.86rem}
.q {background:#ffd600;color:#14142b;font-weight:800;border-radius:6px;padding:.15rem .5rem;margin-left:.3rem}
section[data-testid="stSidebar"] {background:#14143a}
[data-testid="stExpandSidebarButton"],[data-testid="stSidebarCollapsedControl"] button
  {width:auto !important;padding:.3rem .8rem;border-radius:99px;background:#ffd600;color:#16062b}
[data-testid="stExpandSidebarButton"]::after,[data-testid="stSidebarCollapsedControl"] button::after
  {content:"All games";font-weight:800;margin-left:.35rem;white-space:nowrap;color:#16062b}
[data-testid="stExpandSidebarButton"] span {color:#16062b}
section[data-testid="stSidebar"] div.stButton > button {width:100%;height:124px;border-radius:14px;
  padding:.6rem 1rem;justify-content:flex-start;text-align:left;background:#23235a;color:#fff;
  border:2px solid #3d3d85}
section[data-testid="stSidebar"] div.stButton > button:hover {border-color:#ffd600}
section[data-testid="stSidebar"] div.stButton > button[kind="primary"] {border-color:#ffd600;background:#5b1d6e}
section[data-testid="stSidebar"] div.stButton > button p {font-size:.95rem;font-weight:700;
  line-height:2.1;text-align:left;white-space:pre-line}
section[data-testid="stSidebar"] button p img {width:26px !important;height:26px !important;
  max-height:26px !important;object-fit:contain;vertical-align:middle;margin-right:.6rem;
  background:#fff;border-radius:50%;padding:2px}
section[data-testid="stSidebar"] .st-key-home button {height:auto;justify-content:center;
  background:#ffd600;color:#16062b;border:0}
</style>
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


@st.cache_data(ttl=3600, show_spinner=False)
def forecast(home_team, kickoff):
    return checks.weather(home_team, kickoff)


@st.cache_data(ttl=3600, show_spinner=False)
def notes():
    return checks.injury_notes()


def attempt(fn, *args):
    try:
        return fn(*args)
    except Exception:
        return None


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


@st.cache_data(ttl=86400, show_spinner=False)
def teams():
    """Team name -> logo and colour from ESPN (no Odds API credits)."""
    out = {}
    for t in pef.get(pef.ESPN_TEAMS)["sports"][0]["leagues"][0]["teams"]:
        t = t["team"]
        logos = t.get("logos") or [{}]
        out[t["displayName"]] = {"logo": logos[0].get("href", ""), "color": "#" + t.get("color", "333366")}
    return out


def matchup(g, n):
    try:
        info = teams()
    except Exception:
        info = {}
    away, home = (info.get(g[k], {"logo": "", "color": "#333366"}) for k in ("away_team", "home_team"))
    def side(name, t):
        img = f'<img src="{t["logo"]}" alt="">' if t["logo"] else "🏈"
        return f'<div class="team"><div class="logo">{img}</div>{html.escape(name)}</div>'
    kick = pd.Timestamp(g["commence_time"]).tz_convert(EASTERN)
    st.markdown(f"""<div class="match" style="background:linear-gradient(110deg,{away['color']} 48%,{home['color']} 52%)">
{side(g['away_team'], away)}<div class="vs">@</div>{side(g['home_team'], home)}</div>
<div class="kick">{kick:%a %b %d, %I:%M %p} ET · {n} picks</div>""", unsafe_allow_html=True)


def choose(game_id):
    if game_id:
        st.query_params["game"] = game_id
    else:
        st.query_params.clear()


def sidebar(slate, current):
    try:
        info = teams()
    except Exception:
        info = {}
    def label(name):
        logo = info.get(name, {}).get("logo")
        short = name.split()[-1]  # nickname only, so every box has the same three lines
        return f"![]({logo}) {short}" if logo else short
    with st.sidebar:
        st.button("🏈 All NFL picks", on_click=choose, args=(None,), key="home", width="stretch")
        st.subheader("Games")
        for g in slate:
            kick = pd.Timestamp(g["commence_time"]).tz_convert(EASTERN)
            st.button(f"{label(g['away_team'])}  \n{label(g['home_team'])}  \n{kick:%a %b %d · %I:%M %p}",
                      key=g["id"], on_click=choose, args=(g["id"],), width="stretch",
                      type="primary" if g["id"] == current else "secondary")


def start(s, event_id=None):
    if s["lock"].acquire(blocking=False):
        if not event_id:
            s["tried"] = dt.datetime.now(EASTERN)
        threading.Thread(target=pull, args=(s, event_id), daemon=True).start()


def reason(r, report):
    """Short answer to: why is the edge this size?"""
    model = checks.chance(r["market"], r["side"], r["line"], r["projection"], r["history"])
    book = model - r["edge"]
    last10 = r["history"][-10:]
    hits = sum(v > r["line"] if r["side"] == "Over" else v < r["line"] for v in last10)
    bits = [f"<b>Why {r['edge']:.1%}:</b> the model gives this about a {model:.0%} chance, and FanDuel's "
            f"odds imply about {book:.0%}. The edge is the difference.",
            f"Projection {r['projection']:.1f} vs line {r['line']}. Went {r['side'].lower()} this line in "
            f"{hits} of the last {len(last10)}; averaged {sum(r['history'][-5:]) / len(r['history'][-5:]):.1f} "
            "over the last 5."]
    if r["vs_opp_avg"] is not None:
        bits.append(f"Averaged {r['vs_opp_avg']:.1f} in {r['games_vs_opp']} game(s) vs {r['opponent']}.")
    a = r.get("adjust")
    if a:
        bits.append(f"Adjusted because {html.escape(a['name'])} is out.")
    if r["checks"][0].startswith("Projection lowered"):
        bits.append(html.escape(r["checks"][0]))
    return "<br>".join(bits)


def cards(picks, report):
    good = [r for r in picks if not (r.get("adjust") or {}).get("unresolved")][:3]
    for col, r in zip(st.columns(3), good):
        flag = ""
        if r["status"]:
            flag = f'<span class="q">{r["status"].upper()}</span>'
        elif r["edge"] > .2:
            flag = "⚠️ Check news"
        col.markdown(f"""<div class="card"><div class="who">{html.escape(r['player'])}</div>
<div class="muted">{NAMES[r['market']]} · vs {html.escape(str(r['opponent']))}</div>
<span class="tag {r['side'].lower()}">{r['side']} {r['line']} ({r['odds']:+d})</span>
<div><span class="edge">{r['edge']:.1%}</span> edge</div>
<div class="muted">Projection {r['projection']:.1f} {flag}</div></div>
<div class="why">{reason(r, report)}</div>""", unsafe_allow_html=True)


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
                st.markdown("\n".join(f"- {t}" for t in r["checks"] + pef.explain(r, report)))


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

top = st.container()
c1, c2 = st.columns([1, 2])
search = c1.text_input("Search for a player")
market = c2.pills("Stat", ["All"] + list(NAMES.values()), default="All") or "All"
with st.expander("More filters"):
    min_edge = st.slider("Minimum edge (%)", 3, 30, 5)
    max_gap = st.slider("Max gap between line and projection (%)", 10, 100, 35)

now_utc = pd.Timestamp.now(tz="UTC")
view = []
homes = {g["id"]: g["home_team"] for g in slate}
injury_news = attempt(notes)
for r in s["rows"]:
    home = homes.get(r["event_id"])
    r = checks.apply(r, attempt(forecast, home, r["kickoff"]) if home else None, injury_news)
    own = pef.injury_context(r, report)[0] if report else None
    status = own["status"] if own else ""
    if (pd.Timestamp(r["kickoff"]) > now_utc and status not in pef.SIT
            and r["edge"] * 100 >= min_edge and r["gap"] * 100 <= max_gap
            and market in ("All", NAMES[r["market"]]) and search.lower() in r["player"].lower()):
        view.append({**r, "status": status})
view.sort(key=lambda r: r["edge"], reverse=True)

slate = [g for g in slate if pd.Timestamp(g["commence_time"]) > now_utc]
game = next((g for g in slate if g["id"] == st.query_params.get("game")), None)
sidebar(slate, game["id"] if game else None)
picks = [r for r in view if r["event_id"] == game["id"]] if game else view

with top:
    if game:
        matchup(game, len(picks))
    st.header("Top 3 in this game" if game else "Top 3 across the NFL")
    if picks:
        cards(picks, report)
    else:
        st.info("No picks to show yet, or nothing matches your filters.")

if game:
    last = s["game_pulled"].get(game["id"]) or s["when"]
    s["updates"] = [t for t in s["updates"] if now - t < dt.timedelta(days=1)]
    fresh = last is not None and now - last < dt.timedelta(hours=GAME_WAIT_HOURS)
    if st.button("Update this game (up to 5 credits)",
                 disabled=busy or fresh or len(s["updates"]) >= DAILY_UPDATES):
        s["updates"].append(now)
        start(s, game["id"])
        st.rerun()
    if last:
        st.caption(f"These lines are from {last:%a %I:%M %p} ET. Updates unlock after "
                   f"{GAME_WAIT_HOURS} hours, up to {DAILY_UPDATES} a day.")
elif s["when"]:
    st.caption(f"Full slate pulled {s['when']:%a %b %d, %I:%M %p} ET"
               + (f" · {s['credits']} credits left" if s["credits"] else ""))
if picks:
    details(picks, report)

st.caption("A research tool, not betting advice. The model is untested.")
if busy:
    time.sleep(8)
    st.rerun()
