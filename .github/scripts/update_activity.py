#!/usr/bin/env python3
"""Generate Tokyo Night live GitHub stats SVGs and auto-update README OSS tables.

Outputs:
  assets/streak.svg         - current streak, longest streak, total contributions
  assets/contributions.svg  - GitHub-style contribution heatmap
  assets/oss-stats.svg      - live GitHub & upstream OSS metrics + top languages bar
  README.md                 - replaces block between <!-- OSS:START --> and <!-- OSS:END -->

Runs daily via GitHub Actions (`update-activity.yml`) using only Python stdlib
and GITHUB_TOKEN (no external stats services required).
"""

import datetime
import html
import json
import os
import re
import sys
import urllib.request

USER = os.environ.get("GH_USER", "PhaNtoM-GHosT-11101")
TOKEN = os.environ.get("GITHUB_TOKEN", "")
OUT_DIR = os.environ.get("OUT_DIR", "assets")
README_PATH = os.environ.get("README_PATH", "README.md")

# Exclude starter/sandbox/small bulk-refactor repos so upstream engineering stats stay focused.
EXCLUDED_REPOS = {
    "firstcontributions/first-contributions",
    "unnati9319-art/flushit",
    "is-a-dev/register",
    "DivyamTheDev/cybersecurity-vulnerability-scanner",
}

# Tokyo Night palette
BG = "#0D1117"
PANEL = "#111827"
BORDER = "#3b4261"
TEXT = "#a9b1d6"
BRIGHT = "#c0caf5"
DIM = "#565f89"
BLUE = "#7aa2f7"
GREEN = "#9ece6a"
ORANGE = "#ff9e64"
PURPLE = "#bb9af7"
TEAL = "#73daca"
LEVELS = ["#16161e", "#2b3a67", "#3d5392", "#5c77c4", "#7aa2f7"]
FONT = "Verdana, 'Segoe UI', Helvetica, Arial, sans-serif"
MONO = "'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace"

LANG_FALLBACK_COLORS = {
    "Python": "#3572A5",
    "TypeScript": "#3178c6",
    "JavaScript": "#f1e05a",
    "Go": "#00ADD8",
    "C++": "#f34b7d",
    "C": "#555555",
    "HTML": "#e34c26",
    "CSS": "#563d7c",
    "Shell": "#89e051",
    "Rust": "#dea584",
    "QML": "#44a51c",
}

QUERY = """
query($login: String!, $prQuery: String!) {
  user(login: $login) {
    followers { totalCount }
    contributionsCollection {
      totalCommitContributions
      restrictedContributionsCount
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            contributionCount
            date
          }
        }
      }
    }
    repositories(first: 100, ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC) {
      totalCount
      nodes {
        name
        stargazerCount
        forkCount
        languages(first: 8, orderBy: { field: SIZE, direction: DESC }) {
          edges {
            size
            node {
              name
              color
            }
          }
        }
      }
    }
  }
  search(query: $prQuery, type: ISSUE, first: 100) {
    nodes {
      ... on PullRequest {
        number
        title
        url
        state
        reviewDecision
        createdAt
        mergedAt
        updatedAt
        additions
        deletions
        repository {
          nameWithOwner
          stargazerCount
          isPrivate
          primaryLanguage {
            name
          }
        }
      }
    }
  }
}
"""


def graphql(query, variables):
    if not TOKEN:
        raise RuntimeError("GITHUB_TOKEN not set")
    body = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=body,
        headers={
            "Authorization": "Bearer %s" % TOKEN,
            "Content-Type": "application/json",
            "User-Agent": "activity-stats",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.load(resp)
    if "errors" in data:
        raise RuntimeError(data["errors"][0]["message"])
    return data["data"]


def fetch_data():
    pr_query = "is:pr author:%s is:public sort:updated-desc" % USER
    data = graphql(QUERY, {"login": USER, "prQuery": pr_query})
    user = data["user"]
    contrib = user["contributionsCollection"]
    cal = contrib["contributionCalendar"]
    days = {}
    for week in cal["weeks"]:
        for d in week["contributionDays"]:
            days[d["date"]] = d["contributionCount"]

    repos = user["repositories"]["nodes"]
    total_stars = sum(r["stargazerCount"] for r in repos)
    total_repos = user["repositories"]["totalCount"]
    followers = user["followers"]["totalCount"]
    commits_1y = contrib["totalCommitContributions"]

    lang_bytes = {}
    lang_colors = {}
    for repo in repos:
        for edge in repo["languages"]["edges"]:
            name = edge["node"]["name"]
            size = edge["size"]
            lang_bytes[name] = lang_bytes.get(name, 0) + size
            if edge["node"].get("color"):
                lang_colors[name] = edge["node"]["color"]

    raw_prs = [p for p in data["search"]["nodes"] if p and "repository" in p]
    own_prefix = USER.lower() + "/"
    external_prs = []
    for pr in raw_prs:
        r = pr["repository"]
        if r.get("isPrivate"):
            continue
        full = r["nameWithOwner"]
        if full.lower().startswith(own_prefix) or full in EXCLUDED_REPOS:
            continue
        if pr["state"] == "CLOSED":
            continue
        external_prs.append(pr)

    return {
        "total_contributions": cal["totalContributions"],
        "commits_1y": commits_1y,
        "days": days,
        "total_stars": total_stars,
        "total_repos": total_repos,
        "followers": followers,
        "lang_bytes": lang_bytes,
        "lang_colors": lang_colors,
        "external_prs": external_prs,
    }


def compute_streaks(days):
    dates = sorted(days)
    if not dates:
        return 0, 0
    longest = run = 0
    prev = None
    for date in dates:
        d = datetime.date.fromisoformat(date)
        if prev is not None and (d - prev).days != 1:
            run = 0
        prev = d
        if days[date] > 0:
            run += 1
            longest = max(longest, run)
        else:
            run = 0

    active = [datetime.date.fromisoformat(d) for d in dates if days[d] > 0]
    if not active:
        return 0, longest
    today = datetime.datetime.now(datetime.timezone.utc).date()
    if (today - active[-1]).days > 1:
        return 0, longest
    current = 1
    prev = active[-1]
    for d in reversed(active[:-1]):
        if (prev - d).days == 1:
            current += 1
            prev = d
        else:
            break
    return current, longest


def cell_rect(x, y, size, fill, radius=2):
    return (
        '<rect x="%.1f" y="%.1f" width="%d" height="%d" rx="%d" fill="%s"/>'
        % (x, y, size, size, radius, fill)
    )


def heatmap_grid(days):
    dates = sorted(days)
    start = datetime.date.fromisoformat(dates[0])
    end = datetime.date.fromisoformat(dates[-1])
    start -= datetime.timedelta(days=(start.weekday() + 1) % 7)
    cols = []
    num_weeks = (end - start).days // 7 + 1
    for w in range(num_weeks):
        week_start = start + datetime.timedelta(days=w * 7)
        col = []
        for i in range(7):
            d = week_start + datetime.timedelta(days=i)
            col.append((d, days.get(d.isoformat(), 0)))
        cols.append(col)
    return cols


def level(count):
    if count <= 0:
        return 0
    if count == 1:
        return 1
    if count == 2:
        return 2
    if count <= 5:
        return 3
    return 4


def render_heatmap(days):
    size, gap, pad = 11, 3, 14
    cols = heatmap_grid(days)
    grid_w = len(cols) * (size + gap) - gap
    total_w = grid_w + pad * 2
    total_h = 136

    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" font-family="%s">'
        % (total_w, total_h, FONT),
        '<rect x="1" y="1" width="%d" height="%d" rx="8" fill="%s" stroke="%s" stroke-width="1"/>'
        % (total_w - 2, total_h - 2, BG, BORDER),
    ]
    prev_month = None
    for ci, col in enumerate(cols):
        d, _ = col[0]
        if d.month != prev_month:
            x = pad + ci * (size + gap)
            parts.append(
                '<text x="%.1f" y="20" font-size="8.5" fill="%s">%s</text>'
                % (x, DIM, datetime.date(2000, d.month, 1).strftime("%b").upper())
            )
            prev_month = d.month

    y0 = 28
    for ci, col in enumerate(cols):
        for ri, (_, count) in enumerate(col):
            x = pad + ci * (size + gap)
            y = y0 + ri * (size + gap)
            parts.append(cell_rect(x, y, size, LEVELS[level(count)]))

    lx = pad
    ly = y0 + 7 * (size + gap) + 12
    parts.append('<text x="%.1f" y="%.1f" font-size="9" fill="%s">LESS</text>' % (lx, ly, DIM))
    lx += 34
    for lvl in range(5):
        parts.append(cell_rect(lx, ly - 9, size, LEVELS[lvl]))
        lx += size + gap
    parts.append('<text x="%.1f" y="%.1f" font-size="9" fill="%s">MORE</text>' % (lx + 3, ly, DIM))
    parts.append("</svg>")
    return "".join(parts)


def render_streak(current, longest, total, data_start, data_end):
    w, h = 760, 138
    cx = [w / 6, w / 2, 5 * w / 6]
    labels = ["CURRENT STREAK", "LONGEST STREAK", "TOTAL CONTRIBUTIONS"]
    values = ["%d days" % current, "%d days" % longest, "%s" % format(total, ",")]
    colors = [ORANGE, BLUE, GREEN]
    icons = ["\U0001F525", "\u26A1", "\U0001F4C8"]

    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" font-family="%s">'
        % (w, h, FONT),
        '<rect x="1" y="1" width="%d" height="%d" rx="8" fill="%s" stroke="%s" stroke-width="1"/>'
        % (w - 2, h - 2, BG, BORDER),
        '<line x1="%.1f" y1="26" x2="%.1f" y2="%d" stroke="%s" stroke-width="1"/>'
        % (w / 3, w / 3, h - 32, BORDER),
        '<line x1="%.1f" y1="26" x2="%.1f" y2="%d" stroke="%s" stroke-width="1"/>'
        % (2 * w / 3, 2 * w / 3, h - 32, BORDER),
    ]
    for i in range(3):
        parts.append(
            '<text x="%.1f" y="42" text-anchor="middle" font-size="14" fill="%s">%s</text>'
            % (cx[i], DIM, icons[i])
        )
        parts.append(
            '<text x="%.1f" y="61" text-anchor="middle" font-size="10.5" letter-spacing="1.2" fill="%s">%s</text>'
            % (cx[i], DIM, labels[i])
        )
        parts.append(
            '<text x="%.1f" y="94" text-anchor="middle" font-size="27" font-weight="bold" fill="%s">%s</text>'
            % (cx[i], colors[i], values[i])
        )
    parts.append(
        '<text x="%.1f" y="%d" text-anchor="middle" font-size="10" fill="%s">%s \u2013 %s</text>'
        % (w / 2, h - 12, DIM, data_start, data_end)
    )
    parts.append("</svg>")
    return "".join(parts)


def render_oss_stats(stats, updated_label):
    w, h = 760, 238
    merged_prs = [p for p in stats["external_prs"] if p["state"] == "MERGED"]
    open_prs = [p for p in stats["external_prs"] if p["state"] == "OPEN"]
    unique_orgs = len({p["repository"]["nameWithOwner"] for p in stats["external_prs"]})

    metrics = [
        ("UPSTREAM MERGED", str(len(merged_prs)), GREEN, "external PRs"),
        ("ACTIVE / OPEN PRs", str(len(open_prs)), BLUE, "in %d repos" % unique_orgs),
        ("COMMITS (1Y)", format(stats["commits_1y"], ","), PURPLE, "public commits"),
        ("PUBLIC REPOS", str(stats["total_repos"]), TEAL, "%d stars earned" % stats["total_stars"]),
    ]

    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" font-family="%s">'
        % (w, h, FONT),
        '<rect x="1" y="1" width="%d" height="%d" rx="8" fill="%s" stroke="%s" stroke-width="1"/>'
        % (w - 2, h - 2, BG, BORDER),
        '<text x="24" y="30" font-size="11.5" font-weight="bold" letter-spacing="1.2" fill="%s">LIVE GITHUB SNAPSHOT</text>'
        % BLUE,
        '<text x="%d" y="30" text-anchor="end" font-size="10" fill="%s">Updated %s</text>'
        % (w - 24, DIM, html.escape(updated_label)),
    ]

    tile_gap = 12
    tile_w = (w - 48 - tile_gap * 3) / 4
    tile_y, tile_h = 44, 78
    for i, (label, val, color, sub) in enumerate(metrics):
        tx = 24 + i * (tile_w + tile_gap)
        parts.append(
            '<rect x="%.1f" y="%d" width="%.1f" height="%d" rx="6" fill="%s" stroke="%s" stroke-width="1"/>'
            % (tx, tile_y, tile_w, tile_h, PANEL, BORDER)
        )
        parts.append(
            '<text x="%.1f" y="%d" font-size="9.5" letter-spacing="0.8" fill="%s">%s</text>'
            % (tx + 14, tile_y + 22, DIM, html.escape(label))
        )
        parts.append(
            '<text x="%.1f" y="%d" font-size="25" font-weight="bold" fill="%s">%s</text>'
            % (tx + 14, tile_y + 51, color, html.escape(val))
        )
        parts.append(
            '<text x="%.1f" y="%d" font-size="9.5" fill="%s">%s</text>'
            % (tx + 14, tile_y + 68, TEXT, html.escape(sub))
        )

    # Top languages stacked bar
    lang_bytes = stats["lang_bytes"]
    lang_colors = stats["lang_colors"]
    total_bytes = sum(lang_bytes.values()) or 1
    top_langs = sorted(lang_bytes.items(), key=lambda kv: -kv[1])[:6]
    shown_bytes = sum(b for _, b in top_langs) or 1

    bar_x, bar_y, bar_w, bar_h = 24, 152, w - 48, 12
    parts.append(
        '<text x="24" y="143" font-size="10" letter-spacing="1" fill="%s">TOP LANGUAGES (PUBLIC REPOS, BY BYTES)</text>'
        % DIM
    )
    clip_id = "langbar"
    parts.append(
        '<clipPath id="%s"><rect x="%d" y="%d" width="%d" height="%d" rx="6"/></clipPath>'
        % (clip_id, bar_x, bar_y, bar_w, bar_h)
    )
    parts.append('<g clip-path="url(#%s)">' % clip_id)
    cur_x = float(bar_x)
    for name, size in top_langs:
        seg_w = bar_w * (size / shown_bytes)
        color = lang_colors.get(name) or LANG_FALLBACK_COLORS.get(name, BLUE)
        parts.append(
            '<rect x="%.2f" y="%d" width="%.2f" height="%d" fill="%s"/>'
            % (cur_x, bar_y, seg_w + 0.5, bar_h, color)
        )
        cur_x += seg_w
    parts.append("</g>")

    # Legend (2 rows x 3 cols so long names like TypeScript / JavaScript never clip)
    col_w = (w - 48) / 3
    for i, (name, size) in enumerate(top_langs):
        col = i % 3
        row = i // 3
        lx = 24 + col * col_w
        ly = 180 + row * 19
        pct = 100.0 * size / total_bytes
        color = lang_colors.get(name) or LANG_FALLBACK_COLORS.get(name, BLUE)
        parts.append('<circle cx="%.1f" cy="%d" r="4" fill="%s"/>' % (lx + 4, ly - 3, color))
        parts.append(
            '<text x="%.1f" y="%d" font-size="11" fill="%s" font-family="%s">%s <tspan fill="%s">%.1f%%</tspan></text>'
            % (lx + 14, ly, BRIGHT, FONT, html.escape(name), DIM, pct)
        )

    parts.append(
        '<text x="%d" y="%d" text-anchor="middle" font-size="9" fill="%s" font-family="%s">Zero third-party stats APIs \u00b7 generated straight from GitHub GraphQL</text>'
        % (w / 2, h - 10, DIM, MONO)
    )
    parts.append("</svg>")
    return "".join(parts)


def escape_md_cell(s):
    return s.replace("|", "\\|").replace("\r", " ").replace("\n", " ").strip()


def format_stars(n):
    if n >= 1000:
        return "%.1fk★" % (n / 1000.0)
    return "%d★" % n


def pr_sort_key(pr):
    return pr.get("mergedAt") or pr.get("updatedAt") or pr.get("createdAt") or ""


def render_oss_markdown(external_prs, updated_label):
    merged = sorted(
        [p for p in external_prs if p["state"] == "MERGED"],
        key=lambda p: (p["repository"]["stargazerCount"], pr_sort_key(p)),
        reverse=True,
    )
    opened = sorted(
        [p for p in external_prs if p["state"] == "OPEN"],
        key=lambda p: (p["repository"]["stargazerCount"], pr_sort_key(p)),
        reverse=True,
    )

    def fmt_row_merged(pr):
        r = pr["repository"]
        lang = (r.get("primaryLanguage") or {}).get("name") or "—"
        date = (pr.get("mergedAt") or "")[:10]
        diff = "+%d / -%d" % (pr.get("additions", 0), pr.get("deletions", 0))
        return "| **%s** (%s, %s) | [#%d](%s) | %s | `%s` | %s |" % (
            escape_md_cell(r["nameWithOwner"]),
            escape_md_cell(lang),
            format_stars(r["stargazerCount"]),
            pr["number"],
            pr["url"],
            escape_md_cell(pr["title"]),
            diff,
            date,
        )

    def fmt_row_open(pr):
        r = pr["repository"]
        lang = (r.get("primaryLanguage") or {}).get("name") or "—"
        rev = pr.get("reviewDecision") or ""
        status = "Approved" if rev == "APPROVED" else "Open"
        diff = "+%d / -%d" % (pr.get("additions", 0), pr.get("deletions", 0))
        return "| **%s** (%s, %s) | [#%d](%s) | %s | %s | `%s` |" % (
            escape_md_cell(r["nameWithOwner"]),
            escape_md_cell(lang),
            format_stars(r["stargazerCount"]),
            pr["number"],
            pr["url"],
            status,
            escape_md_cell(pr["title"]),
            diff,
        )

    lines = [
        "<!-- OSS:START -->",
        "Auto-synced daily from GitHub GraphQL · **%d merged**, **%d open** across active external repositories *(last updated %s)*."
        % (len(merged), len(opened), updated_label),
        "",
        "### Merged (`%d`)" % len(merged),
        "",
        "| Repository | PR | Change | Diff | Merged |",
        "|:---|:---|:---|:---|:---|",
    ]
    if merged:
        lines.extend(fmt_row_merged(p) for p in merged)
    else:
        lines.append("| — | — | None yet | — | — |")

    lines.extend([
        "",
        "### Active / In Review (`%d`)" % len(opened),
        "",
        "| Repository | PR | Status | Change | Diff |",
        "|:---|:---|:---|:---|:---|",
    ])
    if opened:
        lines.extend(fmt_row_open(p) for p in opened)
    else:
        lines.append("| — | — | None open | — | — |")
    lines.append("<!-- OSS:END -->")
    return "\n".join(lines)


def update_readme(oss_block):
    if not os.path.exists(README_PATH):
        return False
    with open(README_PATH, "r", encoding="utf-8") as f:
        text = f.read()
    pattern = re.compile(r"<!-- OSS:START -->.*?<!-- OSS:END -->", re.DOTALL)
    if not pattern.search(text):
        return False
    updated = pattern.sub(oss_block, text, count=1)
    if updated == text:
        return False
    with open(README_PATH, "w", encoding="utf-8") as f:
        f.write(updated)
    return True


def write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


def main():
    try:
        stats = fetch_data()
    except Exception as e:
        msg = "stats unavailable \u2014 GitHub API error"
        err = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 760 138" font-family="%s">'
            '<rect x="1" y="1" width="758" height="136" rx="8" fill="%s" stroke="%s" stroke-width="1"/>'
            '<text x="380" y="64" text-anchor="middle" font-size="14" fill="%s">%s</text>'
            '<text x="380" y="88" text-anchor="middle" font-size="10" fill="%s">%s</text>'
            "</svg>"
            % (FONT, BG, BORDER, ORANGE, msg, DIM, html.escape(str(e)[:100]))
        )
        write(os.path.join(OUT_DIR, "streak.svg"), err)
        write(os.path.join(OUT_DIR, "contributions.svg"), err)
        write(os.path.join(OUT_DIR, "oss-stats.svg"), err)
        print("error: %s" % e, file=sys.stderr)
        sys.exit(1)

    days = stats["days"]
    current, longest = compute_streaks(days)
    dates = sorted(days)
    start = datetime.date.fromisoformat(dates[0])
    end = datetime.date.fromisoformat(dates[-1])
    fmt = "%b %d, %Y"
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    updated_label = now_utc.strftime("%b %d, %Y %H:%M UTC")

    write(
        os.path.join(OUT_DIR, "streak.svg"),
        render_streak(current, longest, stats["total_contributions"], start.strftime(fmt), end.strftime(fmt)),
    )
    write(
        os.path.join(OUT_DIR, "contributions.svg"),
        render_heatmap(days),
    )
    write(
        os.path.join(OUT_DIR, "oss-stats.svg"),
        render_oss_stats(stats, updated_label),
    )
    oss_md = render_oss_markdown(stats["external_prs"], updated_label)
    changed = update_readme(oss_md)

    merged_n = sum(1 for p in stats["external_prs"] if p["state"] == "MERGED")
    open_n = sum(1 for p in stats["external_prs"] if p["state"] == "OPEN")
    print(
        "ok: streak=%d longest=%d total=%d commits_1y=%d repos=%d stars=%d ext_merged=%d ext_open=%d readme_updated=%s"
        % (
            current,
            longest,
            stats["total_contributions"],
            stats["commits_1y"],
            stats["total_repos"],
            stats["total_stars"],
            merged_n,
            open_n,
            changed,
        )
    )


if __name__ == "__main__":
    main()
