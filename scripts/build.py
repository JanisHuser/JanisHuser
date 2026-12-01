"""Build everything from cv.yaml (+ your public GitHub repos).

Outputs:
  site/cv.json    merged data (also read by cv.typ for the PDF)
  site/index.html website
  site/cv.md      CV as Markdown (also copied to ./cv.md)
  site/llms.txt   index for AI tools (https://llmstxt.org)

Usage:
  pip install pyyaml
  python scripts/build.py
  typst compile --root . cv.typ site/cv.pdf
"""

import hashlib
import html
import json
import os
import pathlib
import re
import shutil
import urllib.request

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
e = html.escape


# ---------------------------------------------------------------- data

def fetch_repos(user):
    url = f"https://api.github.com/users/{user}/repos?per_page=100&type=owner"
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "cv-build"})
    if os.environ.get("GITHUB_TOKEN"):
        req.add_header("Authorization", f"Bearer {os.environ['GITHUB_TOKEN']}")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)
    except Exception as ex:  # offline build still works, just without auto projects
        print(f"warning: could not fetch GitHub repos: {ex}")
        return []


def build_projects(cfg):
    cfg = cfg or {}
    user = cfg.get("github_user")
    repos = {r["name"].lower(): r for r in fetch_repos(user)} if user else {}
    exclude = {x.lower() for x in cfg.get("exclude", [])}

    def from_repo(r, override=None):
        return {
            "name": r["name"],
            "url": r["html_url"],
            "description": (override or r.get("description") or "").strip(),
            "language": r.get("language"),
            "stars": r.get("stargazers_count", 0),
            "updated": (r.get("pushed_at") or "")[:10],
            "topics": r.get("topics", []),
        }

    featured, seen = [], set()
    for f in cfg.get("featured", []):
        r = repos.get(f["repo"].lower())
        if r:
            featured.append(from_repo(r, f.get("description")))
        else:
            featured.append({"name": f["repo"], "url": f"https://github.com/{user}/{f['repo']}",
                             "description": f.get("description", ""), "language": None, "stars": 0,
                             "updated": "", "topics": []})
        seen.add(f["repo"].lower())
    for x in cfg.get("extra", []):
        featured.append({"name": x["name"], "url": x.get("url", ""), "description": x.get("description", ""),
                         "language": x.get("language"), "stars": 0, "updated": "", "topics": []})

    more = [
        from_repo(r) for k, r in repos.items()
        if k not in seen and k not in exclude and not r["fork"] and not r["archived"]
        and (r.get("description") or "showcase" in r.get("topics", []))
    ]
    more.sort(key=lambda p: (p["stars"], p["updated"]), reverse=True)
    return {"featured": featured, "more": more, "github_user": user}


def period(x):
    s, end = str(x.get("start", "") or ""), str(x.get("end", "") or "")
    return f"{s} – {end}" if s else end


def year_key(v):
    m = re.search(r"\d{4}", str(v or ""))
    return int(m.group()) if m else 9999  # unknown/present sorts as newest


def parse_date(v):
    """'05/2025' -> 2025.33, '2025' -> 2025.0, 'Present'/'TODO' -> None."""
    v = str(v or "")
    m = re.fullmatch(r"\s*(\d{1,2})/(\d{4})\s*", v)
    if m:
        return int(m.group(2)) + (int(m.group(1)) - 1) / 12
    m = re.search(r"\d{4}", v)
    return float(m.group()) if m else None


def build_timeline(cv):
    """Career as a git graph: jobs are commits on `main`, education runs on side
    branches that fork off main when it starts and merge back when it ends.
    Rows are newest first, like `git log --graph`."""
    rows = []
    for j in cv.get("experience", []):
        rows.append({"when": period(j), "title": f"{j['role']} at {j['company']}", "kind": "work",
                     "label": j["role"], "sub": j["company"],
                     "start": parse_date(j.get("start")), "end": parse_date(j.get("end"))})
    for ed in cv.get("education", []):
        branch = ed.get("branch") or re.sub(r"[^a-z0-9]+", "-", ed["school"].split(",")[0].lower()).strip("-")
        rows.append({"when": period(ed), "title": f"{ed['degree']}, {ed['school']}", "kind": "education",
                     "label": ed.get("short") or ed["degree"], "sub": ed["school"].split(",")[0].strip(),
                     "start": parse_date(ed.get("start")), "end": parse_date(ed.get("end")), "branch": branch})
        if parse_date(ed.get("end")) is not None:
            # finished: an explicit merge commit back into main at the end date
            rows.append({"when": str(ed.get("end")), "title": f"Completed {ed['degree']}", "kind": "merge",
                         "label": f"Graduated · {ed.get('short') or ed['degree']}",
                         "start": parse_date(ed.get("end")), "end": None, "merges": branch})
    for m in cv.get("milestones") or []:
        rows.append({"when": str(m["year"]), "title": m["text"], "kind": "milestone",
                     "label": m["text"], "sub": "Milestone",
                     "start": parse_date(m["year"]), "end": None})
    # newest first; ongoing jobs (no end date) always on top, so HEAD is the first row
    rows.sort(key=lambda r: (r["kind"] == "work" and r["end"] is None,
                             r["start"] if r["start"] is not None else 9999), reverse=True)
    # the oldest entry is the root commit on main (e.g. the apprenticeship): no branch, no merge
    root = [r for r in rows if r["kind"] != "merge"][-1]
    rows = [r for r in rows if not (r["kind"] == "merge" and r["merges"] == root.get("branch"))]
    n = len(rows)

    # the oldest entry is the root commit on main (e.g. the apprenticeship)
    for i, r in enumerate(rows):
        r["lane"] = 0
        r["hash"] = hashlib.sha1(r["title"].encode()).hexdigest()[:7]
    branches = []  # (lane, merge_row or -1 if still open, node_row)
    used = {}      # lane -> set of rows
    for i, r in enumerate(rows):
        if r["kind"] != "education" or i == n - 1:
            continue
        merge = next((j for j in range(i) if rows[j].get("merges") == r["branch"]), -1)
        span = set(range(max(merge, 0), i + 1))
        lane = 1
        while used.get(lane, set()) & span:
            lane += 1
        used.setdefault(lane, set()).update(span)
        r["lane"] = lane
        if merge != -1:
            rows[merge]["merge_lane"] = lane
        branches.append((lane, merge, i))
    lanes = 1 + max([b[0] for b in branches], default=0)

    for i, r in enumerate(rows):
        # each branch lane in this row: "node" (+ fork curve down to main), "merge" (curve up into
        # main's node) or "pass" (straight line through)
        branch_segs = []
        for lane, merge, node in branches:
            if i == node:
                branch_segs.append([lane, "node"])
            elif i == merge:
                branch_segs.append([lane, "merge"])
            elif merge < i < node:
                branch_segs.append([lane, "pass"])
        r["graph"] = {"lanes": lanes, "first": i == 0, "last": i == n - 1, "branches": branch_segs}
        r["head"] = False
    # HEAD marks the current job (no end date), or the newest entry if there is none
    current = [r for r in rows if r["kind"] == "work" and r["end"] is None]
    (current or rows)[0]["head"] = True
    return rows


# ---------------------------------------------------------------- renderers

def contact_links(c):
    c = c or {}
    out = []
    if "email" in c:
        out.append(("Email", f"mailto:{c['email']}", c["email"]))
    if "github" in c:
        out.append(("GitHub", f"https://github.com/{c['github']}", f"github.com/{c['github']}"))
    if "linkedin" in c:
        out.append(("LinkedIn", f"https://linkedin.com/in/{c['linkedin']}", f"linkedin.com/in/{c['linkedin']}"))
    if "website" in c:
        out.append(("Website", c["website"], c["website"]))
    return out


def proj_line(p):
    meta = ", ".join(x for x in [p.get("language"), f"★{p['stars']}" if p.get("stars") else None] if x)
    return f"[{p['name']}]({p['url']})" + (f" — {p['description']}" if p["description"] else "") + (f" ({meta})" if meta else "")


def to_markdown(cv):
    out = [f"# {cv['name']}", "", f"**{cv['title']}** · {cv['location']}", ""]
    out += [f"- {l}: [{t}]({u})" for l, u, t in contact_links(cv.get("contact"))]
    out += ["", "## Professional Summary", "", cv["summary"].strip(), "", "## Work Experience", ""]
    for j in cv.get("experience", []):
        out += [f"### {j['role']} — {j['company']}",
                f"*{period(j)}*" + (f" · {j['location']}" if j.get("location") else ""), ""]
        out += [f"- {h}" for h in j.get("highlights", [])] + [""]
    out += ["## Education", ""]
    out += [f"- **{x['degree']}**, {x['school']} ({period(x)})" for x in cv.get("education", [])]
    pr = cv["projects"]
    if pr["featured"] or pr["more"]:
        out += ["", "## Projects", ""]
        out += [f"- **{proj_line(p)}**" for p in pr["featured"]]
        out += [f"- {proj_line(p)}" for p in pr["more"]]
    if cv["timeline"]:
        out += ["", "## Journey", ""]
        out += [f"- {t['when']}: {t['title']}" for t in cv["timeline"]]
    out += ["", "## Skills", ""]
    out += [f"- **{s['category']}:** {', '.join(s['items'])}" for s in cv.get("skills", [])]
    if cv.get("languages"):
        out += ["", "## Languages", ""] + [f"- {l['name']} ({l['level']})" for l in cv["languages"]]
    if cv.get("interests"):
        out += ["", "## Interests", ""] + [f"- {i}" for i in cv["interests"]]
    return "\n".join(out) + "\n"


def to_llms_txt(cv):
    lines = [f"# {cv['name']}", "", f"> {cv['title']} based in {cv['location']}. {cv['summary'].strip()}", "",
             "## CV", "",
             "- [CV (Markdown)](cv.md): full CV incl. projects and timeline, best for parsing",
             "- [CV (JSON)](cv.json): structured data",
             "- [CV (PDF)](cv.pdf): printable version"]
    if cv["projects"]["featured"]:
        lines += ["", "## Featured projects", ""]
        lines += [f"- [{p['name']}]({p['url']}): {p['description']}" for p in cv["projects"]["featured"]]
    return "\n".join(lines) + "\n"


def json_ld(cv):
    c = cv.get("contact") or {}
    data = {
        "@context": "https://schema.org", "@type": "Person",
        "name": cv["name"], "jobTitle": cv["title"], "description": cv["summary"].strip(),
        "address": {"@type": "PostalAddress", "addressCountry": cv["location"]},
        "sameAs": [u for l, u, _ in contact_links(c) if l in ("GitHub", "LinkedIn")],
        "alumniOf": [{"@type": "CollegeOrUniversity", "name": x["school"]} for x in cv.get("education", [])],
        "worksFor": [{"@type": "Organization", "name": j["company"]} for j in cv.get("experience", [])
                     if str(j.get("end", "")).lower() == "present"],
        "knowsAbout": [i for s in cv.get("skills", []) for i in s["items"]],
    }
    if "email" in c:
        data["email"] = c["email"]
    return json.dumps(data, ensure_ascii=False).replace("</", "<\\/")


def proj_card(p, featured=False):
    meta = "".join(f"<span>{e(x)}</span>" for x in [p.get("language"), f"★ {p['stars']}" if p.get("stars") else None] if x)
    tag = '<span class=tag>Featured</span> ' if featured else ""
    return (f'<a class="card{" featured" if featured else ""}" href="{e(p["url"])}">'
            f'<h3>{e(p["name"])}</h3><p>{e(p["description"])}</p><div class=meta>{tag}{meta}</div></a>')


LANE_X0, LANE_DX, NODE_Y, R = 8, 30, 12, 10  # R = corner radius of branch connectors


def git_row(t):
    """One `git log --graph` row: graph column (lines, connectors, commit dot) + label."""
    g = t["graph"]
    lane_x = lambda k: LANE_X0 + k * LANE_DX
    w = lane_x(g["lanes"] - 1) + LANE_X0
    x0, y = lane_x(0), NODE_Y
    parts = []  # vertical lines as absolutely positioned divs (they stretch with the row height)
    def line(k, top, bottom=None, height=None):
        style = f"left:{lane_x(k) - 1}px;top:{top}px;" + (f"height:{height}px" if height is not None else f"bottom:{bottom}px")
        parts.append(f'<i class="ln l{k}" style="{style}"></i>')
    svg = []
    if not g["first"]:
        line(0, 0, height=y)
    if not g["last"]:
        line(0, y, bottom=0)
    for k, kind in g["branches"]:
        x = lane_x(k)
        if kind == "pass":
            line(k, 0, bottom=0)
        elif kind == "node":   # branch starts: down from its first commit, round corners, into main
            line(k, 0, height=y)
            svg.append(f'<path class=l{k} d="M{x} {y} V{y + 6} Q{x} {y + 6 + R} {x - R} {y + 6 + R} '
                       f'H{x0 + R} Q{x0} {y + 6 + R} {x0} {y + 6 + 2 * R}"/>')
        elif kind == "merge":  # branch ends: up from below, round corner, into main's merge commit
            line(k, y + R, bottom=0)
            svg.append(f'<path class=l{k} d="M{x} {y + R} Q{x} {y} {x - R} {y} H{x0}"/>')
    lx = lane_x(t["lane"])
    svg.append(f'<circle class="dot l{t["lane"]}" cx="{lx}" cy="{y}" r="{4.5 if t["kind"] == "merge" else 6}"/>')

    refs = ""
    if t["head"]:
        refs += '<span class="ref head">HEAD</span>'
    if t.get("branch") and t["lane"] != 0:
        refs += f'<span class="ref l{t["lane"]}">{e(t["branch"])}</span>'
    if t["kind"] == "merge":
        msg = f'<span class=label>{e(t["label"])}</span><span class=when> · {e(t["when"])}</span>'
    else:
        msg = (f'<div class=label>{e(t["label"])}{refs}</div>'
               f'<div class=sub>{e(t["sub"])} · {e(t["when"])}</div>')
    return (f'<li class="gitrow {t["kind"]}"><div class=graph style="width:{w}px">{"".join(parts)}'
            f'<svg width="{w}" height="{y + 6 + 2 * R}" aria-hidden="true">{"".join(svg)}</svg></div>'
            f'<div class=msg>{msg}</div></li>')


def to_html(cv):
    c = cv.get("contact") or {}
    pr = cv["projects"]
    gh = pr.get("github_user")
    first = cv["name"].split()[0]

    buttons = ['<a class="btn primary" href="cv.pdf">Download CV (PDF)</a>']
    for label, url, _ in contact_links(c):
        buttons.append(f'<a class=btn href="{e(url)}">{e(label)}</a>')

    jobs = "".join(
        f'<div class=job><div class=when>{e(period(j))}</div><div>'
        f'<h3>{e(j["role"])}</h3><div class=org>{e(j["company"])}'
        f'{" · " + e(j["location"]) if j.get("location") else ""}</div>'
        f'<ul>{"".join(f"<li>{e(h)}</li>" for h in j.get("highlights", []))}</ul></div></div>'
        for j in cv.get("experience", []))
    featured = "".join(proj_card(p, True) for p in pr["featured"])
    more = "".join(proj_card(p) for p in pr["more"])
    timeline = "".join(git_row(t) for t in cv["timeline"])
    skills = "".join(
        f'<div><h3>{e(s["category"])}</h3><div class=chips>{"".join(f"<span class=chip>{e(i)}</span>" for i in s["items"])}</div></div>'
        for s in cv.get("skills", []))
    langs = "".join(f'<span class=chip>{e(l["name"])} · {e(l["level"])}</span>' for l in cv.get("languages", []))
    interests = "".join(f"<span class=chip>{e(i)}</span>" for i in cv.get("interests", []))

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(cv['name'])} – {e(cv['title'])}</title>
<meta name="description" content="{e(cv['summary'].strip())}">
<meta property="og:title" content="{e(cv['name'])} – {e(cv['title'])}">
<meta property="og:description" content="{e(cv['summary'].strip())}">
<link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><rect width='100' height='100' rx='22' fill='%231f5fa8'/><text x='50' y='68' font-size='52' text-anchor='middle' fill='white' font-family='sans-serif' font-weight='700'>{e(''.join(w[0] for w in cv['name'].split()[:2]))}</text></svg>">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700&display=swap" rel="stylesheet">
<link rel="stylesheet" href="style.css?v={hashlib.sha1((ROOT / 'web' / 'style.css').read_bytes()).hexdigest()[:8]}">
<link rel="alternate" type="text/markdown" href="cv.md" title="CV (Markdown)">
<link rel="alternate" type="application/json" href="cv.json" title="CV (JSON)">
<script type="application/ld+json">{json_ld(cv)}</script>
</head>
<body>
<header class="hero"><div class=wrap>
  <p class=eyebrow>{e(cv['title'])}</p>
  <h1>Hi, I'm {e(first)}.</h1>
  <p class=lead>{e(cv['summary'].strip())}</p>
  <div class=actions>{''.join(buttons)}</div>
</div></header>

<main>
<section id=journey><div class=wrap>
  <h2>Journey</h2>
  <ul class=gitlog>{timeline}</ul>
</div></section>

<section id=experience><div class=wrap>
  <h2>Experience</h2>{jobs}
</div></section>

<section id=projects><div class=wrap>
  <h2>Projects</h2>
  <div class=grid>{featured}</div>
  {f'<details><summary>More projects ({len(pr["more"])})</summary><div class=grid>{more}</div></details>' if more else ''}
  {f'<p><a href="https://github.com/{e(gh)}?tab=repositories">All repositories on GitHub →</a></p>' if gh else ''}
</div></section>

<section id=skills><div class=wrap>
  <h2>Skills</h2>
  <div class=skills>{skills}</div>
</div></section>

<section><div class="wrap two">
  {f'<div><h2>Languages</h2><div class=chips>{langs}</div></div>' if langs else ''}
  {f'<div><h2>Interests</h2><div class=chips>{interests}</div></div>' if interests else ''}
</div></section>
</main>

<footer><div class=wrap>
  <span>© {e(cv['name'])}</span>
  <span><a href="cv.pdf">PDF</a> · <a href="cv.md">Markdown</a> · <a href="cv.json">JSON</a> · <a href="llms.txt">llms.txt</a></span>
</div></footer>
</body>
</html>
"""


def main():
    cv = yaml.safe_load((ROOT / "cv.yaml").read_text(encoding="utf-8"))
    cv["projects"] = build_projects(cv.get("projects"))
    cv["timeline"] = build_timeline(cv)
    cv.pop("milestones", None)
    SITE.mkdir(exist_ok=True)
    md = to_markdown(cv)
    (SITE / "cv.json").write_text(json.dumps(cv, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    (SITE / "cv.md").write_text(md, encoding="utf-8")
    (ROOT / "cv.md").write_text(md, encoding="utf-8")
    (SITE / "llms.txt").write_text(to_llms_txt(cv), encoding="utf-8")
    (SITE / "index.html").write_text(to_html(cv), encoding="utf-8")
    shutil.copy(ROOT / "web" / "style.css", SITE / "style.css")
    print(f"Built site/ ({len(cv['projects']['featured'])} featured + {len(cv['projects']['more'])} more projects)")


if __name__ == "__main__":
    main()
