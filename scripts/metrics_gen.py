#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
为 GitHub 个人主页生成 lowlighter/metrics 风格的数据面板 SVG（浅色 + 深色两套）。

设计约束（为什么不用官方 metrics）：
- 官方 lowlighter/metrics 需要个人访问令牌（PAT）才能读取账号级数据；
- 本脚本只使用公开接口（GitHub REST/Search + 公开的贡献日历接口），
  在 GitHub Actions 里用内置 GITHUB_TOKEN 即可运行，不需要任何个人令牌/密钥。

输出：github-metrics.svg 与 github-metrics-dark.svg
（由工作流推送到 ci-generated-metrics 分支；README 用 <picture> 按系统主题自动切换）。
"""
import base64
import json
import math
import os
import sys
import urllib.request
import urllib.error
from datetime import date, datetime, timedelta, timezone

USERNAME = os.environ.get("METRICS_USERNAME", "Valiumlove")
OUT = os.environ.get("METRICS_OUT", "github-metrics.svg")
TOKEN = os.environ.get("GITHUB_TOKEN", "")

API = "https://api.github.com"
UA = {"User-Agent": "profile-metrics-gen", "Accept": "application/vnd.github+json"}
if TOKEN:
    UA["Authorization"] = f"Bearer {TOKEN}"


def fetch_json(url, headers=None, timeout=30):
    req = urllib.request.Request(url, headers=headers or UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"null"), dict(r.headers)


def fetch_bytes(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "profile-metrics-gen"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(), r.headers.get_content_type()


def last_page_total(headers, items):
    """从 Link 头解析总条数（per_page=1 时 last 页码即总数）。"""
    link = headers.get("Link", "") or headers.get("link", "")
    if 'rel="last"' in link:
        for part in link.split(","):
            if 'rel="last"' in part:
                seg = part.split("page=")[-1]
                return int(seg.split(">")[0].split("&")[0])
    return len(items) if isinstance(items, list) else 0


def try_total(url):
    try:
        data, headers = fetch_json(url)
        return last_page_total(headers, data)
    except Exception:
        return None


def search_total(query):
    try:
        data, _ = fetch_json(f"{API}/search/{query}")
        return data.get("total_count")
    except Exception:
        return None


# ---------------------------------------------------------------- 数据采集
def collect():
    d = {}
    user, _ = fetch_json(f"{API}/users/{USERNAME}")
    d["name"] = user.get("name") or user["login"]
    d["login"] = user["login"]
    d["followers"] = user.get("followers", 0)
    d["following"] = user.get("following", 0)
    created = datetime.strptime(user["created_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    years = (datetime.now(timezone.utc) - created).days // 365
    d["joined_years"] = max(years, 0)
    d["avatar_url"] = user["avatar_url"]

    orgs, _ = fetch_json(f"{API}/users/{USERNAME}/orgs")
    d["orgs"] = len(orgs or [])

    d["starred"] = try_total(f"{API}/users/{USERNAME}/starred?per_page=1")
    d["watching"] = try_total(f"{API}/users/{USERNAME}/subscriptions?per_page=1")

    repos, _ = fetch_json(f"{API}/users/{USERNAME}/repos?per_page=100&type=owner")
    repos = repos or []
    d["repo_count"] = len(repos)
    d["stars_sum"] = sum(r.get("stargazers_count", 0) for r in repos)
    d["forks_sum"] = sum(r.get("forks_count", 0) for r in repos)
    d["size_kb"] = sum(r.get("size", 0) for r in repos)

    # 每个仓库的订阅者（watchers）、发行版数量、语言构成
    watchers = 0
    releases = 0
    lang_bytes = {}
    for r in repos:
        full = r["full_name"]
        try:
            one, _ = fetch_json(f"{API}/repos/{full}")
            watchers += one.get("subscribers_count", 0)
        except Exception:
            pass
        rel_total = try_total(f"{API}/repos/{full}/releases?per_page=1")
        if rel_total:
            releases += rel_total
        try:
            langs, _ = fetch_json(f"{API}/repos/{full}/languages")
            for k, v in (langs or {}).items():
                lang_bytes[k] = lang_bytes.get(k, 0) + v
        except Exception:
            pass
    d["watchers_sum"] = watchers
    d["releases"] = releases
    total_lang = sum(lang_bytes.values()) or 1
    d["languages"] = sorted(
        ({"name": k, "pct": v / total_lang * 100} for k, v in lang_bytes.items()),
        key=lambda x: -x["pct"],
    )
    d["lang_count"] = len(lang_bytes)

    # 活动数据（搜索接口，公开数据）
    d["commits"] = search_total(f"commits?q=author:{USERNAME}&per_page=1")
    d["prs_opened"] = search_total(f"issues?q=author:{USERNAME}+type:pr&per_page=1")
    d["prs_reviewed"] = search_total(f"issues?q=reviewed-by:{USERNAME}+type:pr&per_page=1")
    d["issues_opened"] = search_total(f"issues?q=author:{USERNAME}+type:issue&per_page=1")
    d["issues_commented"] = search_total(f"issues?q=commenter:{USERNAME}+type:issue&per_page=1")

    # 参与过的仓库数：提交搜索里出现过的不同仓库（取样前 300 条提交）
    contrib_repos = {r["full_name"] for r in repos}
    try:
        for page in (1, 2, 3):
            data, _ = fetch_json(f"{API}/search/commits?q=author:{USERNAME}&per_page=100&page={page}")
            items = data.get("items", [])
            for it in items:
                contrib_repos.add(it["repository"]["full_name"])
            if len(items) < 100:
                break
    except Exception:
        pass
    d["contributed_to"] = len(contrib_repos)

    # 贡献日历（公开接口）：最近一年逐日计数
    cal, _ = fetch_json(f"https://github-contributions-api.jogruber.de/v4/{USERNAME}?y=last")
    days = [(datetime.strptime(c["date"], "%Y-%m-%d").date(), int(c["count"]), int(c.get("level", 0)))
            for c in cal.get("contributions", [])]
    days.sort(key=lambda x: x[0])
    d["days"] = days
    d["total_contrib"] = sum(c for _, c, _ in days)

    # 连续打卡统计
    best = cur = 0
    for _, c, _ in days:
        cur = cur + 1 if c > 0 else 0
        best = max(best, cur)
    cur = 0
    for _, c, _ in reversed(days):
        if c > 0:
            cur += 1
        elif cur == 0 and _ == days[-1][0]:
            continue  # 今天还没提交不中断当前连续
        else:
            break
    d["streak_best"] = best
    d["streak_cur"] = cur
    d["day_max"] = max((c for _, c, _ in days), default=0)
    d["day_avg"] = (d["total_contrib"] / len(days)) if days else 0

    # 头像转 base64 内嵌（SVG 作为图片加载时不能引用外部资源）
    try:
        raw, ctype = fetch_bytes(d["avatar_url"] + "&size=128")
        d["avatar_uri"] = f"data:{ctype};base64," + base64.b64encode(raw).decode()
    except Exception:
        d["avatar_uri"] = ""
    return d


# ---------------------------------------------------------------- SVG 绘制
THEMES = {
    "light": {
        "bg": "#ffffff", "border": "#d1d9e0", "blue": "#0969da",
        "dark": "#1f2328", "gray": "#59636e",
        "greens": ["#ebedf0", "#9be9a8", "#40c463", "#30a14e", "#216e39"],
    },
    "dark": {  # GitHub 深色配色
        "bg": "#0d1117", "border": "#30363d", "blue": "#4493f8",
        "dark": "#e6edf3", "gray": "#9198a1",
        "greens": ["#161b22", "#0e4429", "#006d32", "#26a641", "#39d353"],
    },
}
C = THEMES["light"]
LANG_COLORS = {
    "JavaScript": "#f1e05a", "TypeScript": "#3178c6", "HTML": "#e34c26",
    "CSS": "#663399", "Python": "#3572A5", "Shell": "#89e051", "Vue": "#41b883",
    "Java": "#b07219", "Go": "#00ADD8", "Rust": "#dea584", "C": "#555555",
    "C++": "#f34b7d", "Swift": "#F05138", "Ruby": "#701516", "PHP": "#4F5D95",
    "Dockerfile": "#384d54", "Markdown": "#083fa1", "JSON": "#292929",
}
FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif"


def esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def icon(kind, x, y, color=None):
    """16x16 描边小图标（简化线条版）。"""
    if color is None:
        color = C["gray"]
    p = {
        "clock": '<circle cx="8" cy="8" r="6.2"/><path d="M8 5v3.2l2.2 1.6"/>',
        "people": '<circle cx="5.8" cy="5.6" r="2.4"/><path d="M1.6 13.6c.6-2.3 2.2-3.4 4.2-3.4s3.6 1.1 4.2 3.4"/><circle cx="11.4" cy="6.2" r="1.9"/><path d="M11 10.3c1.9.1 3 1.2 3.5 3.3"/>',
        "share": '<path d="M6.5 3.5H3.8v8.7h8.7V9.5M9 3.3h3.7V7M12.4 3.6L7 9"/>',
        "commit": '<circle cx="8" cy="8" r="2.4"/><path d="M1.5 8h4M10.5 8h4"/>',
        "pr": '<circle cx="4.5" cy="4" r="1.9"/><circle cx="4.5" cy="12" r="1.9"/><circle cx="11.5" cy="12" r="1.9"/><path d="M4.5 5.9v4.2M11.5 10.1V7.5c0-1.9-1.2-2.4-3-2.6"/>',
        "issue": '<circle cx="8" cy="8" r="6.2"/><circle cx="8" cy="8" r="0.6" fill="currentColor"/>',
        "comment": '<path d="M2.5 3.2h11v7.6H9l-3.4 2.9v-2.9H2.5z"/>',
        "org": '<path d="M3 14.5V4.8L8 2.5l5 2.3v9.7M1.8 14.5h12.4M6 6h1.4M8.8 6H10.2M6 9h1.4M8.8 9h1.4M6 12h1.4M8.8 12h1.4"/>',
        "heart": '<path d="M8 13.6S2.4 10 2.4 6.6C2.4 4.5 4 3 5.9 3c.9 0 1.7.4 2.1 1.1C8.4 3.4 9.2 3 10.1 3c1.9 0 3.5 1.5 3.5 3.6 0 3.4-5.6 7-5.6 7z"/>',
        "star": '<path d="M8 2l1.9 4 4.4.5-3.3 3 .9 4.3L8 11.7l-3.9 2.1.9-4.3-3.3-3L6.1 6z"/>',
        "eye": '<path d="M1.8 8s2.2-3.9 6.2-3.9S14.2 8 14.2 8 12 11.9 8 11.9 1.8 8 1.8 8z"/><circle cx="8" cy="8" r="1.9"/>',
        "repo": '<path d="M3.5 2.5h9v11h-9zM3.5 2.5v11M6 5.2h4.5M6 8h4.5"/>',
        "tag": '<path d="M2.5 2.5H7L13.5 9 9 13.5 2.5 7z"/><circle cx="5.6" cy="5.6" r="1.1"/>',
        "box": '<path d="M8 2.2l5.2 2.8v6L8 13.8 2.8 11V5zM2.8 5L8 7.8 13.2 5M8 7.8v6"/>',
        "db": '<ellipse cx="8" cy="4" rx="5.4" ry="2"/><path d="M2.6 4v8c0 1.1 2.4 2 5.4 2s5.4-.9 5.4-2V4M2.6 8c0 1.1 2.4 2 5.4 2s5.4-.9 5.4-2"/>',
        "fork": '<circle cx="4.5" cy="3.8" r="1.8"/><circle cx="11.5" cy="3.8" r="1.8"/><circle cx="8" cy="12.4" r="1.8"/><path d="M4.5 5.6v1.2c0 1.8 1.6 2.2 3.5 2.2s3.5-.4 3.5-2.2V5.6M8 9v1.6"/>',
        "code": '<path d="M5.6 4.2L2.2 8l3.4 3.8M10.4 4.2L13.8 8l-3.4 3.8"/>',
        "cal": '<path d="M2.8 4.2h10.4V14H2.8zM2.8 7h10.4M5.4 2.4v3M10.6 2.4v3"/>',
        "flame": '<path d="M8 1.8s.4 2.9-1.3 4.9C5.4 8.2 4.6 9.3 4.6 10.8a3.4 3.4 0 0 0 6.8 0c0-1-.5-1.9-1-2.7-.3.5-.7.9-1.2 1.1.3-1.9-.2-4.9-1.2-7.4z"/>',
        "grid": '<path d="M3 3h4v4H3zM9 3h4v4H9zM3 9h4v4H3zM9 9h4v4H9z"/>',
        "chart": '<path d="M2.5 13.5h11M4 11l2.6-3.4 2.4 1.8L12.4 5"/>',
    }.get(kind, "")
    return (f'<g transform="translate({x},{y})" fill="none" stroke="{color}" '
            f'stroke-width="1.25" stroke-linecap="round" stroke-linejoin="round" color="{color}">{p}</g>')


def text(x, y, s, size=13.5, fill=None, weight="normal", anchor="start", spacing=None):
    if fill is None:
        fill = C["dark"]
    sp = f' letter-spacing="{spacing}"' if spacing else ""
    return (f'<text x="{x}" y="{y}" font-family="{FONT}" font-size="{size}" '
            f'fill="{fill}" font-weight="{weight}" text-anchor="{anchor}"{sp}>{esc(s)}</text>')


def stat_row(x, y, ic, label):
    return icon(ic, x, y - 12) + text(x + 24, y, label, 13.5, C["dark"])


def section_title(x, y, ic, title):
    return icon(ic, x, y - 13, C["blue"]) + text(x + 24, y, title, 15.5, C["blue"], "600")


def shade(hex_color, f):
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    r, g, b = (max(0, min(255, int(v * f))) for v in (r, g, b))
    return f"#{r:02x}{g:02x}{b:02x}"


def render(d, theme="light"):
    global C
    C = THEMES[theme]
    GREENS = C["greens"]
    W = 880
    PAD = 30
    RX = 452  # 右列 x
    out = []
    out.append(f'<rect x="0.5" y="0.5" width="{W - 1}" height="__H__" rx="10" fill="{C["bg"]}" stroke="{C["border"]}"/>')

    # ---------- 头部 ----------
    y = 26
    if d["avatar_uri"]:
        out.append(f'<defs><clipPath id="av"><rect x="{PAD}" y="{y}" width="62" height="62" rx="31"/></clipPath></defs>')
        out.append(f'<image href="{d["avatar_uri"]}" x="{PAD}" y="{y}" width="62" height="62" clip-path="url(#av)"/>')
    out.append(text(PAD + 80, y + 24, d["name"], 21, C["blue"], "700"))
    out.append(icon("clock", PAD + 80, y + 34))
    out.append(text(PAD + 104, y + 47, f"Joined GitHub {d['joined_years']} years ago", 13, C["gray"]))
    out.append(icon("people", PAD + 80, y + 56))
    out.append(text(PAD + 104, y + 69, f"Followed by {d['followers']} users", 13, C["gray"]))

    # 头部右上：最近 15 周迷你贡献格
    days = d["days"]
    if days:
        last_day = days[-1][0]
        start = last_day - timedelta(days=15 * 7 - 1)
        grid = {dt: lv for dt, _, lv in days}
        sx = W - PAD - 15 * 11 + 3
        for w in range(15):
            for wd in range(7):
                dt = start + timedelta(days=w * 7 + wd)
                if dt > last_day:
                    continue
                lv = grid.get(dt, 0)
                out.append(f'<rect x="{sx + w * 11}" y="{y + wd * 11}" width="8.6" height="8.6" rx="1.6" fill="{GREENS[lv]}"/>')
        out.append(icon("share", W - PAD - 219, y + 84))
        out.append(text(W - PAD, y + 97, f"Contributed to {d['contributed_to']} repositories", 13, C["gray"], anchor="end"))

    y += 118
    out.append(f'<line x1="{PAD}" y1="{y}" x2="{W - PAD}" y2="{y}" stroke="{C["border"]}"/>')
    y += 34

    # ---------- 活动 / 社区 ----------
    top = y
    out.append(section_title(PAD, y, "chart", "Activity"))
    rows_l = [
        ("commit", f"{d['commits']} Commits" if d["commits"] is not None else None),
        ("pr", f"{d['prs_reviewed']} Pull requests reviewed" if d["prs_reviewed"] is not None else None),
        ("pr", f"{d['prs_opened']} Pull requests opened" if d["prs_opened"] is not None else None),
        ("issue", f"{d['issues_opened']} Issues opened" if d["issues_opened"] is not None else None),
        ("comment", f"{d['issues_commented']} Issue comments" if d["issues_commented"] is not None else None),
    ]
    yy = y + 28
    for ic, label in rows_l:
        if label:
            out.append(stat_row(PAD, yy, ic, label))
            yy += 25

    out.append(section_title(RX, top, "people", "Community stats"))
    rows_r = [
        ("org", f"Member of {d['orgs']} organizations"),
        ("people", f"Following {d['following']} users"),
        ("star", f"Starred {d['starred']} repositories" if d["starred"] is not None else None),
        ("eye", f"Watching {d['watching']} repositories" if d["watching"] is not None else None),
    ]
    yy = top + 28
    for ic, label in rows_r:
        if label:
            out.append(stat_row(RX, yy, ic, label))
            yy += 25

    y = top + 28 + 5 * 25 + 14

    # ---------- 仓库 ----------
    out.append(section_title(PAD, y, "repo", f"{d['repo_count']} Repositories"))
    size = d["size_kb"]
    size_s = f"{size / 1024 / 1024:.2f} GB used" if size >= 1024 * 100 else f"{size / 1024:.0f} MB used"
    rows_l2 = [("tag", f"{d['releases']} Releases"), ("box", "0 Packages"), ("db", size_s)]
    yy = y + 28
    for ic, label in rows_l2:
        out.append(stat_row(PAD, yy, ic, label))
        yy += 25

    rows_r2 = [
        ("heart", "0 Sponsors"),
        ("star", f"{d['stars_sum']} Stargazers"),
        ("fork", f"{d['forks_sum']} Forkers"),
        ("eye", f"{d['watchers_sum']} Watchers"),
    ]
    yy = y + 28
    for ic, label in rows_r2:
        out.append(stat_row(RX, yy, ic, label))
        yy += 25

    y += 28 + 4 * 25 + 16

    # ---------- 语言 ----------
    if d["languages"]:
        out.append(section_title(PAD, y, "code", f"{d['lang_count']} Languages"))
        out.append(text(W / 2, y + 22, "Most used languages", 13, C["blue"], anchor="middle"))
        bx, bw, by = PAD, W - 2 * PAD, y + 34
        x = bx
        top_langs = d["languages"][:8]
        for i, lg in enumerate(top_langs):
            wseg = bw * lg["pct"] / 100
            col = LANG_COLORS.get(lg["name"], "#8b949e")
            r = ' rx="4"' if i in (0, len(top_langs) - 1) else ""
            out.append(f'<rect x="{x:.1f}" y="{by}" width="{max(wseg - 1.5, 1):.1f}" height="9" fill="{col}"{r}/>')
            x += wseg
        ly = by + 32
        col_w = bw / 4
        for i, lg in enumerate(top_langs):
            cx = bx + (i % 4) * col_w
            cy = ly + (i // 4) * 22
            col = LANG_COLORS.get(lg["name"], "#8b949e")
            out.append(f'<circle cx="{cx + 5}" cy="{cy - 4}" r="4.6" fill="{col}"/>')
            out.append(text(cx + 16, cy, lg["name"], 12.5, C["gray"]))
        y = ly + ((len(top_langs) + 3) // 4) * 22 + 12

    # ---------- 贡献日历（等距 3D） ----------
    out.append(section_title(PAD, y, "cal", "Contributions calendar"))
    chart_y = y + 26
    if days:
        # 按周组织（周日为一周开始）
        first = days[0][0]
        start = first - timedelta(days=(first.weekday() + 1) % 7)
        cells = {}
        for dt, c, lv in days:
            delta = (dt - start).days
            cells[(delta // 7, delta % 7)] = (c, lv)
        max_count = max(1, d["day_max"])
        dx, dy = 9.3, 4.65
        ox, oy = PAD + 52, chart_y + 30
        keys = sorted(cells.keys(), key=lambda k: k[0] + k[1])
        for (w, wd) in keys:
            c, lv = cells[(w, wd)]
            cx = ox + (w - wd) * dx
            base = oy + (w + wd) * dy
            col = GREENS[lv]
            if c == 0:
                out.append(f'<path d="M{cx},{base - dy} l{dx},{dy} l{-dx},{dy} l{-dx},{-dy} z" fill="{col}"/>')
                continue
            h = 3 + math.sqrt(c / max_count) * 21
            top_c, left_c, right_c = col, shade(col, 0.78), shade(col, 0.6)
            # 左面、右面、顶面
            out.append(f'<path d="M{cx - dx},{base - h} l{dx},{dy} v{h} l{-dx},{-dy} z" fill="{left_c}"/>')
            out.append(f'<path d="M{cx + dx},{base - h} l{-dx},{dy} v{h} l{dx},{-dy} z" fill="{right_c}"/>')
            out.append(f'<path d="M{cx},{base - h - dy} l{dx},{dy} l{-dx},{dy} l{-dx},{-dy} z" fill="{top_c}"/>')
        chart_bottom = oy + (52 + 6) * dy + 14

        # 右侧统计
        sx = W - PAD - 238
        sy = chart_y + 8
        out.append(icon("grid", sx, sy - 12, C["blue"]))
        out.append(text(sx + 24, sy, "Commits streaks", 14.5, C["blue"], "600"))
        out.append(icon("flame", sx, sy + 14))
        out.append(text(sx + 24, sy + 27, f"Current streak {d['streak_cur']} day" + ("s" if d['streak_cur'] != 1 else ""), 13.5, C["dark"]))
        out.append(icon("star", sx, sy + 40))
        out.append(text(sx + 24, sy + 53, f"Best streak {d['streak_best']} days", 13.5, C["dark"]))
        out.append(icon("commit", sx, sy + 72))
        out.append(text(sx + 24, sy + 85, "Commits per day", 14.5, C["blue"], "600"))
        out.append(text(sx + 24, sy + 110, f"Highest in a day at {d['day_max']}", 13.5, C["dark"]))
        out.append(text(sx + 24, sy + 135, f"Average per day at ~{d['day_avg']:.2f}", 13.5, C["dark"]))
        y = max(chart_bottom, sy + 150)
    else:
        y = chart_y + 30

    H = int(y + 18)
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">'
           + "".join(out).replace("__H__", str(H - 1)) + "</svg>")
    return svg


def main():
    data = collect()
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(render(data, "light"))
    dark_out = OUT[:-4] + "-dark.svg" if OUT.endswith(".svg") else OUT + "-dark.svg"
    with open(dark_out, "w", encoding="utf-8") as f:
        f.write(render(data, "dark"))
    print(f"wrote {OUT} and {dark_out}; total_contrib={data['total_contrib']}")


if __name__ == "__main__":
    sys.exit(main())
