#!/usr/bin/env python3
"""Generate iCalendar (.ics) feeds for NLL teams from the NLL stats API.

Usage:
    python3 nll_ical.py BUF                 # writes BUF.ics
    python3 nll_ical.py BUF -o bandits.ics
    python3 nll_ical.py --all -d public     # every team + league + teams.json into public/
    python3 nll_ical.py --list              # show team codes
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime, timezone, timedelta

API = "https://nllstatsapp.aordev.com/"
SCHEDULE_PAGE = "https://www.nll.com/schedule/"
FALLBACK_SEASON = 226  # 2026-27; used only if auto-detection fails
GAME_LENGTH = timedelta(hours=3)
UA = {"User-Agent": "Mozilla/5.0 (nll-ical)"}


def http_get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8")


def detect_season():
    """Read the current season_id the NLL schedule page itself uses."""
    try:
        ids = re.findall(r"season_id=(\d+)", http_get(SCHEDULE_PAGE))
        if ids:
            return max(int(i) for i in ids)
    except Exception as e:
        print(f"warning: season auto-detect failed ({e}); using {FALLBACK_SEASON}", file=sys.stderr)
    return FALLBACK_SEASON


def fetch_websites(season_id, previous_url=None, attempts=4):
    """Map team code -> official website URL.

    The NLL teams endpoint intermittently returns {"map": null}, so retry, then
    fall back to the websites in the previously published teams.json.
    Returns {} if every source fails; the site then shows names without links.
    """
    for i in range(attempts):
        try:
            teams = (json.loads(http_get(f"{API}?data_type=teams&season_id={season_id}")) or {}).get("map") or {}
            sites = {t["code"]: t["team_website_url"] for t in teams.values()
                     if str(t.get("team_website_url") or "").startswith("https://")}
            if sites:
                return sites
            print(f"warning: teams API returned no websites (attempt {i + 1}/{attempts})", file=sys.stderr)
        except Exception as e:
            print(f"warning: teams API failed (attempt {i + 1}/{attempts}): {e}", file=sys.stderr)
        if i < attempts - 1:
            time.sleep(3 * (i + 1))
    if previous_url:
        try:
            prev = json.loads(http_get(previous_url))
            sites = {t["code"]: t["website"] for t in prev.get("teams", []) if t.get("website")}
            if sites:
                print(f"using {len(sites)} team websites from previous {previous_url}", file=sys.stderr)
                return sites
        except Exception as e:
            print(f"warning: could not read previous teams.json ({e})", file=sys.stderr)
    return {}


def fetch_schedule(season_id):
    # No phase filter, so playoff games are included once the league publishes them.
    weeks = json.loads(http_get(f"{API}?data_type=schedule&season_id={season_id}&mode=rest_of_season"))
    matches = [m for w in weeks for m in (w.get("matches") or [])]
    if not matches:
        raise RuntimeError(f"API returned no games for season {season_id}")
    return matches


def esc(s):
    return (s.replace("\\", "\\\\").replace(";", "\\;")
             .replace(",", "\\,").replace("\n", "\\n"))


def fold(line):
    """Fold lines longer than 75 octets per RFC 5545."""
    out, b = [], line.encode("utf-8")
    while len(b) > 75:
        cut = 75
        while (b[cut] & 0xC0) == 0x80:  # don't split a UTF-8 char
            cut -= 1
        out.append(b[:cut].decode("utf-8"))
        b = b" " + b[cut:]
    out.append(b.decode("utf-8"))
    return "\r\n".join(out)


def ts(dt):
    return dt.strftime("%Y%m%dT%H%M%SZ")


def teams_in(matches):
    return {s["code"]: s["displayName"] for m in matches for s in m["squads"].values()}


def build_ics(games, cal_name):
    now = ts(datetime.now(timezone.utc))
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//nll-ical//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{esc(cal_name)}",
        "X-PUBLISHED-TTL:PT6H",
        "REFRESH-INTERVAL;VALUE=DURATION:PT6H",
    ]
    for m in sorted(games, key=lambda m: m["date"]["utcMatchStart"]):
        home, away = m["squads"]["home"], m["squads"]["away"]
        start = datetime.strptime(m["date"]["utcMatchStart"], "%Y-%m-%dT%H:%M:%S.%fZ") \
                        .replace(tzinfo=timezone.utc)
        status = m.get("status", {})
        summary = f"{away['displayName']} @ {home['displayName']}"
        desc = [m.get("type", {}).get("name", "")]
        if status.get("code") == "COMP" and "score" in home and "score" in away:
            summary += f" (Final: {away['score']['score']}-{home['score']['score']})"
            desc.append(f"Final: {away['nickname']} {away['score']['score']}, "
                        f"{home['nickname']} {home['score']['score']}")
        elif status.get("code") not in (None, "SCHED", "COMP"):
            desc.append(f"Status: {status.get('name', '')}")
        desc.append(SCHEDULE_PAGE)
        lines += [
            "BEGIN:VEVENT",
            f"UID:nll-{m['id']}@nll-ical",
            f"DTSTAMP:{now}",
            f"DTSTART:{ts(start)}",
            f"DTEND:{ts(start + GAME_LENGTH)}",
            f"SUMMARY:{esc(summary)}",
            f"LOCATION:{esc(m.get('venue', {}).get('name', ''))}",
            f"DESCRIPTION:{esc(chr(10).join(d for d in desc if d))}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold(l) for l in lines) + "\r\n"


def team_games(matches, code):
    return [m for m in matches if code in (m["squads"]["home"]["code"], m["squads"]["away"]["code"])]


def write(path, text):
    with open(path, "w", newline="") as f:
        f.write(text)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("team", nargs="?", default="BUF", help="team code, e.g. BUF (default)")
    p.add_argument("-o", "--output", help="output file (default: <TEAM>.ics)")
    p.add_argument("-s", "--season", type=int, help="NLL API season_id (default: auto-detect)")
    p.add_argument("--all", action="store_true", help="write every team's feed plus league.ics and teams.json")
    p.add_argument("-d", "--dir", default=".", help="output directory for --all")
    p.add_argument("--previous", help="URL of the last published teams.json, used as a fallback for team websites")
    p.add_argument("--list", action="store_true", help="list team codes and exit")
    a = p.parse_args()

    season = a.season or detect_season()
    matches = fetch_schedule(season)
    teams = teams_in(matches)

    if a.list:
        for code, name in sorted(teams.items()):
            print(f"{code}  {name}")
        return

    if a.all:
        os.makedirs(a.dir, exist_ok=True)
        websites = fetch_websites(season, a.previous)
        index = []
        for code, name in sorted(teams.items(), key=lambda t: t[1]):
            games = team_games(matches, code)
            write(os.path.join(a.dir, f"{code}.ics"), build_ics(games, f"{name} (NLL)"))
            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
            upcoming = sorted((m for m in games if m["date"]["utcMatchStart"] > now_iso),
                              key=lambda m: m["date"]["utcMatchStart"])
            nxt = None
            if upcoming:
                m = upcoming[0]
                home = m["squads"]["home"]["code"] == code
                opp = m["squads"]["away" if home else "home"]["displayName"]
                nxt = {"start": m["date"]["utcMatchStart"], "opponent": opp, "home": home,
                       "venue": m.get("venue", {}).get("name", "")}
            index.append({"code": code, "name": name, "games": len(games), "next": nxt,
                          "website": websites.get(code)})
        write(os.path.join(a.dir, "league.ics"), build_ics(matches, "NLL - All Games"))
        meta = {"season_id": season, "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "total_games": len(matches), "teams": index}
        write(os.path.join(a.dir, "teams.json"), json.dumps(meta, indent=2))
        print(f"Season {season}: wrote {len(index)} team feeds + league.ics ({len(matches)} games) to {a.dir}")
        return

    code = a.team.upper()
    if code not in teams:
        sys.exit(f"No games found for team code {code!r}. Try --list.")
    games = team_games(matches, code)
    out = a.output or f"{code}.ics"
    write(out, build_ics(games, f"{teams[code]} (NLL)"))
    print(f"Wrote {len(games)} games for {teams[code]} to {out}")


if __name__ == "__main__":
    main()
