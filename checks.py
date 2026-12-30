"""Game-day checks: weather, offensive line injuries and injury notes. All free, no Odds API credits."""
import statistics as st

import pandas as pd

import prop_edge_finder as pef

# team nickname -> (latitude, longitude, has a roof)
STADIUMS = {
    "Cardinals": (33.53, -112.26, True), "Falcons": (33.76, -84.40, True), "Ravens": (39.28, -76.62, False),
    "Bills": (42.77, -78.79, False), "Panthers": (35.23, -80.85, False), "Bears": (41.86, -87.62, False),
    "Bengals": (39.10, -84.52, False), "Browns": (41.51, -81.70, False), "Cowboys": (32.75, -97.09, True),
    "Broncos": (39.74, -105.02, False), "Lions": (42.34, -83.05, True), "Packers": (44.50, -88.06, False),
    "Texans": (29.68, -95.41, True), "Colts": (39.76, -86.16, True), "Jaguars": (30.32, -81.64, False),
    "Chiefs": (39.05, -94.48, False), "Raiders": (36.09, -115.18, True), "Chargers": (33.95, -118.34, True),
    "Rams": (33.95, -118.34, True), "Dolphins": (25.96, -80.24, False), "Vikings": (44.97, -93.26, True),
    "Patriots": (42.09, -71.26, False), "Saints": (29.95, -90.08, True), "Giants": (40.81, -74.07, False),
    "Jets": (40.81, -74.07, False), "Eagles": (39.90, -75.17, False), "Steelers": (40.45, -80.02, False),
    "49ers": (37.40, -121.97, False), "Seahawks": (47.60, -122.33, False), "Buccaneers": (27.98, -82.50, False),
    "Titans": (36.17, -86.77, False), "Commanders": (38.91, -76.86, False),
}
PASSING = {"player_pass_yds", "player_pass_tds", "player_reception_yds", "player_receptions"}
OLINE = {"OT", "G", "OG", "C", "T", "OL"}


def weather(home_team, kickoff):
    """Returns (description, windy, wet). Raises if the forecast can't be loaded."""
    lat, lon, roof = STADIUMS[home_team.split()[-1]]
    if roof:
        return "Weather: covered stadium, no adjustment.", False, False
    hourly = pef.get("https://api.open-meteo.com/v1/forecast", latitude=lat, longitude=lon,
                     hourly="temperature_2m,wind_speed_10m,precipitation", forecast_days=16,
                     temperature_unit="fahrenheit", wind_speed_unit="mph",
                     precipitation_unit="inch", timezone="UTC")["hourly"]
    i = hourly["time"].index(pd.Timestamp(kickoff).strftime("%Y-%m-%dT%H:00"))
    wind = max(hourly["wind_speed_10m"][i:i + 4])
    rain = sum(hourly["precipitation"][i:i + 4])
    text = f"Forecast: {hourly['temperature_2m'][i]:.0f}°F, wind up to {wind:.0f} mph, {rain:.2f} in precipitation."
    return text, wind >= 15, rain >= 0.1


def injury_notes():
    """Team name -> injured players, including ESPN's short note (often mentions practice)."""
    out = {}
    for team in pef.get(pef.ESPN_INJURIES)["injuries"]:
        for i in team.get("injuries", []):
            a = i.get("athlete", {})
            out.setdefault(team.get("displayName"), []).append({
                "name": a.get("displayName", ""), "pos": a.get("position", {}).get("abbreviation", ""),
                "status": i.get("status", ""), "note": i.get("shortComment", "")})
    return out


def chance(market, side, line, mu, history):
    if market in pef.COUNT_MARKETS:
        over = 1 - pef.poisson_cdf(int(line), mu)
    else:
        sd = max(st.pstdev(history[-16:]), 0.15 * mu, 0.5)
        over = 1 - pef.norm_cdf((line - mu) / sd)
    return over if side == "Over" else 1 - over


def apply(row, forecast, notes):
    """Returns a copy of the pick with weather and O-line adjustments and a list of checks."""
    market, lines, factor = row["market"], [], 1.0

    if forecast is None:
        lines.append("Weather couldn't be loaded, so check it yourself.")
    else:
        text, windy, wet = forecast
        lines.append(text)
        if windy and market in PASSING:
            factor *= 0.96 if market == "player_receptions" else 0.93
        if wet and market in PASSING:
            factor *= 0.95

    if notes is None:
        lines.append("Injury notes couldn't be loaded.")
    else:
        team = notes.get(row["team"], [])
        out_line = [p for p in team if p["pos"] in OLINE
                    and p["status"] in ("Out", "Doubtful", "Injured Reserve")]
        new_line = [p for p in out_line if p["status"] != "Injured Reserve"]
        if new_line:
            lines.append("Offensive line out: " + ", ".join(p["name"] for p in new_line) + ".")
            if market in ("player_pass_yds", "player_rush_yds"):
                factor *= 0.97 ** min(len(new_line), 2)
        for p in team:
            if pef.norm(p["name"]) == pef.norm(row["player"]) and p["note"]:
                lines.append(f"Latest injury note: {p['note']}")

    lines.append("Not checked: whether he'll start and play the whole game. Teams may rest players "
                 "late in the season.")
    out = {**row, "checks": lines}
    if factor < 1:
        args = (market, row["side"], row["line"])
        mu = row["projection"] * factor
        fair = chance(*args, row["projection"], row["history"]) - row["edge"]
        p = chance(*args, mu, row["history"])
        out.update(projection=mu, edge=p - fair, gap=abs(mu - row["line"]) / max(row["line"], 1.0),
                   ev=p * pef.payout(row["odds"]) - (1 - p))
        lines.insert(0, f"Projection lowered {1 - factor:.0%} for weather or O-line (an estimate).")
    return out
