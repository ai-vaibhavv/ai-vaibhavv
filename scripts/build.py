#!/usr/bin/env python3
"""Regenerate the dynamic parts of the profile README.

Fills every <!-- AUTO:<NAME>:START --> ... <!-- AUTO:<NAME>:END --> block in
README.md and writes the SVG cards in assets/. Standard library only.

Needs a GitHub token in GITHUB_TOKEN (or GH_TOKEN) for the GraphQL API.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import os
import re
import sys
import tomllib
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
ASSETS = ROOT / "assets"
CFG = tomllib.loads((ROOT / "profile.toml").read_text())
USER = CFG["github_user"]
UA = {"User-Agent": f"{USER}-profile-readme"}

THEMES = {
    "dark": dict(bg="#0d1117", panel="#161b22", border="#30363d", text="#e6edf3",
                 muted="#8b949e", a1="#a78bfa", a2="#22d3ee"),
    "light": dict(bg="#ffffff", panel="#f6f8fa", border="#d0d7de", text="#1f2328",
                  muted="#59636e", a1="#7c3aed", a2="#0891b2"),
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


PROFILE_Q = """
query($login: String!) {
  user(login: $login) {
    followers { totalCount }
    contributionsCollection { contributionCalendar { totalContributions } }
    repositories(first: 100, ownerAffiliations: OWNER, privacy: PUBLIC,
                 orderBy: {field: PUSHED_AT, direction: DESC}) {
      totalCount
      nodes {
        name nameWithOwner description url isFork isArchived stargazerCount pushedAt
        primaryLanguage { name color }
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
          edges { size node { name color } }
        }
      }
    }
  }
}"""


def fetch_repo(owner_name: str) -> dict:
    owner, name = owner_name.split("/")
    q = """query($o:String!,$n:String!){ repository(owner:$o,name:$n){
      url isPrivate stargazerCount description primaryLanguage{name color} } }"""
    repo = graphql(q, optional=True, o=owner, n=name)["repository"] or {}
    # Private (or deleted) repos: show the card, but no code link or live stats.
    return {} if repo.get("isPrivate") else repo


def readme_summary(owner_name: str) -> str | None:
    """First prose paragraph of a repo's README, for repos without a description."""
    owner, name = owner_name.split("/")
    q = """query($o:String!,$n:String!){ repository(owner:$o,name:$n){
      a: object(expression:"HEAD:README.md"){ ... on Blob { text } }
      b: object(expression:"HEAD:readme.md"){ ... on Blob { text } } } }"""
    repo = graphql(q, optional=True, o=owner, n=name)["repository"] or {}
    text = ((repo.get("a") or repo.get("b")) or {}).get("text") or ""
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    text = re.sub(r"<[^>]+>", "", text)
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para or para[0] in "#!|>[-*=<" or para.startswith(("---", "    ")):
            continue
        para = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", para)
        para = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", para)
        para = re.sub(r"[*_`]", "", " ".join(para.split()))
        if len(para) >= 25:
            return para if len(para) <= 150 else para[:147].rsplit(" ", 1)[0] + "…"
    return None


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
            title=w["title"], year=w.get("publication_year"), venue=venue,
            url=w.get("doi") or w.get("id"), cites=w.get("cited_by_count") or 0,
            preprint=w.get("type") == "preprint",
            authors=[a["author"]["display_name"] for a in w.get("authorships", [])],
        ))
    return out, author.get("cited_by_count") or 0


# ── rendering helpers ─────────────────────────────────────────────────────────

def esc(s) -> str:
    return html.escape(str(s), quote=True)


def picture(stem: str, alt: str, width: str | None = None) -> str:
    w = f' width="{width}"' if width else ""
    return (f'<picture>\n  <source media="(prefers-color-scheme: dark)" srcset="assets/{stem}-dark.svg">\n'
            f'  <img alt="{esc(alt)}" src="assets/{stem}-light.svg"{w}>\n</picture>')


def month(iso: str) -> str:
    return dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).strftime("%b %Y")


def write_themed(stem: str, render) -> None:
    for theme, c in THEMES.items():
        (ASSETS / f"{stem}-{theme}.svg").write_text(render(c))


FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif"


# ── SVGs ──────────────────────────────────────────────────────────────────────

def header_svg(c: dict) -> str:
    h = CFG["header"]
    W, H = 1200, 300
    # A small 3-layer network on the right whose edges "fire" in sequence.
    layers = [[70, 150, 230], [50, 115, 185, 250], [100, 200]]
    xs = [860, 990, 1120]
    nodes, edges, k = [], [], 0
    for li in range(len(layers) - 1):
        for y1 in layers[li]:
            for y2 in layers[li + 1]:
                d = (k * 0.37) % 3
                edges.append(
                    f'<line x1="{xs[li]}" y1="{y1}" x2="{xs[li+1]}" y2="{y2}" stroke="url(#g)" '
                    f'stroke-width="1.4" stroke-dasharray="6 10" opacity=".55">'
                    f'<animate attributeName="stroke-dashoffset" from="64" to="0" dur="3s" '
                    f'begin="{d:.2f}s" repeatCount="indefinite"/></line>')
                k += 1
    for li, ys in enumerate(layers):
        for i, y in enumerate(ys):
            nodes.append(
                f'<circle cx="{xs[li]}" cy="{y}" r="9" fill="{c["panel"]}" stroke="url(#g)" stroke-width="2.5">'
                f'<animate attributeName="r" values="8;10.5;8" dur="2.4s" begin="{(li + i) * .4:.1f}s" '
                f'repeatCount="indefinite"/></circle>')
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img" aria-label="{esc(h["name"])}">
<defs>
  <linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{c["a1"]}"/><stop offset="1" stop-color="{c["a2"]}"/></linearGradient>
  <radialGradient id="glow" cx=".78" cy=".5" r=".45"><stop offset="0" stop-color="{c["a1"]}" stop-opacity=".16"/><stop offset="1" stop-color="{c["a1"]}" stop-opacity="0"/></radialGradient>
  <pattern id="dots" width="22" height="22" patternUnits="userSpaceOnUse"><circle cx="1" cy="1" r="1" fill="{c["border"]}"/></pattern>
</defs>
<rect width="{W}" height="{H}" rx="18" fill="{c["bg"]}"/>
<rect width="{W}" height="{H}" rx="18" fill="url(#dots)" opacity=".7"/>
<rect width="{W}" height="{H}" rx="18" fill="url(#glow)"/>
<rect x=".5" y=".5" width="{W-1}" height="{H-1}" rx="18" fill="none" stroke="{c["border"]}"/>
<g font-family="{FONT}">
  <text x="64" y="112" font-size="20" fill="{c["muted"]}" letter-spacing="3">HI, I'M</text>
  <text x="62" y="172" font-size="58" font-weight="700" fill="{c["text"]}">{esc(h["name"])}</text>
  <rect x="64" y="192" width="120" height="4" rx="2" fill="url(#g)"/>
  <text x="64" y="232" font-size="21" fill="{c["text"]}" opacity=".9">{esc(h["role"])}</text>
  <text x="64" y="264" font-size="18" fill="url(#g)" font-weight="600">{esc(h["tagline"])}</text>
</g>
<g>{"".join(edges)}{"".join(nodes)}</g>
</svg>'''


def stats_svg(stats: dict, langs: list[tuple[str, str, float]]):
    def render(c: dict) -> str:
        W, H = 840, 230
        items = list(stats.items())
        col = (W - 64) / len(items)
        cells = "".join(
            f'<g transform="translate({32 + i * col:.1f},40)">'
            f'<text font-size="30" font-weight="700" fill="{c["text"]}">{esc(v)}</text>'
            f'<text y="26" font-size="13" fill="{c["muted"]}" letter-spacing=".5">{esc(k.upper())}</text></g>'
            for i, (k, v) in enumerate(items))
        bar, x, bw = [], 32.0, W - 64
        for name, color, share in langs:
            w = bw * share
            bar.append(f'<rect x="{x:.1f}" y="118" width="{max(w - 2, 1):.1f}" height="12" fill="{color}"/>')
            x += w
        legend = []
        for i, (name, color, share) in enumerate(langs):
            lx, ly = 32 + (i % 4) * (bw / 4), 160 + (i // 4) * 26
            legend.append(f'<circle cx="{lx + 6}" cy="{ly - 4}" r="5" fill="{color}"/>'
                          f'<text x="{lx + 18}" y="{ly}" font-size="13" fill="{c["text"]}">{esc(name)} '
                          f'<tspan fill="{c["muted"]}">{share * 100:.0f}%</tspan></text>')
        return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img" aria-label="GitHub stats">
<defs><clipPath id="r"><rect x="32" y="118" width="{bw}" height="12" rx="6"/></clipPath></defs>
<rect x=".5" y=".5" width="{W-1}" height="{H-1}" rx="14" fill="{c["panel"]}" stroke="{c["border"]}"/>
<g font-family="{FONT}">{cells}
<text x="32" y="104" font-size="13" fill="{c["muted"]}" letter-spacing=".5">PRIMARY LANGUAGE OF PUBLIC REPOS</text>
<g clip-path="url(#r)">{"".join(bar)}</g>{"".join(legend)}</g>
</svg>'''
    return render


# ── README sections ───────────────────────────────────────────────────────────

def featured_md() -> str:
    cells = []
    for f in CFG.get("featured", []):
        r = fetch_repo(f["repo"])
        lang = (r.get("primaryLanguage") or {}).get("name")
        parts = [f"`{lang}`" if lang else "", f"★ {r['stargazerCount']}" if r else ""]
        if f.get("demo"):
            parts.append(f'<a href="{esc(f["demo"])}"><b>live demo ↗</b></a>')
        if r:
            parts.append(f'<a href="{esc(r["url"])}">code</a>')
        cells.append(f'<td width="50%" valign="top">\n\n### {esc(f["title"])}\n{f["blurb"]}\n\n'
                     '<sub>' + " · ".join(p for p in parts if p) + '</sub>\n\n</td>')
    rows = ["<tr>\n" + "\n".join(cells[i:i + 2]) + "\n</tr>" for i in range(0, len(cells), 2)]
    return "<table>\n" + "\n".join(rows) + "\n</table>"


def recent_md(repos: list[dict]) -> str:
    skip = set(CFG["repos"]["exclude"]) | {f["repo"].split("/")[1] for f in CFG.get("featured", [])
                                           if f["repo"].startswith(USER + "/")}
    picked = [r for r in repos if not (r["isFork"] or r["isArchived"] or r["name"] in skip)]
    lines = ["| Project | What it is | Lang | Last push |", "|:--|:--|:--|:--|"]
    for r in picked[: CFG["repos"]["recent_count"]]:
        desc = r["description"] or readme_summary(r["nameWithOwner"]) or "<sub><i>work in progress</i></sub>"
        lang = (r["primaryLanguage"] or {}).get("name", "")
        desc = desc.replace("|", "\\|").replace("\n", " ")
        lines.append(f'| [**{r["name"]}**]({r["url"]}) | {desc} | {lang} | {month(r["pushedAt"])} |')
    return "\n".join(lines)


def pubs_md(pubs: list[dict]) -> str:
    me = CFG["header"]["name"]
    out = []
    for p in pubs:
        authors = ", ".join(f"**{a}**" if a == me else a for a in p["authors"])
        tags = ["`preprint`"] if p["preprint"] else []
        if p["cites"]:
            tags.append(f"`{p['cites']} citation{'s' * (p['cites'] != 1)}`")
        venue = f"*{p['venue']}*, " if p["venue"] else ""
        out.append(f"- **[{p['title']}]({p['url']})**{(" " + " ".join(tags)) if tags else ""}  \n"
                   f"  <sub>{authors} · {venue}{p['year']}</sub>")
    return "\n".join(out)


def replace_block(text: str, name: str, body: str) -> str:
    pat = re.compile(rf"(<!-- AUTO:{name}:START -->).*?(<!-- AUTO:{name}:END -->)", re.S)
    if not pat.search(text):
        sys.exit(f"README is missing the AUTO:{name} markers")
    return pat.sub(lambda m: f"{m.group(1)}\n{body}\n{m.group(2)}", text)


def main() -> None:
    ASSETS.mkdir(exist_ok=True)
    user = graphql(PROFILE_Q, login=USER)["user"]
    repos = user["repositories"]["nodes"]
    own = [r for r in repos if not r["isFork"]]

    ignore = set(CFG["repos"]["ignore_languages"])
    sizes: dict[str, list] = {}
    alias = CFG["repos"].get("language_alias", {})
    for r in own:
        lang = r["primaryLanguage"]
        if not lang:
            continue
        n = alias.get(lang["name"], lang["name"])
        if n in ignore:
            continue
        # Colour from the alias target if some repo has it as its real language.
        color = next((e["node"]["color"] for x in own for e in x["languages"]["edges"]
                      if e["node"]["name"] == n), None) or lang["color"] or "#888"
        sizes.setdefault(n, [color, 0])[1] += 1
    total = sum(s for _, s in sizes.values()) or 1
    top = sorted(sizes.items(), key=lambda kv: -kv[1][1])[:8]
    langs = [(n, col, s / total) for n, (col, s) in top]
    shown = sum(s for *_, s in langs) or 1
    langs = [(n, col, s / shown) for n, col, s in langs]

    pubs, citations = fetch_openalex()
    stats = {
        "Repos": user["repositories"]["totalCount"],
        "Stars": sum(r["stargazerCount"] for r in own),
        "Contribs · 1y": user["contributionsCollection"]["contributionCalendar"]["totalContributions"],
        "Papers": len(pubs),
        "Citations": citations,
    }

    write_themed("header", header_svg)
    write_themed("stats", stats_svg(stats, langs))

    text = README.read_text()
    text = replace_block(text, "FEATURED", featured_md())
    text = replace_block(text, "RECENT", recent_md(repos))
    text = replace_block(text, "PUBLICATIONS", pubs_md(pubs))
    README.write_text(text)
    print(f"ok: {len(repos)} repos, {len(pubs)} papers, {len(langs)} languages")


if __name__ == "__main__":
    main()
