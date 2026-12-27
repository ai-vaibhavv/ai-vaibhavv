#!/usr/bin/env python3
"""Regenerate the profile's SVG panels and the dynamic blocks of README.md.

Fills every <!-- AUTO:<NAME>:START --> ... <!-- AUTO:<NAME>:END --> block and
writes the panels in assets/. Standard library only.
Needs a GitHub token in GITHUB_TOKEN (or GH_TOKEN).
"""
from __future__ import annotations

import datetime as dt
import html
import json
import os
import random
import re
import sys
import textwrap
import tomllib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
ASSETS = ROOT / "assets"
CFG = tomllib.loads((ROOT / "profile.toml").read_text())
USER = CFG["github_user"]
UA = {"User-Agent": f"{USER}-profile-readme"}

SANS = "Inter,-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif"
MONO = "'JetBrains Mono','SF Mono',ui-monospace,Menlo,Consolas,monospace"
TEXT, MUTED, DIM, BORDER = "#ececf1", "#8a8aa0", "#4a4a5e", "#25253a"
VIOLET, INDIGO, CYAN, TEAL = "#a78bfa", "#818cf8", "#22d3ee", "#2dd4bf"
ACCENTS = [VIOLET, INDIGO, CYAN, TEAL]


# ── data ──────────────────────────────────────────────────────────────────────

def http_json(url: str, data: dict | None = None, headers: dict | None = None):
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def graphql(query: str, optional: bool = False, **variables):
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not token:
        sys.exit("GITHUB_TOKEN is not set")
    out = http_json("https://api.github.com/graphql", {"query": query, "variables": variables},
                    {"Authorization": f"bearer {token}"})
    if out.get("errors") and not (optional and all(e.get("type") == "NOT_FOUND" for e in out["errors"])):
        sys.exit(f"GraphQL error: {out['errors']}")
    return out["data"]


def fetch_user() -> dict:
    q = """query($login: String!) { user(login: $login) {
      contributionsCollection { contributionCalendar { totalContributions
        weeks { contributionDays { date contributionCount } } } }
      repositories(first: 100, ownerAffiliations: OWNER, privacy: PUBLIC) {
        totalCount nodes { isFork stargazerCount } } } }"""
    return graphql(q, login=USER)["user"]


def fetch_repo(owner_name: str) -> dict:
    owner, name = owner_name.split("/")
    q = """query($o:String!,$n:String!){ repository(owner:$o,name:$n){
      url isPrivate stargazerCount primaryLanguage{name color} } }"""
    repo = graphql(q, optional=True, o=owner, n=name)["repository"] or {}
    # Private or deleted: still show the card, just without code stats.
    return {} if repo.get("isPrivate") else repo


def fetch_openalex():
    aid = CFG["openalex_author"]
    base = "https://api.openalex.org"
    author = http_json(f"{base}/authors/{aid}")
    works = http_json(f"{base}/works?filter=author.id:{aid}&sort=publication_date:desc&per_page=100")
    excluded = {d.lower().removeprefix("https://doi.org/") for d in CFG.get("exclude_dois", [])}
    seen, out = set(), []
    for w in works["results"]:
        doi = (w.get("doi") or "").lower().removeprefix("https://doi.org/")
        key = re.sub(r"\W+", "", (w.get("title") or "").lower())
        if not key or doi in excluded or key in seen:
            continue
        seen.add(key)
        loc = w.get("primary_location") or {}
        venue = (loc.get("source") or {}).get("display_name") or loc.get("raw_source_name") or ""
        out.append(dict(
            title=w["title"], year=w.get("publication_year"), url=w.get("doi") or w.get("id"),
            venue="arXiv preprint" if w.get("type") == "preprint" else venue,
            authors=[a["author"]["id"] for a in w.get("authorships", [])],
        ))
    coauthors = {a for p in out for a in p["authors"]} - {f"https://openalex.org/{aid}"}
    return out, author.get("cited_by_count") or 0, len(coauthors)


# ── SVG building blocks ───────────────────────────────────────────────────────

def esc(s) -> str:
    return html.escape(str(s), quote=True)


def clip(s: str, n: int) -> str:
    """Shorten to at most n chars, cutting at a word boundary."""
    return s if len(s) <= n else s[: n - 1].rsplit(" ", 1)[0].rstrip(",:;·-") + "…"


def svg(w: int, h: int, body: str, label: str, extra_defs: str = "") -> str:
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-label="{esc(label)}">
<defs>
  <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#0d0d16"/><stop offset="1" stop-color="#06060a"/></linearGradient>
  <linearGradient id="acc" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="{VIOLET}"/><stop offset="1" stop-color="{CYAN}"/></linearGradient>
  <filter id="glow" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="4" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
  <filter id="soft" x="-100%" y="-100%" width="300%" height="300%"><feGaussianBlur stdDeviation="14"/></filter>
  {extra_defs}
</defs>
{body}
</svg>'''


def panel(w: int, h: int) -> str:
    return (f'<rect x=".5" y=".5" width="{w - 1}" height="{h - 1}" rx="16" fill="url(#bg)" stroke="{BORDER}"/>')


def stars(w: int, h: int, n: int, seed: int) -> str:
    rng = random.Random(seed)
    out = []
    for i in range(n):
        x, y, r = rng.uniform(16, w - 16), rng.uniform(12, h - 12), rng.choice([.6, .8, 1, 1.3])
        d = rng.uniform(2.5, 5)
        out.append(f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{r}" fill="#fff" opacity=".3">'
                   f'<animate attributeName="opacity" values=".1;.55;.1" dur="{d:.1f}s" '
                   f'begin="{rng.uniform(0, d):.1f}s" repeatCount="indefinite"/></circle>')
    return "".join(out)


def label(x: int, y: int, text: str, color: str = VIOLET) -> str:
    return (f'<circle cx="{x + 4}" cy="{y - 4}" r="4" fill="{color}" filter="url(#glow)"/>'
            f'<text x="{x + 18}" y="{y}" font-family="{MONO}" font-size="12" font-weight="700" '
            f'letter-spacing="3" fill="{color}">{esc(text.upper())}</text>')


def constellation(x: int, y: int, color: str, seed: int) -> str:
    rng = random.Random(seed)
    pts = [(x + rng.randint(-28, 28), y + rng.randint(-14, 14)) for _ in range(4)]
    path = " ".join(f"{'M' if i == 0 else 'L'}{a},{b}" for i, (a, b) in enumerate(pts))
    dots = "".join(f'<circle cx="{a}" cy="{b}" r="1.8" fill="{color}"/>' for a, b in pts)
    return f'<g opacity=".7"><path d="{path}" fill="none" stroke="{color}" stroke-opacity=".4"/>{dots}</g>'


# ── panels ────────────────────────────────────────────────────────────────────

def banner(c: dict) -> str:
    W, H = 1200, 300
    b = c["banner"]
    # Network on the right, edges firing in sequence.
    layers, xs = [[85, 150, 215], [65, 120, 180, 235], [115, 185]], [860, 980, 1100]
    edges, nodes, k = [], [], 0
    for li in range(len(layers) - 1):
        for y1 in layers[li]:
            for y2 in layers[li + 1]:
                edges.append(
                    f'<line x1="{xs[li]}" y1="{y1}" x2="{xs[li + 1]}" y2="{y2}" stroke="url(#acc)" '
                    f'stroke-width="1.1" stroke-dasharray="4 12" opacity=".55"><animate '
                    f'attributeName="stroke-dashoffset" from="64" to="0" dur="3s" '
                    f'begin="{(k * .37) % 3:.2f}s" repeatCount="indefinite"/></line>')
                k += 1
    for li, ys in enumerate(layers):
        for i, y in enumerate(ys):
            col = ACCENTS[(li + i) % 4]
            nodes.append(
                f'<circle cx="{xs[li]}" cy="{y}" r="5" fill="{col}" filter="url(#glow)">'
                f'<animate attributeName="r" values="4;6.5;4" dur="2.6s" begin="{(li + i) * .45:.2f}s" '
                f'repeatCount="indefinite"/></circle>')

    # Typed prompt cycling through interests; mono font, so width ≈ 0.6em per char.
    words, fs, x0, y = b["interests"], 22, 84, 232
    cw, step, T = fs * 0.6, 4.0, 4.0 * len(b["interests"])
    clips, texts, cur_x, cur_t = [], [], [], []
    for i, wd in enumerate(words):
        t0, wpx = i * step, len(wd) * cw
        kt = [0, t0 / T, (t0 + 1.1) / T, (t0 + 3.4) / T, (t0 + 3.4) / T + 1e-4, 1]
        clips.append(
            f'<clipPath id="t{i}"><rect x="{x0}" y="{y - fs}" height="{fs + 8}" width="0">'
            f'<animate attributeName="width" values="0;0;{wpx:.0f};{wpx:.0f};0;0" '
            f'keyTimes="{";".join(f"{v:.4f}" for v in kt)}" dur="{T}s" repeatCount="indefinite"/></rect></clipPath>')
        texts.append(f'<text x="{x0}" y="{y}" clip-path="url(#t{i})">{esc(wd)}</text>')
        cur_t += [t0 / T, (t0 + 1.1) / T, (t0 + 3.4) / T, (t0 + 3.4) / T + 1e-4]
        cur_x += [x0, x0 + wpx, x0 + wpx, x0]
    cur_t, cur_x = [0] + cur_t + [1], [x0] + cur_x + [x0]
    cursor = (f'<rect x="{x0}" y="{y - fs + 3}" width="11" height="{fs}" fill="{CYAN}" opacity=".9">'
              f'<animate attributeName="x" values="{";".join(f"{v:.0f}" for v in cur_x)}" '
              f'keyTimes="{";".join(f"{v:.4f}" for v in cur_t)}" dur="{T}s" repeatCount="indefinite"/>'
              f'<animate attributeName="opacity" values="1;1;0;0" keyTimes="0;.5;.5;1" dur="1s" '
              f'repeatCount="indefinite"/></rect>')

    body = f'''{panel(W, H)}
<ellipse cx="980" cy="150" rx="200" ry="90" fill="{VIOLET}" opacity=".14" filter="url(#soft)"/>
{stars(W, H, 46, 7)}
<g>{"".join(edges)}{"".join(nodes)}</g>
<text x="56" y="88" font-family="{MONO}" font-size="13" font-weight="700" letter-spacing="3" fill="{VIOLET}">{esc(b["eyebrow"].upper())}</text>
<text x="52" y="160" font-family="{SANS}" font-size="62" font-weight="800" letter-spacing="-1.5" fill="{TEXT}">{esc(b["name"])}</text>
<rect x="56" y="180" width="64" height="3" rx="1.5" fill="url(#acc)"/>
<text x="56" y="{y}" font-family="{MONO}" font-size="{fs}" font-weight="700" fill="{CYAN}">›</text>
<g font-family="{MONO}" font-size="{fs}" fill="{TEXT}">{"".join(texts)}</g>
{cursor}
<text x="{W - 40}" y="{H - 28}" text-anchor="end" font-family="{MONO}" font-size="11" letter-spacing="2" fill="{DIM}">GITHUB.COM/{USER.upper()}</text>'''
    return svg(W, H, body, f'{b["name"]}: {b["eyebrow"]}', "".join(clips))


def hero(tiles: list[tuple[str, int, str]]) -> str:
    W, H, gap = 1200, 150, 20
    tw = (W - gap * (len(tiles) - 1)) / len(tiles)
    out, defs = [], []
    for i, (name, value, sub) in enumerate(tiles):
        col, x = ACCENTS[i % 4], i * (tw + gap)
        defs.append(f'<linearGradient id="n{i}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff"/>'
                    f'<stop offset="1" stop-color="{col}"/></linearGradient>')
        out.append(f'''<g transform="translate({x:.1f},0)">
<rect x=".5" y=".5" width="{tw - 1:.1f}" height="{H - 1}" rx="14" fill="url(#bg)" stroke="{col}" stroke-opacity=".35"/>
{constellation(int(tw) - 46, 30, col, i)}
<text x="{tw / 2:.1f}" y="76" text-anchor="middle" font-family="{SANS}" font-size="50" font-weight="800" fill="url(#n{i})" filter="url(#glow)">{value}</text>
<text x="{tw / 2:.1f}" y="106" text-anchor="middle" font-family="{MONO}" font-size="12" font-weight="700" letter-spacing="3" fill="{col}">{esc(name.upper())}</text>
<text x="{tw / 2:.1f}" y="126" text-anchor="middle" font-family="{MONO}" font-size="10.5" letter-spacing="1" fill="{MUTED}">{esc(sub)}</text>
</g>''')
    return svg(W, H, "".join(out), ", ".join(f"{v} {n}" for n, v, _ in tiles), "".join(defs))


def terminal(rows: list[tuple[str, str]]) -> str:
    W, H = 590, 330
    host = CFG["banner"]["name"].split()[0].lower() + "@utn"
    lines = []
    for i, (k, v) in enumerate(rows):
        yy = 122 + i * 28
        lines.append(f'<text x="28" y="{yy}" fill="{VIOLET}">{esc(k)}</text>'
                     f'<text x="140" y="{yy}" fill="{TEXT}">{esc(clip(v, 46))}</text>')
    yb = 122 + len(rows) * 28 + 14
    body = f'''{panel(W, H)}
<path d="M16 .5 H{W - 16} a15.5 15.5 0 0 1 15.5 15.5 V40 H.5 V16 A15.5 15.5 0 0 1 16 .5z" fill="#11111b"/>
<line x1="0" y1="40" x2="{W}" y2="40" stroke="{BORDER}"/>
<circle cx="24" cy="20" r="5.5" fill="#f87171"/><circle cx="44" cy="20" r="5.5" fill="#fbbf24"/><circle cx="64" cy="20" r="5.5" fill="#34d399"/>
<text x="{W / 2}" y="25" text-anchor="middle" font-family="{MONO}" font-size="12" fill="{MUTED}">{esc(host)}: ~</text>
<g font-family="{MONO}" font-size="14">
<text x="28" y="80"><tspan fill="{CYAN}">{esc(host)}</tspan><tspan fill="{MUTED}">:~$</tspan></text>
<text x="{28 + (len(host) + 4) * 8.4:.0f}" y="80" fill="{TEXT}">whoami</text>
{"".join(lines)}
<text x="28" y="{yb}"><tspan fill="{CYAN}">{esc(host)}</tspan><tspan fill="{MUTED}">:~$</tspan></text>
<rect x="{28 + (len(host) + 4) * 8.4:.0f}" y="{yb - 13}" width="9" height="17" fill="{CYAN}"><animate attributeName="opacity" values="1;1;0;0" keyTimes="0;.5;.5;1" dur="1s" repeatCount="indefinite"/></rect>
</g>'''
    return svg(W, H, body, "whoami: " + "; ".join(f"{k} {v}" for k, v in rows))


def latest_papers(pubs: list[dict]) -> str:
    W, H = 590, 330
    rows = []
    for i, p in enumerate(pubs[:4]):
        y = 82 + i * 56
        col = ACCENTS[i % 4]
        rows.append(f'''<rect x="28" y="{y}" width="58" height="26" rx="6" fill="{col}" fill-opacity=".08" stroke="{col}" stroke-opacity=".5"/>
<text x="57" y="{y + 18}" text-anchor="middle" font-family="{MONO}" font-size="12" fill="{col}">{p["year"]}</text>
<text x="102" y="{y + 12}" font-family="{SANS}" font-size="14" font-weight="600" fill="{TEXT}">{esc(clip(p["title"], 58))}</text>
<text x="102" y="{y + 31}" font-family="{MONO}" font-size="10.5" fill="{MUTED}">{esc(clip(p["venue"], 66))}</text>''')
    body = f'''{panel(W, H)}
{label(28, 46, "Latest papers", CYAN)}
{constellation(W - 60, 40, CYAN, 11)}
{"".join(rows)}
<text x="28" y="{H - 22}" font-family="{MONO}" font-size="10.5" letter-spacing="1.5" fill="{DIM}">SYNCED FROM OPENALEX · CLICK FOR GOOGLE SCHOLAR ↗</text>'''
    return svg(W, H, body, "Latest papers: " + "; ".join(p["title"] for p in pubs[:4]))


def art(kind: str, cx: int, cy: int) -> str:
    if kind == "globe":
        r = 62
        mer = "".join(f'<ellipse cx="{cx}" cy="{cy}" rx="{rx}" ry="{r}" fill="none" stroke="{CYAN}" stroke-opacity=".35"/>'
                      for rx in (18, 40))
        lat = "".join(f'<ellipse cx="{cx}" cy="{cy + dy}" rx="{(r * r - dy * dy) ** .5:.0f}" ry="7" fill="none" '
                      f'stroke="{CYAN}" stroke-opacity=".25"/>' for dy in (-34, 0, 34))
        px, py = cx + 16, cy - 20
        return f'''<circle cx="{cx}" cy="{cy}" r="{r}" fill="{CYAN}" fill-opacity=".04" stroke="{CYAN}" stroke-opacity=".6"/>{mer}{lat}
<circle cx="{px}" cy="{py}" r="4" fill="{VIOLET}" filter="url(#glow)"/>
<circle cx="{px}" cy="{py}" r="4" fill="none" stroke="{VIOLET}"><animate attributeName="r" values="4;20" dur="2s" repeatCount="indefinite"/><animate attributeName="opacity" values="1;0" dur="2s" repeatCount="indefinite"/></circle>'''
    blobs = []
    for i, (dx, dy, r, col) in enumerate([(-22, -14, 38, VIOLET), (22, 6, 34, CYAN), (-4, 26, 28, "#f0abfc")]):
        blobs.append(f'<circle cx="{cx + dx}" cy="{cy + dy}" r="{r}" fill="{col}" opacity=".55" filter="url(#soft)">'
                     f'<animateTransform attributeName="transform" type="translate" values="0 0;{6 - 6 * i} {4 * i - 4};0 0" '
                     f'dur="{6 + i}s" repeatCount="indefinite"/></circle>')
    stroke = (f'<path d="M{cx - 60},{cy + 40} C{cx - 30},{cy - 50} {cx + 20},{cy + 50} {cx + 60},{cy - 40}" fill="none" '
              f'stroke="url(#acc)" stroke-width="3" stroke-linecap="round" stroke-dasharray="220" stroke-dashoffset="220">'
              f'<animate attributeName="stroke-dashoffset" values="220;0;0;220" keyTimes="0;.4;.8;1" dur="5s" repeatCount="indefinite"/></path>')
    return "".join(blobs) + stroke


def project_card(f: dict, repo: dict) -> str:
    W, H = 590, 230
    lines = textwrap.wrap(f["blurb"], 40)[:3]
    blurb = "".join(f'<tspan x="28" dy="{0 if i == 0 else 22}">{esc(l)}</tspan>' for i, l in enumerate(lines))
    meta, x = [], 28
    lang = repo.get("primaryLanguage")
    if lang:
        meta.append(f'<circle cx="{x + 5}" cy="{H - 33}" r="5" fill="{lang["color"] or MUTED}"/>'
                    f'<text x="{x + 16}" y="{H - 29}">{esc(lang["name"])}</text>')
        x += 30 + 8 * len(lang["name"])
    if repo:
        meta.append(f'<text x="{x}" y="{H - 29}">★ {repo["stargazerCount"]}</text>')
        x += 50
    if f.get("demo"):
        meta.append(f'<text x="{x}" y="{H - 29}" fill="{CYAN}" font-weight="700">LIVE DEMO ↗</text>')
    body = f'''{panel(W, H)}
{art(f.get("art", "globe"), 470, 112)}
{label(28, 44, f.get("tag", ""), VIOLET)}
<text x="28" y="88" font-family="{SANS}" font-size="28" font-weight="800" letter-spacing="-.5" fill="{TEXT}">{esc(f["title"])}</text>
<text x="28" y="120" font-family="{SANS}" font-size="15" fill="{MUTED}">{blurb}</text>
<g font-family="{MONO}" font-size="12" letter-spacing="1" fill="{MUTED}">{"".join(meta)}</g>'''
    return svg(W, H, body, f'{f["title"]}: {f["blurb"]}')


def contributions(cal: dict) -> str:
    W, H = 1200, 250
    weeks = cal["weeks"]
    counts = sorted(d["contributionCount"] for w in weeks for d in w["contributionDays"] if d["contributionCount"])
    q = [counts[int(len(counts) * f)] for f in (.25, .5, .75)] if counts else [1, 2, 3]
    ramp = ["#15151f", "#2e1065", "#5b21b6", "#8b5cf6", CYAN]
    cell, gap = 14, 4
    gx = (W - len(weeks) * (cell + gap)) / 2
    gy = 92
    cells, months, last_m = [], [], None
    for wi, w in enumerate(weeks):
        x = gx + wi * (cell + gap)
        for d in w["contributionDays"]:
            n = d["contributionCount"]
            lvl = 0 if n == 0 else 1 + sum(n > t for t in q)
            wd = dt.date.fromisoformat(d["date"]).isoweekday() % 7
            glow = ' filter="url(#glow)"' if lvl == 4 else ""
            cells.append(f'<rect x="{x:.0f}" y="{gy + wd * (cell + gap)}" width="{cell}" height="{cell}" rx="3" '
                         f'fill="{ramp[lvl]}"{glow}/>')
        first = dt.date.fromisoformat(w["contributionDays"][0]["date"])
        m = first.strftime("%b")
        # Label a month at the week holding its 1st, so partial edge months don't collide.
        if m != last_m and not (wi == 0 and first.day > 7) and wi < len(weeks) - 2:
            months.append(f'<text x="{x:.0f}" y="{gy - 12}">{m.upper()}</text>')
            last_m = m
    gw = len(weeks) * (cell + gap)
    legend = "".join(f'<rect x="{W - 150 + i * 18}" y="{H - 36}" width="12" height="12" rx="3" fill="{c}"/>'
                     for i, c in enumerate(ramp))
    body = f'''{panel(W, H)}
{label(40, 46, "Contributions · last 12 months", VIOLET)}
<text x="{W - 40}" y="50" text-anchor="end" font-family="{SANS}" font-size="30" font-weight="800" fill="{TEXT}" filter="url(#glow)">{cal["totalContributions"]}</text>
<g font-family="{MONO}" font-size="10" letter-spacing="1.5" fill="{DIM}">{"".join(months)}</g>
{"".join(cells)}
<rect x="{gx:.0f}" y="{gy - 6}" width="40" height="{7 * (cell + gap) + 8}" fill="url(#scan)" opacity=".7">
  <animate attributeName="x" values="{gx - 40:.0f};{gx + gw:.0f}" dur="7s" repeatCount="indefinite"/></rect>
<text x="40" y="{H - 26}" font-family="{MONO}" font-size="10.5" letter-spacing="1.5" fill="{DIM}">SYNCED DAILY FROM GITHUB</text>
<text x="{W - 160}" y="{H - 26}" text-anchor="end" font-family="{MONO}" font-size="10.5" fill="{DIM}">LESS</text>{legend}
<text x="{W - 54}" y="{H - 26}" font-family="{MONO}" font-size="10.5" fill="{DIM}">MORE</text>'''
    scan = (f'<linearGradient id="scan" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="{CYAN}" stop-opacity="0"/>'
            f'<stop offset=".5" stop-color="{CYAN}" stop-opacity=".18"/><stop offset="1" stop-color="{CYAN}" stop-opacity="0"/></linearGradient>')
    return svg(W, H, body, f'{cal["totalContributions"]} contributions in the last 12 months', scan)


def divider() -> str:
    W, H = 1200, 24
    body = f'''<linearGradient id="fade" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="{VIOLET}" stop-opacity="0"/>
<stop offset=".5" stop-color="{VIOLET}" stop-opacity=".6"/><stop offset="1" stop-color="{CYAN}" stop-opacity="0"/></linearGradient>
<rect x="0" y="11.5" width="{W}" height="1" fill="url(#fade)"/>
<rect x="{W / 2 - 5}" y="7" width="10" height="10" transform="rotate(45 {W / 2} 12)" fill="#06060a" stroke="{CYAN}" filter="url(#glow)"/>'''
    return svg(W, H, body, "")


# ── README ────────────────────────────────────────────────────────────────────

def pubs_md(pubs: list[dict]) -> str:
    return "\n".join(f"- [{p['title']}]({p['url']})  \n  <sub>{esc(p['venue'])} · {p['year']}</sub>" for p in pubs)


def replace_block(text: str, name: str, body: str) -> str:
    pat = re.compile(rf"(<!-- AUTO:{name}:START -->).*?(<!-- AUTO:{name}:END -->)", re.S)
    if not pat.search(text):
        sys.exit(f"README is missing the AUTO:{name} markers")
    return pat.sub(lambda m: f"{m.group(1)}\n{body}\n{m.group(2)}", text)


def write(name: str, content: str) -> None:
    (ASSETS / f"{name}.svg").write_text(content)


def main() -> None:
    ASSETS.mkdir(exist_ok=True)
    for old in ASSETS.glob("*.svg"):
        old.unlink()
    user = fetch_user()
    pubs, citations, coauthors = fetch_openalex()
    repos = user["repositories"]
    cal = user["contributionsCollection"]["contributionCalendar"]
    plural = lambda n, w: f"{n} {w}{'s' * (n != 1)}"
    live = dict(papers=plural(len(pubs), "paper"), citations=plural(citations, "citation"),
                repos=repos["totalCount"],
                stars=sum(r["stargazerCount"] for r in repos["nodes"] if not r["isFork"]))

    write("banner", banner(CFG))
    write("divider", divider())
    write("stats", hero([
        ("papers", len(pubs), "indexed on openalex"),
        ("co-authors", coauthors, "across all papers"),
        ("repositories", repos["totalCount"], "public on github"),
        ("contributions", cal["totalContributions"], "last 12 months"),
    ]))
    write("whoami", terminal([(r["key"], r["value"].format(**live)) for r in CFG["whoami"]]))
    write("papers", latest_papers(pubs))
    write("contributions", contributions(cal))

    cards = []
    for f in CFG["featured"]:
        repo = fetch_repo(f["repo"])
        stem = "project-" + re.sub(r"\W+", "-", f["title"].lower()).strip("-")
        write(stem, project_card(f, repo))
        href = f.get("demo") or repo.get("url") or f"https://github.com/{f['repo']}"
        cards.append(f'  <a href="{esc(href)}"><img src="assets/{stem}.svg" alt="{esc(f["title"])}: '
                     f'{esc(f["blurb"])}" width="49%"></a>')

    text = README.read_text()
    text = replace_block(text, "PROJECTS", '<p align="center">\n' + "\n".join(cards) + "\n</p>")
    text = replace_block(text, "PUBLICATIONS", f"<details>\n<summary><b>All {len(pubs)} papers</b></summary>\n\n"
                                               f"{pubs_md(pubs)}\n\n</details>")
    README.write_text(text)
    print(f"ok: {len(pubs)} papers, {coauthors} co-authors, {len(cards)} projects")


if __name__ == "__main__":
    main()
