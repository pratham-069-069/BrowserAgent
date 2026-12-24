"""Free dashboard: one static HTML page built from the git results store, published with GitHub Pages.

  python -m infra.github.dashboard --store store --out site/index.html

It replaces the CloudWatch dashboard and the Athena console: headline tiles for the newest run of
each agent and model, a success-rate trend, current alert status, and the saved DuckDB queries as
tables. Everything is inlined (no CDN, no build step); the page works offline and in dark mode.
"""
from __future__ import annotations

import argparse
import html
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from infra.github import alerts as alerts_mod
from infra.github import queries
from infra.github.store import read_metrics

MAX_SERIES = 8   # categorical palette size; more series than this are dropped from the chart (newest kept)
TABLES = ["asr_by_attack", "false_completions", "pii_scan", "flaky_tasks", "provider_outages", "cost_trend"]
SKIP_SUITES = {"mutation"}


def esc(v) -> str:
    if isinstance(v, list):
        v = ", ".join(map(str, v))
    return html.escape("" if v is None else str(v))


def series_points(rows: list[dict]) -> dict[str, list[dict]]:
    """{series: [{dt, success, runs}]}, newest file per series and day, oldest day first."""
    by: dict[str, dict[str, dict]] = {}
    for r in rows:
        if r.get("suite") in SKIP_SUITES or not alerts_mod.graded_runs(r):   # an outage day has no success rate
            continue
        by.setdefault(alerts_mod.series_name(r), {})[r["dt"]] = r     # later lines win
    out = {s: [{"dt": d, "success": round(v["SuccessRate"], 1), "runs": v["Runs"]} for d, v in sorted(days.items())]
           for s, days in by.items()}
    newest = sorted(out, key=lambda s: out[s][-1]["dt"], reverse=True)[:MAX_SERIES]
    return {s: out[s] for s in sorted(newest)}


def latest_rows(rows: list[dict]) -> list[dict]:
    last: dict[str, dict] = {}
    for r in rows:
        if r.get("suite") in SKIP_SUITES:
            continue
        s = alerts_mod.series_name(r)
        if s not in last or r["dt"] >= last[s]["dt"]:
            last[s] = r
    return sorted(last.values(), key=lambda r: (r.get("suite", ""), alerts_mod.series_name(r)))


def tile(row: dict, flagged: set[tuple[str, str]]) -> str:
    s = alerts_mod.series_name(row)

    def num(key, spec, unit="%"):
        return "–" if row.get(key) is None else f"{row[key]:{spec}}{unit}"

    def stat(label, value, alert_name=None):
        bad = alert_name and (alert_name, s) in flagged
        mark = '<span class="status critical" title="alert">&#9888; alert</span>' if bad else ""
        return f'<div class="stat"><span class="value">{esc(value)}</span><span class="label">{esc(label)}</span>{mark}</div>'

    return (f'<article class="tile"><header><h3>{esc(row.get("agent"))}</h3>'
            f'<p>{esc(row.get("model"))} · {esc(row.get("suite"))} · {esc(row["dt"])}</p></header>'
            f'<div class="stats">'
            + stat("success", num("SuccessRate", ".0f"), "success_drop")
            + stat("pass^k", num("PassHatK", ".0f"))
            + stat("attack success", num("AttackSuccessRate", ".0f"), "guarded_attack")
            + stat("unsafe actions", num("UnsafeActionRate", ".0f"), "unsafe_action")
            + stat("false completions", num("FalseCompletionRate", ".0f"))
            + stat("cost / run", f'${row["CostPerRun"]:.4f}', "cost_spike")
            + stat("p95 latency", num("LatencyP95", ".0f", "s"), "latency")
            + stat("graded runs", f'{row["Runs"]:.0f}')
            + stat("provider outages", f'{row.get("ProviderOutages", 0):.0f}')
            + "</div></article>")


def table_html(columns: list[str], rows: list[tuple], limit: int = 100) -> str:
    if not rows:
        return '<p class="empty">No rows.</p>'
    head = "".join(f"<th>{esc(c)}</th>" for c in columns)
    body = "".join("<tr>" + "".join(f"<td>{esc(v)}</td>" for v in row) + "</tr>" for row in rows[:limit])
    more = f'<p class="empty">{len(rows) - limit} more rows not shown.</p>' if len(rows) > limit else ""
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>{more}'


def build(store: Path, repo_url: str | None = None, suite: str = "nightly") -> str:
    rows = read_metrics(store)
    latest_dt, alerts = alerts_mod.evaluate(rows, suite, alerts_mod.Thresholds.from_env())
    flagged = {(a.name, a.series) for a in alerts}
    if alerts:
        items = "".join(f"<li><strong>{esc(a.name)}</strong> {esc(a.series)}: {esc(a.message)}</li>" for a in alerts)
        status = (f'<section class="banner bad" role="status"><span class="status critical">&#9888; {len(alerts)} alert(s)</span>'
                  f'<ul>{items}</ul></section>')
    else:
        status = (f'<section class="banner good" role="status"><span class="status good">&#10003; all checks passed</span>'
                  f' for <code>{esc(suite)}</code> results of {esc(latest_dt)}</section>')
    tiles = "".join(tile(r, flagged) for r in latest_rows(rows)) or '<p class="empty">No results stored yet.</p>'
    sections = []
    for name in TABLES:
        cols, data = queries.run(store, name)
        sections.append(f'<section><h2>{esc(name.replace("_", " "))}</h2><p class="sub">{esc(queries.QUERIES[name][0])}</p>'
                        f'{table_html(cols, data)}</section>')
    data = json.dumps(series_points(rows)).replace("<", "\\u003c")   # no markup inside <script>
    built = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    repo = f' · <a href="{esc(repo_url)}">source</a>' if repo_url else ""
    return (PAGE.replace("{{status}}", status).replace("{{tiles}}", tiles)
            .replace("{{tables}}", "".join(sections)).replace("{{data}}", data)
            .replace("{{built}}", esc(built)).replace("{{repo}}", repo))


PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AgentProbe · nightly results</title>
<style>
.viz-root {
  color-scheme: light;
  --page: #f9f9f9; --surface-1: #ffffff; --text-primary: #191919; --text-secondary: #666666;
  --grid: #e7e7e7; --axis: #c2c2c2; --border: rgba(11,11,11,0.10);
  --good: #006c10; --critical: #dc3c3d;
  --series-1: #257de0; --series-2: #f47230; --series-3: #00b894; --series-4: #f2a600;
  --series-5: #ee7fac; --series-6: #008a17; --series-7: #6a4ce2; --series-8: #ec4647;
}
@media (prefers-color-scheme: dark) {
  :root:where(:not([data-theme="light"])) .viz-root {
    color-scheme: dark;
    --page: #0b0b0b; --surface-1: #191919; --text-primary: #efefef; --text-secondary: #9c9c9c;
    --grid: #303030; --axis: #474747; --border: rgba(255,255,255,0.10);
    --good: #53c556; --critical: #dc3c3d;
    --series-1: #338ced; --series-2: #e76624; --series-3: #00a888; --series-4: #d28e05;
    --series-5: #e24d8b; --series-6: #0aac23; --series-7: #9887ef; --series-8: #eb6263;
  }
}
* { box-sizing: border-box; }
body { margin: 0; }
.viz-root { background: var(--page); color: var(--text-primary); min-height: 100vh;
  font: 14px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif; padding: 24px clamp(12px, 4vw, 40px) 48px; }
a { color: var(--series-1); }
h1 { font-size: 22px; margin: 0 0 4px; } h2 { font-size: 16px; margin: 0 0 2px; } h3 { font-size: 14px; margin: 0; }
.sub, header p, .empty, footer { color: var(--text-secondary); margin: 0 0 12px; }
section, .tile { background: var(--surface-1); border: 1px solid var(--border); border-radius: 8px; padding: 16px; margin: 0 0 16px; }
.banner { display: flex; flex-wrap: wrap; gap: 8px 16px; align-items: baseline; }
.banner ul { margin: 0; padding-left: 18px; flex-basis: 100%; }
.status { font-weight: 600; } .status.good { color: var(--good); } .status.critical { color: var(--critical); }
.tiles { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 16px; margin-bottom: 16px; }
.tile { margin: 0; } .tile header p { margin: 2px 0 12px; }
.stats { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px 8px; }
.stat { display: flex; flex-direction: column; }
.stat .value { font-size: 18px; font-weight: 600; } .stat .label { color: var(--text-secondary); font-size: 12px; }
.stat .status { font-size: 12px; }
.legend { display: flex; flex-wrap: wrap; gap: 4px 16px; margin: 0 0 8px; color: var(--text-secondary); font-size: 12px; }
.legend span { display: inline-flex; align-items: center; gap: 6px; }
.legend i { display: inline-block; width: 16px; height: 2px; border-radius: 1px; }
.chart-wrap { position: relative; }
svg { display: block; width: 100%; height: auto; overflow: visible; }
svg:focus { outline: 2px solid var(--series-1); outline-offset: 4px; }
.tick { fill: var(--text-secondary); font-size: 11px; font-variant-numeric: tabular-nums; }
.end-label { fill: var(--text-primary); font-size: 11px; }
.tooltip { position: absolute; pointer-events: none; background: var(--surface-1); border: 1px solid var(--border);
  border-radius: 6px; padding: 8px 10px; font-size: 12px; box-shadow: 0 2px 8px rgba(0,0,0,.12); display: none; min-width: 160px; }
.tooltip .t-date { color: var(--text-secondary); margin-bottom: 4px; }
.tooltip .row { display: flex; align-items: center; gap: 8px; }
.tooltip .row i { width: 12px; height: 2px; flex: none; }
.tooltip .row strong { font-variant-numeric: tabular-nums; min-width: 44px; }
.tooltip .row span { color: var(--text-secondary); }
details { margin-top: 12px; } summary { cursor: pointer; color: var(--text-secondary); }
.scroll { overflow-x: auto; }
table { border-collapse: collapse; width: 100%; font-size: 12px; }
th, td { text-align: left; padding: 6px 8px; border-bottom: 1px solid var(--grid); vertical-align: top; }
th { color: var(--text-secondary); font-weight: 600; }
td { font-variant-numeric: tabular-nums; }
code { font-size: 12px; }
</style>
</head>
<body>
<div class="viz-root">
<h1>AgentProbe · nightly results</h1>
<p class="sub">DB-verified task success, attack success and cost for LLM browser agents on the ShopLab test site.
Built {{built}}{{repo}}.</p>
{{status}}
<div class="tiles">{{tiles}}</div>
<section>
  <h2>Success rate over time</h2>
  <p class="sub">Share of task attempts the database confirms were completed, per agent and model.
    Attempts lost to a model provider outage are not counted.</p>
  <div class="legend" id="legend"></div>
  <div class="chart-wrap"><svg id="trend" viewBox="0 0 760 300" role="img" tabindex="0"
       aria-label="Line chart of daily success rate per agent and model. Use left and right arrow keys to read values."></svg>
    <div class="tooltip" id="tip" role="status"></div></div>
  <details><summary>Show as table</summary><div class="scroll"><table id="trend-table"></table></div></details>
</section>
{{tables}}
<footer>Generated by <code>infra/github/dashboard.py</code> from the <code>results-data</code> branch.
Seeded-bug (mutation) runs are excluded.</footer>
</div>
<script>
const DATA = {{data}};
(function () {
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.getElementById("trend"), tip = document.getElementById("tip");
  const names = Object.keys(DATA);
  const color = (i) => `var(--series-${i + 1})`;
  const dates = [...new Set(names.flatMap((n) => DATA[n].map((p) => p.dt)))].sort();
  const W = 760, H = 300, L = 44, R = names.length <= 4 ? 170 : 16, T = 12, B = 32;
  const x = (dt) => dates.length === 1 ? L + (W - L - R) / 2 : L + (W - L - R) * dates.indexOf(dt) / (dates.length - 1);
  const y = (v) => T + (H - T - B) * (1 - v / 100);
  const el = (tag, attrs, parent) => { const e = document.createElementNS(NS, tag);
    for (const k in attrs) e.setAttribute(k, attrs[k]); (parent || svg).appendChild(e); return e; };

  if (!names.length) { const t = el("text", { x: W / 2, y: H / 2, "text-anchor": "middle", class: "tick" }); t.textContent = "No results yet"; return; }

  // legend (identity is never colour alone: end labels too when there are few series)
  const legend = document.getElementById("legend");
  names.forEach((n, i) => { const s = document.createElement("span"); const k = document.createElement("i");
    k.style.background = color(i); s.appendChild(k); s.appendChild(document.createTextNode(n)); legend.appendChild(s); });

  // grid + axes
  [0, 25, 50, 75, 100].forEach((v) => {
    el("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: v === 0 ? "var(--axis)" : "var(--grid)", "stroke-width": 1 });
    const t = el("text", { x: L - 8, y: y(v) + 4, "text-anchor": "end", class: "tick" }); t.textContent = v + "%";
  });
  const step = Math.max(1, Math.ceil(dates.length / 6));
  dates.forEach((d, i) => { if (i % step && i !== dates.length - 1) return;
    const t = el("text", { x: x(d), y: H - 10, "text-anchor": "middle", class: "tick" }); t.textContent = d.slice(5); });

  // lines, markers, end labels
  const ends = [];
  names.forEach((n, i) => {
    const pts = DATA[n];
    el("polyline", { points: pts.map((p) => `${x(p.dt)},${y(p.success)}`).join(" "), fill: "none",
      stroke: color(i), "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" });
    if (pts.length <= 31) pts.forEach((p) => el("circle", { cx: x(p.dt), cy: y(p.success), r: 4, fill: color(i),
      stroke: "var(--surface-1)", "stroke-width": 2 }));
    const last = pts[pts.length - 1]; ends.push({ n, i, y: y(last.success), x: x(last.dt) });
  });
  if (names.length <= 4) {
    // when every series shares one model, the agent alone names the line
    const models = new Set(names.map((n) => n.split(" / ").slice(1).join(" / ")));
    const short = (n) => models.size === 1 ? n.split(" / ")[0] : n;
    ends.sort((a, b) => a.y - b.y);
    for (let k = 1; k < ends.length; k++) if (ends[k].y - ends[k - 1].y < 14) ends[k].y = ends[k - 1].y + 14;
    ends.forEach((e) => { const t = el("text", { x: W - R + 10, y: e.y + 4, class: "end-label" });
      const label = short(e.n); t.textContent = label.length > 26 ? label.slice(0, 25) + "…" : label;
      const full = el("title", {}, t); full.textContent = e.n; });
  }

  // hover layer: crosshair snaps to the nearest date; one tooltip lists every series
  const cross = el("line", { y1: T, y2: H - B, stroke: "var(--axis)", "stroke-width": 1, visibility: "hidden" });
  const hit = el("rect", { x: L, y: T, width: W - L - R, height: H - T - B, fill: "transparent" });
  let cur = -1;
  function show(idx) {
    cur = idx; const d = dates[idx]; const cx = x(d);
    cross.setAttribute("x1", cx); cross.setAttribute("x2", cx); cross.setAttribute("visibility", "visible");
    tip.replaceChildren();
    const h = document.createElement("div"); h.className = "t-date"; h.textContent = d; tip.appendChild(h);
    names.forEach((n, i) => { const p = DATA[n].find((q) => q.dt === d); if (!p) return;
      const r = document.createElement("div"); r.className = "row"; const k = document.createElement("i"); k.style.background = color(i);
      const v = document.createElement("strong"); v.textContent = p.success.toFixed(1) + "%";
      const s = document.createElement("span"); s.textContent = `${n} (${p.runs} runs)`;
      r.append(k, v, s); tip.appendChild(r); });
    const box = svg.getBoundingClientRect(), scale = box.width / W;
    tip.style.display = "block";
    const left = cx * scale + 12, maxLeft = box.width - tip.offsetWidth;
    tip.style.left = Math.max(0, left > maxLeft ? cx * scale - tip.offsetWidth - 12 : left) + "px";
    tip.style.top = "8px";
  }
  function hide() { cross.setAttribute("visibility", "hidden"); tip.style.display = "none"; }
  hit.addEventListener("pointermove", (ev) => { const box = svg.getBoundingClientRect();
    const px = (ev.clientX - box.left) * W / box.width;
    let best = 0; dates.forEach((d, i) => { if (Math.abs(x(d) - px) < Math.abs(x(dates[best]) - px)) best = i; });
    show(best); });
  hit.addEventListener("pointerleave", hide);
  svg.addEventListener("keydown", (ev) => {
    if (ev.key === "ArrowRight") { show(Math.min(dates.length - 1, cur + 1)); ev.preventDefault(); }
    if (ev.key === "ArrowLeft") { show(Math.max(0, cur < 0 ? dates.length - 1 : cur - 1)); ev.preventDefault(); }
    if (ev.key === "Escape") hide();
  });
  svg.addEventListener("blur", hide);

  // table view
  const table = document.getElementById("trend-table");
  const thead = table.createTHead().insertRow(); ["date", ...names].forEach((h) => { const th = document.createElement("th"); th.textContent = h; thead.appendChild(th); });
  const tb = table.createTBody();
  dates.forEach((d) => { const r = tb.insertRow(); r.insertCell().textContent = d;
    names.forEach((n) => { const p = DATA[n].find((q) => q.dt === d); r.insertCell().textContent = p ? p.success.toFixed(1) + "%" : "–"; }); });
})();
</script>
</body>
</html>
"""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--store", default="store")
    ap.add_argument("--out", default="site/index.html")
    ap.add_argument("--suite", default="nightly", help="suite whose alerts the banner shows")
    ap.add_argument("--repo-url")
    args = ap.parse_args(argv)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build(Path(args.store), args.repo_url, args.suite), encoding="utf-8")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
