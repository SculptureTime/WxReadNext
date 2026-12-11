"""Record public repository star counts and render two theme-aware SVG charts."""
import datetime as dt
import json
import os
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path("assets/star-history")
ROOT.mkdir(parents=True, exist_ok=True)
history = ROOT / "history.json"
data = json.loads(history.read_text()) if history.exists() else {}
repo = os.environ["GITHUB_REPOSITORY"]
req = Request("https://api.github.com/repos/" + repo, headers={
    "Accept": "application/vnd.github+json", "Authorization": "Bearer " + os.environ["GITHUB_TOKEN"],
    "User-Agent": "repository-star-chart"})
with urlopen(req, timeout=30) as response:
    count = int(json.load(response)["stargazers_count"])
today = dt.datetime.now(dt.timezone.utc).date().isoformat()
data[today] = count
history.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
points = sorted(data.items())

def render(dark):
    bg, fg, muted, grid, accent = ("#0d1117","#e6edf3","#8b949e","#30363d","#a5a0ff") if dark else ("#ffffff","#24292f","#57606a","#eaeef2","#6366f1")
    top = max(4, ((max(data.values()) + 3)//4)*4)
    left, right, y0, y1 = 64, 736, 108, 278
    dates = [dt.date.fromisoformat(k) for k,v in points]
    span = max(1, (dates[-1]-dates[0]).days)
    xy = [(left+(right-left)*(d-dates[0]).days/span, y1-(y1-y0)*v/top) for d,(_,v) in zip(dates,points)]
    line = " ".join(("M" if i==0 else "L")+f"{x:.2f},{y:.2f}" for i,(x,y) in enumerate(xy))
    area = line + f" L{xy[-1][0]:.2f},{y1} L{xy[0][0]:.2f},{y1} Z"
    ticks = "".join(f'<path d="M{left} {y1-(y1-y0)*i/4} H{right}" stroke="{grid}" stroke-dasharray="4 5"/><text x="48" y="{y1-(y1-y0)*i/4+4}" text-anchor="end" fill="{muted}" font-size="12">{top*i//4}</text>' for i in range(5))
    indices = sorted(set(round(i*(len(points)-1)/min(5,max(1,len(points)-1))) for i in range(min(5,max(1,len(points)-1))+1)))
    labels = "".join(f'<text x="{xy[i][0]:.2f}" y="302" text-anchor="{"start" if i==0 else "end" if i==len(points)-1 else "middle"}" font-size="11" fill="{muted}">{dates[i].strftime("%b %d")}</text>' for i in indices)
    x,y = xy[-1]
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="780" height="334" viewBox="0 0 780 334" role="img" aria-label="Repository star history, {count} stars">
<defs><linearGradient id="area" x1="0" y1="0" x2="0" y2="1" gradientUnits="objectBoundingBox"><stop stop-color="{accent}" stop-opacity=".28"/><stop offset="1" stop-color="{accent}" stop-opacity=".015"/></linearGradient></defs>
<rect x=".5" y=".5" width="779" height="333" rx="16" fill="{bg}" stroke="{grid}"/>
<g font-family="system-ui,-apple-system,Segoe UI,sans-serif"><text x="24" y="33" font-size="15" font-weight="600" fill="{fg}">Repository growth</text><text x="24" y="55" font-size="12" fill="{muted}">wxread_plus · daily star snapshots</text>
<text x="746" y="44" text-anchor="end" font-size="30" font-weight="650" fill="{fg}">{count} <tspan fill="{accent}">★</tspan></text>
{ticks}<path d="{area}" fill="url(#area)"/><path d="{line}" fill="none" stroke="{accent}" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/><circle cx="{x:.2f}" cy="{y:.2f}" r="4" fill="{accent}" stroke="{bg}" stroke-width="2"/>{labels}
<text x="746" y="321" text-anchor="end" font-size="10" fill="{muted}">Daily observations · UTC</text></g></svg>'''

for theme in ("light", "dark"):
    (ROOT / f"{theme}.svg").write_text(render(theme == "dark"))
