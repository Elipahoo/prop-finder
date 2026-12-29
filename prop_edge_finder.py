"""
NFL prop edge finder: ESPN game logs + FanDuel lines (via The Odds API).

For each FanDuel player prop it blends recent form with history against this
opponent, turns that into P(over), and compares it with FanDuel's de-vigged odds.

Setup:   pip install requests
         export ODDS_API_KEY=your_key      (https://the-odds-api.com)
Run:     python prop_edge_finder.py --min-edge 0.05
"""
import argparse, datetime as dt, functools, math, os, statistics as st
import requests

ODDS_KEY = os.environ.get("ODDS_API_KEY")
ODDS = "https://api.the-odds-api.com/v4/sports/americanfootball_nfl"
ESPN_GAMELOG = "https://site.web.api.espn.com/apis/common/v3/sports/football/nfl/athletes/{id}/gamelog"
ESPN_TEAMS = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/teams"

# market -> (label that starts the stat group, label wanted inside the group)
MARKETS = {
    "player_pass_yds": ("CMP", "YDS"),
    "player_pass_tds": ("CMP", "TD"),
    "player_rush_yds": ("CAR", "YDS"),
    "player_reception_yds": ("REC", "YDS"),
    "player_receptions": ("REC", "REC"),
}
COUNT_MARKETS = {"player_receptions", "player_pass_tds"}
SEASONS_BACK = 4
RECENT_N = 10       # games used for recent form
DECAY = 0.8         # each older game counts 80% as much as the one after it
OPP_PRIOR_K = 12    # higher = trust opponent history less
DAYS_AHEAD = 8      # only pull games starting in this window (saves credits)
ESPN_INJURIES = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/injuries"
STATS = {}  # what happened in the last pull, shown on the website
STATUS_ORDER = ["Out", "Doubtful", "Questionable", "Suspension", "Injured Reserve"]
SIT = {"Out", "Doubtful", "Suspension", "Injured Reserve"}


def get(url, **params):
    r = requests.get(url, params=params, timeout=20)
    r.raise_for_status()
    return r.json()


# ---------- ESPN ----------
def norm(name):
    n = name.lower().replace(".", "").replace("'", "").replace("-", " ")
    return " ".join(p for p in n.split() if p not in ("jr", "sr", "ii", "iii", "iv", "v"))


def build_roster_index():
    """Returns (team name -> abbreviation, player name -> [(espn_id, team name)])."""
    teams = get(ESPN_TEAMS)["sports"][0]["leagues"][0]["teams"]
    abbr, index = {}, {}
    for t in teams:
        t = t["team"]
        abbr[t["displayName"]] = t["abbreviation"]
        for group in get(f"{ESPN_TEAMS}/{t['id']}/roster").get("athletes", []):
            for p in group.get("items", []):
                index.setdefault(norm(p["fullName"]), []).append((p["id"], t["displayName"]))
    return abbr, index


@functools.lru_cache(maxsize=None)
def gamelog_raw(pid, season):
    try:
        return get(ESPN_GAMELOG.format(id=pid), season=season)
    except requests.HTTPError:
        return None


def to_num(s):
    try:
        return float(str(s).replace(",", "").split("/")[0])
    except ValueError:
        return None


def current_season():
    today = dt.date.today()
    return today.year if today.month >= 3 else today.year - 1


def game_log(pid, market, debug=False):
    """List of (date, opp_abbr, value), oldest first."""
    anchor, target = ("CAR", "CAR") if market == "carries" else MARKETS[market]
    year = current_season()
    rows = []
    for season in range(year - SEASONS_BACK + 1, year + 1):
        d = gamelog_raw(pid, season)
        if not d:
            continue
        labels = d.get("labels", [])
        if debug:
            print("labels:", labels)
        if anchor not in labels:
            continue
        j = labels.index(target, labels.index(anchor))
        meta = d.get("events", {})
        for stype in d.get("seasonTypes", []):
            if "preseason" in stype.get("displayName", "").lower():
                continue
            for cat in stype.get("categories", []):
                for e in cat.get("events", []):
                    m = meta.get(e["eventId"])
                    v = to_num(e["stats"][j]) if m else None
                    if v is not None:
                        rows.append((m["gameDate"], m["opponent"]["abbreviation"], v, e["eventId"]))
    return sorted(rows)


# ---------- injuries ----------
def get_injuries():
    """Team name -> list of injured players. Free (no Odds API credits)."""
    report = {}
    for team in get(ESPN_INJURIES)["injuries"]:
        for i in team.get("injuries", []):
            a = i.get("athlete", {})
            if i.get("status") in STATUS_ORDER and a.get("displayName"):
                report.setdefault(team.get("displayName"), []).append({
                    "name": a["displayName"], "status": i["status"],
                    "pos": a.get("position", {}).get("abbreviation", ""),
                    "part": i.get("details", {}).get("type", ""),
                })
    if not report:
        raise ValueError("Empty injury report")
    return report


def injury_context(r, report):
    """Returns (the player's own injury or None, injured QB/RB/WR/TE teammates)."""
    own, mates = None, []
    for p in report.get(r["team"], []):
        if norm(p["name"]) == norm(r["player"]):
            own = p
        elif p["pos"] in ("QB", "RB", "WR", "TE"):
            mates.append(p)
    mates.sort(key=lambda p: STATUS_ORDER.index(p["status"]))
    return own, mates


def describe(p):
    extra = f", {p['part'].lower()}" if p["part"] else ""
    return f"{p['name']} ({p['pos']}, {p['status'].lower()}{extra})"


def explain(r, report):
    """Plain-English evidence for the pick and possible reasons for the gap."""
    values, line = r["history"], r["line"]
    last10, last5 = values[-10:], values[-5:]
    over = r["side"] == "Over"
    hits = sum(v > line if over else v < line for v in last10)
    out = [f"Projection is {r['projection']:.1f} against a line of {line}.",
           f"Averaged {st.mean(last5):.1f} over the last {len(last5)} games, and finished "
           f"{r['side'].lower()} this line in {hits} of the last {len(last10)}."]
    if r["vs_opp_avg"] is not None:
        out.append(f"Averaged {r['vs_opp_avg']:.1f} in {r['games_vs_opp']} game(s) vs {r['opponent']} "
                   "(a small sample).")
    trend = st.mean(values[-3:]) - st.mean(last10)
    if abs(trend) > 0.2 * max(st.mean(last10), 1):
        out.append(f"The last 3 games are well {'above' if trend > 0 else 'below'} the 10-game average, "
                   "so the player's role may be changing.")
    a = r.get("adjust")
    if a:
        text = f"Projection moved from {a['before']:.1f} to {r['projection']:.1f} because {a['name']} is out."
        if a["n"]:
            text += f" In {a['n']} game(s) without him, averaged {a['without_avg']:.1f}"
            text += f" (with him: {a['with_avg']:.1f})." if a["with_avg"] is not None else "."
        else:
            text += " There are no past games without him to compare."
        out.insert(0, text)
        out.insert(1, f"Against {r['opponent']} without him: {a['vs_avg']:.1f} over {a['vs_n']} game(s)."
                   if a["vs_n"] else f"No games against {r['opponent']} without him.")
        if a["extra"]:
            out.insert(2, f"Workload estimate: assumes half of his {a['usage']:.1f} carries, "
                          f"worth about {a['extra']:.1f} yards. This is an assumption, not data.")
        if a["unresolved"]:
            out.insert(0, "Not enough data to adjust for the injury, so treat this edge as unreliable.")
    if report is None:
        out.append("Injury data couldn't be loaded, so check injuries yourself.")
        return out

    own, mates = injury_context(r, report)
    if own:
        out.append(f"Player is listed: {describe(own)}. The line may allow for limited snaps.")
    for p in mates[:4]:
        note = ""
        if p["pos"] == "QB" and ("reception" in r["market"]):
            note = " If he is the usual starter, a backup QB could lower receiving numbers."
        elif p["pos"] in ("WR", "TE") and "reception" in r["market"]:
            note = " This could mean more targets for this player."
        elif p["pos"] == "RB" and ("rush" in r["market"] or "reception" in r["market"]):
            note = " This could change how much work this player gets."
        elif p["pos"] in ("WR", "TE") and "pass" in r["market"]:
            note = " Missing a pass catcher could lower passing numbers."
        out.append(f"Teammate: {describe(p)}.{note}")
    if not own and not mates:
        out.append("No injury explanation found. The gap could come from the opposing defense, weather "
                   "or news the model can't see, or the model could simply be wrong.")
    return out


# ---------- injured teammate adjustment ----------
CARRY_SHARE = 0.5   # assumed share of an injured back's carries (used when there's little data)
PRIOR_GAMES = 4     # "without him" games count for half once there are this many


def games_played(pid):
    """IDs of the regular season and playoff games a player appeared in."""
    year, ids = current_season(), set()
    for season in range(year - SEASONS_BACK + 1, year + 1):
        for stype in (gamelog_raw(pid, season) or {}).get("seasonTypes", []):
            if "preseason" not in stype.get("displayName", "").lower():
                for cat in stype.get("categories", []):
                    ids.update(e["eventId"] for e in cat.get("events", []))
    return ids


def teammate_adjust(pid, team, market, rows, mu, opp, report, index):
    """Returns (new projection, details) for the busiest injured teammate, or (mu, None)."""
    rushing = market == "player_rush_yds"
    positions = ("RB",) if rushing else ("WR", "TE", "RB")
    usage_stat = "carries" if rushing else "player_receptions"
    best = None
    for p in (report or {}).get(team, []):
        if p["status"] not in SIT or p["pos"] not in positions:
            continue
        ids = [i for i, t in index.get(norm(p["name"]), []) if t == team]
        if not ids or ids[0] == pid:
            continue
        played = games_played(ids[0])
        # Long absences are already part of recent form, so don't count them twice.
        if not any(g[3] in played for g in rows[-6:]):
            continue
        usage = [g[2] for g in game_log(ids[0], usage_stat)][-6:]
        if usage and (best is None or st.mean(usage) > best[0]):
            best = (st.mean(usage), p["name"], played)
    if not best:
        return mu, None

    usage, name, played = best
    first = next(i for i, g in enumerate(rows) if g[3] in played)
    since = rows[first:]
    without = [g for g in since if g[3] not in played]
    with_him = [g[2] for g in since if g[3] in played]
    vs = [g[2] for g in without if g[1] == opp]

    estimate, extra = mu, 0.0
    if rushing and not game_log(pid, "player_pass_yds"):   # not for quarterbacks
        carries = game_log(pid, "carries")[-10:]
        total = sum(g[2] for g in carries)
        if carries and total / len(carries) >= 4:
            ypc = sum(g[2] for g in rows[-10:]) / total
            extra = CARRY_SHARE * usage * ypc
            estimate = mu + extra

    n = len(without)
    weight = n / (n + PRIOR_GAMES)
    new = weight * st.mean([g[2] for g in without]) + (1 - weight) * estimate if n else estimate
    return new, {
        "name": name, "before": mu, "n": n, "extra": extra, "usage": usage,
        "without_avg": st.mean([g[2] for g in without]) if n else None,
        "with_avg": st.mean(with_him) if with_him else None,
        "vs_n": len(vs), "vs_avg": st.mean(vs) if vs else None,
        "unresolved": n == 0 and extra == 0,
    }


# ---------- model ----------
def norm_cdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def poisson_cdf(k, mu):
    mu = max(mu, 0.05)
    return sum(math.exp(-mu) * mu ** i / math.factorial(i) for i in range(int(k) + 1))


def defender_adjustment(pid, opp_abbr):
    """Hook for matchup data. 1.0 means no adjustment."""
    return 1.0


def project(rows, opp):
    vals = [r[2] for r in rows]
    if len(vals) < 5:
        return None
    recent = vals[-RECENT_N:][::-1]
    weights = [DECAY ** i for i in range(len(recent))]
    mu_recent = sum(x * w for x, w in zip(recent, weights)) / sum(weights)
    vs_opp = [r[2] for r in rows if r[1] == opp]
    n = len(vs_opp)
    mu_opp = st.mean(vs_opp) if n else mu_recent
    mu = (n * mu_opp + OPP_PRIOR_K * mu_recent) / (n + OPP_PRIOR_K)
    sd = max(st.pstdev(vals[-16:]), 0.15 * mu, 0.5)
    return mu, sd, n


def implied(american):
    return 100 / (american + 100) if american > 0 else -american / (-american + 100)


def payout(american):
    return american / 100 if american > 0 else 100 / -american


# ---------- odds ----------
def odds_get(path, **params):
    r = requests.get(f"{ODDS}{path}", params={"apiKey": ODDS_KEY, **params}, timeout=20)
    if "x-requests-remaining" in r.headers:
        STATS["credits left"] = r.headers["x-requests-remaining"]
    r.raise_for_status()
    return r.json()


def list_games():
    """Upcoming games. The events list costs no credits."""
    now = dt.datetime.now(dt.timezone.utc)
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    events = odds_get("/events", commenceTimeFrom=now.strftime(fmt),
                 commenceTimeTo=(now + dt.timedelta(days=DAYS_AHEAD)).strftime(fmt))
    return events


def fanduel_props(markets, event_ids=None):
    events = [e for e in list_games() if event_ids is None or e["id"] in event_ids]
    STATS["games found"] = len(events)
    for ev in events:
        d = odds_get(f"/events/{ev['id']}/odds", regions="us",
                bookmakers="fanduel", markets=",".join(markets), oddsFormat="american")
        for bk in d.get("bookmakers", []):
            for mk in bk["markets"]:
                lines = {}
                for o in mk["outcomes"]:
                    lines.setdefault((o["description"], o["point"]), {})[o["name"]] = o["price"]
                for (player, point), sides in lines.items():
                    if "Over" in sides and "Under" in sides:
                        yield ev, mk["key"], player, point, sides


def find_edges(min_edge=0.05, max_gap=0.35, debug=False, log=print, event_ids=None):
    """Returns (results as a list of dicts, skipped count, unmatched players)."""
    if not ODDS_KEY:
        raise RuntimeError("Set ODDS_API_KEY first.")
    STATS.clear()
    STATS.update({"games found": 0, "FanDuel props": 0, "props analyzed": 0, "lookup errors": 0})
    gamelog_raw.cache_clear()  # otherwise a long-running website reuses old stats
    log("Loading NFL rosters...")
    abbr, index = build_roster_index()
    results, missed, skipped = [], set(), 0
    try:
        injuries = get_injuries()
    except Exception:
        injuries = None
    log("Loading FanDuel props and player history...")
    for ev, market, player, line, px in fanduel_props(MARKETS, event_ids):
        STATS["FanDuel props"] += 1
        try:
            cands = [c for c in index.get(norm(player), [])
                     if c[1] in (ev["home_team"], ev["away_team"])]
            if not cands:
                missed.add(player)
                continue
            pid, team = cands[0]
            opp_name = ev["away_team"] if team == ev["home_team"] else ev["home_team"]
            opp = abbr.get(opp_name)
            log_rows = game_log(pid, market, debug)
            proj = project(log_rows, opp)
            if not proj:
                continue
        except Exception as e:
            STATS["lookup errors"] += 1
            STATS["last lookup error"] = type(e).__name__
            if debug:
                log(f"skip {player} {e}")
            continue

        STATS["props analyzed"] += 1
        mu, sd, n_opp = proj
        mu *= defender_adjustment(pid, opp)
        try:
            mu, adj = teammate_adjust(pid, team, market, log_rows, mu, opp, injuries, index)
        except Exception as e:
            adj = None
            STATS["lookup errors"] += 1
            STATS["last lookup error"] = type(e).__name__
        gap = abs(mu - line) / max(line, 1.0)
        if gap > max_gap:
            skipped += 1
            continue
        if market in COUNT_MARKETS:
            p_over = 1 - poisson_cdf(int(line), mu)
        else:
            p_over = 1 - norm_cdf((line - mu) / sd)
        io, iu = implied(px["Over"]), implied(px["Under"])
        fair_over = io / (io + iu)
        for side, p, fair in (("Over", p_over, fair_over), ("Under", 1 - p_over, 1 - fair_over)):
            edge = p - fair
            if edge >= min_edge:
                results.append({
                    "player": player, "market": market, "side": side, "line": line,
                    "odds": px[side], "projection": mu, "edge": edge, "gap": gap,
                    "ev": p * payout(px[side]) - (1 - p), "games_vs_opp": n_opp,
                    "opponent": opp, "kickoff": ev["commence_time"], "event_id": ev["id"], "team": team,
                    "history": [g[2] for g in log_rows], "adjust": adj,
                    "vs_opp_avg": st.mean(vs) if (vs := [g[2] for g in log_rows if g[1] == opp]) else None,
                })

    results.sort(key=lambda r: r["edge"], reverse=True)
    return results, skipped, missed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-edge", type=float, default=0.05)
    ap.add_argument("--max-gap", type=float, default=0.35)
    ap.add_argument("--debug", action="store_true")
    a = ap.parse_args()
    try:
        results, skipped, missed = find_edges(a.min_edge, a.max_gap, a.debug)
    except RuntimeError as e:
        raise SystemExit(str(e))
    try:
        report = get_injuries()
    except Exception:
        report = None
    for r in results:
        flag = "  <-- CHECK INJURY/ROLE NEWS" if r["edge"] > 0.20 else ""
        print(f"{r['edge']:6.1%} {r['ev']:6.2f}  {r['player']} | {r['market']} | {r['side']} {r['line']} "
              f"({r['odds']:+d}) | {r['projection']:.1f} | {r['games_vs_opp']} vs {r['opponent']}{flag}")
        print("      " + " ".join(explain(r, report)))
    print(f"\n{len(results)} edges, {skipped} props skipped, {len(missed)} players unmatched.")


if __name__ == "__main__":
    main()
