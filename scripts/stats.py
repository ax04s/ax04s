"""Draws assets/stats.svg: contributions, streaks, repositories and languages.

The same run writes assets/activity.json with the card's numbers and the last
365 days of the contribution calendar. https://ayham.axentrix.dev/api/activity
serves that file (ax04s/portfolio, worker/activity.ts), so the numbers there
always match the card, and no token ever leaves this repository's secrets.

Runs daily in .github/workflows/stats.yml. With the METRICS_TOKEN secret (a
read-only token that can see private repositories) the repository count and
the languages include private work; without it they cover public repositories
only. Contributions and streaks come from the contribution calendar, which
already counts private work when "Private contributions" is on in the profile.

Text is set in Thmanyah, loaded from the portfolio at run time, and written as
outlines, so no font files live in this repository.
"""
import datetime as dt
import io
import json
import os
import sys
import urllib.request

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

LOGIN = os.environ.get("PROFILE_LOGIN", "ax04s")
TOKEN = os.environ["GH_TOKEN"]
PRIVATE = os.environ.get("HAS_METRICS_TOKEN") == "true"
OUT = sys.argv[1] if len(sys.argv) > 1 else "assets/stats.svg"
OUT_JSON = sys.argv[2] if len(sys.argv) > 2 else "assets/activity.json"
FONTS = "https://ayham.axentrix.dev/fonts/"
UA = {"User-Agent": "ax04s-profile-stats"}

VOID, LINE = "#07080A", "#1B1F25"
TEXT, TEXT2, MUTED = "#F4F5F7", "#A9B0BA", "#8A919C"
SHADES = ["#F4F5F7", "#C9CED6", "#A9B0BA", "#8A919C", "#5C636E", "#3D434C"]
MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]


# ---- GitHub ------------------------------------------------------------------
def api(url, body=None):
    req = urllib.request.Request(
        url if url.startswith("https://") else "https://api.github.com" + url,
        data=json.dumps(body).encode() if body else None,
        headers={**UA, "Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def graphql(query, **variables):
    res = api("/graphql", {"query": query, "variables": variables})
    if res.get("errors"):
        raise SystemExit(f"GraphQL error: {res['errors']}")
    return res["data"]


def calendar_days():
    created = graphql("query($l:String!){user(login:$l){createdAt}}", l=LOGIN)["user"]["createdAt"]
    now = dt.datetime.now(dt.timezone.utc)
    days = {}
    for year in range(int(created[:4]), now.year + 1):
        start = max(dt.datetime(year, 1, 1, tzinfo=dt.timezone.utc), dt.datetime.fromisoformat(created.replace("Z", "+00:00")))
        end = min(dt.datetime(year, 12, 31, 23, 59, 59, tzinfo=dt.timezone.utc), now)
        data = graphql(
            """query($l:String!,$f:DateTime!,$t:DateTime!){user(login:$l){contributionsCollection(from:$f,to:$t){
               contributionCalendar{weeks{contributionDays{date contributionCount}}}}}}""",
            l=LOGIN, f=start.isoformat(), t=end.isoformat(),
        )
        for week in data["user"]["contributionsCollection"]["contributionCalendar"]["weeks"]:
            for d in week["contributionDays"]:
                days[d["date"]] = d["contributionCount"]
    return dict(sorted(days.items()))


def streaks(days):
    dates = list(days)
    longest = run = 0
    for date in dates:
        run = run + 1 if days[date] else 0
        longest = max(longest, run)
    # Today may not have a contribution yet; the streak counts until yesterday.
    i = len(dates) - 1
    if i >= 0 and not days[dates[i]]:
        i -= 1
    current = 0
    while i >= 0 and days[dates[i]]:
        current += 1
        i -= 1
    return current, longest


def repositories():
    repos, page = [], 1
    while True:
        url = (f"/user/repos?affiliation=owner&visibility=all&per_page=100&page={page}" if PRIVATE
               else f"/users/{LOGIN}/repos?type=owner&per_page=100&page={page}")
        batch = api(url)
        repos += batch
        if len(batch) < 100:
            break
        page += 1
    return [r for r in repos if not r["fork"] and r["name"].lower() != LOGIN.lower()]


def languages(repos):
    total = {}
    for r in repos:
        for lang, size in api(f"/repos/{r['full_name']}/languages").items():
            total[lang] = total.get(lang, 0) + size
    return sorted(total.items(), key=lambda kv: -kv[1])


def language_parts(langs):
    """The five biggest languages, then "Other": what the card's bar and legend show."""
    top = langs[:5]
    rest = sum(n for _, n in langs[5:])
    return [(name, n) for name, n in top] + ([("Other", rest)] if rest else [])


def percent(n, size):
    """A language's share as the card prints it: whole percent, one decimal under 1%."""
    pct = n * 100 / size
    return round(pct, 1) if pct < 1 else round(pct)


# ---- Type --------------------------------------------------------------------
def font(name):
    if os.environ.get("FONTS_DIR"):  # local preview
        return TTFont(os.path.join(os.environ["FONTS_DIR"], name))
    req = urllib.request.Request(FONTS + name, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return TTFont(io.BytesIO(r.read()))


serif = font("ThmanyahSerifDisplay-Regular.woff2")
sans = font("ThmanyahSans-Regular.woff2")
sansM = font("ThmanyahSans-Medium.woff2")


def glyphs(f, text):
    gs, cmap = f.getGlyphSet(), f.getBestCmap()
    # Anything the font lacks (rare in language names) falls back to a space.
    return gs, [gs[cmap.get(ord(c), cmap[32])] for c in text], f["head"].unitsPerEm


def measure(f, text, size, tracking=0.0):
    _, gl, upm = glyphs(f, text)
    return sum(g.width * size / upm + tracking * size for g in gl) - (tracking * size if gl else 0)


def text(f, s, size, x, y, fill, tracking=0.0, anchor="start"):
    if anchor == "end":
        x -= measure(f, s, size, tracking)
    gs, gl, upm = glyphs(f, s)
    k = size / upm
    pen = SVGPathPen(gs, ntos=lambda v: f"{v:.1f}".rstrip("0").rstrip("."))
    for g in gl:
        g.draw(TransformPen(pen, (k, 0, 0, -k, x, y)))
        x += g.width * k + tracking * size
    return f'<path fill="{fill}" d="{pen.getCommands()}"/>'


# ---- Card --------------------------------------------------------------------
def card(days, repos, langs):
    W, P = 1280, 64
    total = sum(days.values())
    first = next((d for d, n in days.items() if n), None)
    current, longest = streaks(days)
    today = dt.date.today()

    out = []
    y = P + 14
    out.append(text(sansM, "ACTIVITY", 15, P, y, MUTED, 0.22))
    out.append(text(sans, f"Updated {today.day} {MONTHS[today.month - 1]} {today.year}", 15, W - P, y, MUTED, anchor="end"))

    since = f"since {MONTHS[int(first[5:7]) - 1]} {first[:4]}" if first else ""
    kpis = [
        (f"{total:,}", "", f"contributions {since}".strip()),
        (f"{current}", " day" if current == 1 else " days", "current streak"),
        (f"{longest}", " day" if longest == 1 else " days", "longest streak"),
    ]
    if repos:
        kpis.append((f"{len(repos)}", "", "repositories, private included" if PRIVATE else "public repositories"))
    else:  # no token and no public code yet: show this year instead of a zero
        year = sum(n for d, n in days.items() if d.startswith(str(today.year)))
        kpis.append((f"{year:,}", "", f"contributions in {today.year}"))
    col = (W - 2 * P) / len(kpis)
    vy, ly = y + 96, y + 136
    for i, (value, unit, label) in enumerate(kpis):
        x = P + i * col + (32 if i else 0)
        if i:
            out.append(f'<rect x="{P + i * col:.1f}" y="{y + 40}" width="1" height="{ly - y - 22}" fill="{LINE}"/>')
        out.append(text(serif, value, 64, x, vy, TEXT, -0.02))
        if unit:
            out.append(text(sans, unit, 22, x + measure(serif, value, 64, -0.02), vy, TEXT2))
        out.append(text(sans, label, 17, x, ly, MUTED))

    defs = ""
    lyy = ly
    if langs:
        lyy, defs = draw_languages(out, ly, langs, W, P)
    H = lyy + P - 8
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img">'
            f'<title>Ayham Al-Salem on GitHub: {total:,} contributions, {current}-day current streak, '
            f'{longest}-day longest streak</title><defs>{defs}</defs>'
            f'<rect x="0.5" y="0.5" width="{W - 1}" height="{H - 1}" rx="28" fill="{VOID}" stroke="{LINE}"/>'
            f'{"".join(out)}</svg>')


def draw_languages(out, ly, langs, W, P):
    y = ly + 64
    out.append(text(sansM, "LANGUAGES", 15, P, y, MUTED, 0.22))
    out.append(text(sans, "across private repositories too" if PRIVATE else "public repositories", 15, W - P, y, MUTED, anchor="end"))

    size = sum(n for _, n in langs) or 1
    parts = language_parts(langs)

    by = y + 26
    bw, gap, bx = W - 2 * P, 4, P
    usable = bw - gap * (len(parts) - 1)
    defs = f'<clipPath id="bar"><rect x="{P}" y="{by}" width="{bw}" height="12" rx="6"/></clipPath>'
    bar = []
    for i, (name, n) in enumerate(parts):
        w = usable * n / size if i < len(parts) - 1 else P + bw - bx
        bar.append(f'<rect x="{bx:.1f}" y="{by}" width="{max(w, 2):.1f}" height="12" fill="{SHADES[i]}"/>')
        bx += w + gap
    out.append(f'<g clip-path="url(#bar)">{"".join(bar)}</g>')

    lx, lyy = P, by + 52
    for i, (name, n) in enumerate(parts):
        pct_s = "<1%" if n * 100 / size < 1 else f"{percent(n, size)}%"
        item_w = 18 + measure(sans, name, 17) + 8 + measure(sans, pct_s, 17)
        if lx + item_w > W - P:
            lx, lyy = P, lyy + 34
        out.append(f'<circle cx="{lx + 6}" cy="{lyy - 6}" r="6" fill="{SHADES[i]}"/>')
        out.append(text(sans, name, 17, lx + 18, lyy, TEXT))
        out.append(text(sans, pct_s, 17, lx + 18 + measure(sans, name, 17) + 8, lyy, MUTED))
        lx += item_w + 32
    return lyy, defs


# ---- JSON (/api/activity) ----------------------------------------------------
def activity(days, repos, langs):
    """The card's numbers, plus the last 365 days of the calendar, oldest first."""
    first = next((d for d, n in days.items() if n), None)
    current, longest = streaks(days)
    size = sum(n for _, n in langs) or 1
    last = dt.date.fromisoformat(max(days)) if days else dt.date.today()
    year = [(last - dt.timedelta(days=i)).isoformat() for i in range(364, -1, -1)]
    return {
        "updated": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "since": first[:7] if first else None,
        "contributions": sum(days.values()),
        "currentStreak": current,
        "longestStreak": longest,
        "repos": len(repos),
        "languages": [{"name": name, "pct": percent(n, size)} for name, n in language_parts(langs)],
        "days": [{"date": d, "count": days.get(d, 0)} for d in year],
    }


if __name__ == "__main__":
    if os.environ.get("STATS_FIXTURE"):  # local preview without the API
        fx = json.load(open(os.environ["STATS_FIXTURE"]))
        days, repos, langs = fx["days"], fx["repos"], fx["langs"]
    else:
        days = calendar_days()
        repos = repositories()
        langs = languages(repos)
    svg = card(days, repos, langs)
    os.makedirs(os.path.dirname(OUT) or ".", exist_ok=True)
    open(OUT, "w").write(svg)
    os.makedirs(os.path.dirname(OUT_JSON) or ".", exist_ok=True)
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(activity(days, repos, langs), f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")
    print(f"{OUT}: {sum(days.values())} contributions, {len(repos)} repos, {len(langs)} languages")
