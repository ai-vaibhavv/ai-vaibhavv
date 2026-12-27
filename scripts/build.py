#!/usr/bin/env python3
"""Regenerate the dynamic parts of the profile README.

Writes the SVG cards in assets/ and fills every
<!-- AUTO:<NAME>:START --> ... <!-- AUTO:<NAME>:END --> block in README.md.
Standard library only. Needs a GitHub token in GITHUB_TOKEN (or GH_TOKEN).
"""
from __future__ import annotations

import html
import json
import os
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
FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif"

THEMES = {
    "dark": dict(bg="#0d1117", border="#30363d", text="#e6edf3", muted="#8b949e",
                 a1="#a78bfa", a2="#22d3ee"),
    "light": dict(bg="#ffffff", border="#d0d7de", text="#1f2328", muted="#59636e",
                  a1="#7c3aed", a2="#0891b2"),
}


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
      contributionsCollection { contributionCalendar { totalContributions } }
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
        out.append(dict(title=w["title"], year=w.get("publication_year"), venue=venue,
                        url=w.get("doi") or w.get("id"), preprint=w.get("type") == "preprint"))
    return out, author.get("cited_by_count") or 0


# ── SVGs ──────────────────────────────────────────────────────────────────────

def esc(s) -> str:
    return html.escape(str(s), quote=True)


def gradient(c: dict) -> str:
    return (f'<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{c["a1"]}"/>'
            f'<stop offset="1" stop-color="{c["a2"]}"/></linearGradient></defs>')


def header_svg(c: dict) -> str:
    h = CFG["header"]
    W, H = 1200, 250
    # A small network on the right whose edges fire in sequence.
    layers, xs = [[55, 125, 195], [35, 95, 155, 215], [90, 160]], [880, 1000, 1120]
    edges, nodes, k = [], [], 0
    for li in range(len(layers) - 1):
        for y1 in layers[li]:
            for y2 in layers[li + 1]:
                edges.append(
                    f'<line x1="{xs[li]}" y1="{y1}" x2="{xs[li+1]}" y2="{y2}" stroke="url(#g)" stroke-width="1.2" '
                    f'stroke-dasharray="5 11" opacity=".5"><animate attributeName="stroke-dashoffset" from="64" '
                    f'to="0" dur="3s" begin="{(k * .37) % 3:.2f}s" repeatCount="indefinite"/></line>')
                k += 1
    for li, ys in enumerate(layers):
        for i, y in enumerate(ys):
            nodes.append(
                f'<circle cx="{xs[li]}" cy="{y}" r="7" fill="{c["bg"]}" stroke="url(#g)" stroke-width="2">'
                f'<animate attributeName="r" values="6;8.5;6" dur="2.4s" begin="{(li + i) * .4:.1f}s" '
                f'repeatCount="indefinite"/></circle>')
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img" aria-label="{esc(h["name"])}">
{gradient(c)}
<rect width="{W}" height="{H}" fill="{c["bg"]}"/>
<g font-family="{FONT}">
  <text x="6" y="112" font-size="64" font-weight="700" fill="{c["text"]}" letter-spacing="-1.5">{esc(h["name"])}</text>
  <text x="9" y="156" font-size="22" fill="{c["muted"]}">{esc(h["role"])}</text>
  <text x="9" y="194" font-size="20" font-weight="600" fill="url(#g)">{esc(h["tagline"])}</text>
</g>
<g>{"".join(edges)}{"".join(nodes)}</g>
</svg>'''


def project_svg(f: dict, repo: dict):
    def render(c: dict) -> str:
        W, H = 580, 190
        lines = textwrap.wrap(f["blurb"], 58)[:3]
        blurb = "".join(f'<tspan x="28" dy="{0 if i == 0 else 23}">{esc(l)}</tspan>' for i, l in enumerate(lines))
        meta, x = [], 28
        lang = repo.get("primaryLanguage")
        if lang:
            meta.append(f'<circle cx="{x + 5}" cy="157" r="5" fill="{lang["color"] or c["muted"]}"/>'
                        f'<text x="{x + 16}" y="162">{esc(lang["name"])}</text>')
            x += 30 + 8 * len(lang["name"])
        if repo:
            meta.append(f'<text x="{x}" y="162">★ {repo["stargazerCount"]}</text>')
            x += 50
        if f.get("demo"):
            meta.append(f'<text x="{x}" y="162" fill="url(#g)" font-weight="600">live demo ↗</text>')
        return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img" aria-label="{esc(f["title"])}">
{gradient(c)}
<rect x=".5" y=".5" width="{W-1}" height="{H-1}" rx="12" fill="{c["bg"]}" stroke="{c["border"]}"/>
<rect x="28" y="28" width="28" height="3" rx="1.5" fill="url(#g)"/>
<g font-family="{FONT}">
  <text x="28" y="66" font-size="24" font-weight="700" fill="{c["text"]}">{esc(f["title"])}</text>
  <text x="28" y="98" font-size="16" fill="{c["muted"]}">{blurb}</text>
  <g font-size="13" fill="{c["muted"]}">{"".join(meta)}</g>
</g>
</svg>'''
    return render


def stats_svg(stats: dict):
    def render(c: dict) -> str:
        W, H = 1200, 90
        col = W / len(stats)
        cells = "".join(
            f'<g transform="translate({i * col + 8:.0f},0)">'
            f'<text y="44" font-size="36" font-weight="700" fill="{c["text"]}">{esc(v)}</text>'
            f'<text y="74" font-size="15" fill="{c["muted"]}">{esc(k)}</text></g>'
            for i, (k, v) in enumerate(stats.items()))
        label = ", ".join(f"{v} {k}" for k, v in stats.items())
        return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img" aria-label="{esc(label)}">
<rect width="{W}" height="{H}" fill="{c["bg"]}"/>
<g font-family="{FONT}">{cells}</g>
</svg>'''
    return render


def write_themed(stem: str, render) -> None:
    for theme, c in THEMES.items():
        (ASSETS / f"{stem}-{theme}.svg").write_text(render(c))


def picture(stem: str, alt: str, width: str) -> str:
    return (f'<picture><source media="(prefers-color-scheme: dark)" srcset="assets/{stem}-dark.svg">'
            f'<img alt="{esc(alt)}" src="assets/{stem}-light.svg" width="{width}"></picture>')


# ── README sections ───────────────────────────────────────────────────────────

def featured_md() -> str:
    cards = []
    for f in CFG["featured"]:
        repo = fetch_repo(f["repo"])
        stem = "project-" + re.sub(r"\W+", "-", f["title"].lower()).strip("-")
        write_themed(stem, project_svg(f, repo))
        href = f.get("demo") or repo.get("url") or f"https://github.com/{f['repo']}"
        cards.append(f'<a href="{esc(href)}">{picture(stem, f["title"] + ": " + f["blurb"], "49%")}</a>')
    return "<p>\n" + "\n".join(cards) + "\n</p>"


def pubs_md(pubs: list[dict]) -> str:
    out = []
    for p in pubs:
        venue = "arXiv preprint" if p["preprint"] else p["venue"]
        out.append(f"- [{p['title']}]({p['url']})  \n  <sub>{esc(venue)} · {p['year']}</sub>")
    return "\n".join(out)


def replace_block(text: str, name: str, body: str) -> str:
    pat = re.compile(rf"(<!-- AUTO:{name}:START -->).*?(<!-- AUTO:{name}:END -->)", re.S)
    if not pat.search(text):
        sys.exit(f"README is missing the AUTO:{name} markers")
    return pat.sub(lambda m: f"{m.group(1)}\n{body}\n{m.group(2)}", text)


def main() -> None:
    ASSETS.mkdir(exist_ok=True)
    for old in ASSETS.glob("project-*.svg"):
        old.unlink()
    user = fetch_user()
    pubs, citations = fetch_openalex()
    repos = user["repositories"]
    stats = {
        "papers": len(pubs),
        "citations": citations,
        "public repos": repos["totalCount"],
        "stars": sum(r["stargazerCount"] for r in repos["nodes"] if not r["isFork"]),
        "contributions, last 12 months": user["contributionsCollection"]["contributionCalendar"]["totalContributions"],
    }
    write_themed("header", header_svg)
    write_themed("stats", stats_svg(stats))

    text = README.read_text()
    text = replace_block(text, "FEATURED", featured_md())
    text = replace_block(text, "PUBLICATIONS", pubs_md(pubs))
    README.write_text(text)
    print(f"ok: {len(pubs)} papers, {len(CFG['featured'])} projects")


if __name__ == "__main__":
    main()
