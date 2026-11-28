# NLL Team Calendars

Unofficial iCal feeds for every National Lacrosse League team. Subscribe at
**https://chrissabato.github.io/nll-ical/**

A GitHub Action runs `nll_ical.py` every 6 hours. It pulls the schedule from the
JSON API behind nll.com/schedule, writes one `.ics` per team plus `league.ics`,
and deploys the result to GitHub Pages. If the API is unreachable, the build fails
and the last good calendars stay published.

Local use:

    python3 nll_ical.py BUF            # Bandits -> BUF.ics
    python3 nll_ical.py --all -d public
    python3 nll_ical.py --list
