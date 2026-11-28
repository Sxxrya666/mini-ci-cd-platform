from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any


def write_reports(run: dict[str, Any], report_dir: Path) -> None:
    report_dir.mkdir(parents=True, exist_ok=True)
    run_id = run["run_id"]
    json_path = report_dir / f"{run_id}.json"
    html_path = report_dir / f"{run_id}.html"
    json_path.write_text(json.dumps(run, indent=2, sort_keys=True), encoding="utf-8")

    stage_rows = "".join(
        "<tr><td>{}</td><td class='{}'>{}</td><td>{:.3f}s</td><td>{}</td></tr>".format(
            html.escape(stage["name"]), html.escape(stage["status"]),
            html.escape(stage["status"]), stage["duration_seconds"],
            html.escape(stage.get("details", "")),
        ) for stage in run["stages"]
    )
    lint_issues = "".join(
        "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
            html.escape(item["file"]), item["line"], html.escape(item["code"]),
            html.escape(item["message"]),
        ) for item in run["lint"].get("issues", [])[:20]
    ) or "<tr><td colspan='4'>No lint findings recorded.</td></tr>"
    artifact_rows = "".join(
        "<tr><td><a href='{}'>{}</a></td><td>{}</td><td>{:,} bytes</td><td><code>{}</code></td><td>{}</td></tr>".format(
            html.escape(item["download_url"], quote=True), html.escape(item["name"]),
            html.escape(item["version"]), item["size_bytes"],
            html.escape(item["sha256"]), html.escape(item["run_id"]),
        ) for item in run["artifacts"]
    ) or "<tr><td colspan='5'>No downloadable artifacts. A failed run is not published.</td></tr>"
    image = run.get("image") or {}
    image_line = "Not published"
    if image.get("name"):
        tags = ", ".join(f"{image['name']}:{tag}" for tag in image.get("tags", []))
        digests = ", ".join(f"{k}: {v or 'not returned'}" for k, v in image.get("digests", {}).items())
        size = f"{image['size_bytes']:,} bytes" if image.get("size_bytes") else "unknown"
        image_line = f"{html.escape(tags)}<br>Size: {size}<br>Digests: {html.escape(digests)}"
    environment_rows = "".join(
        f"<tr><td>{html.escape(k)}</td><td>{html.escape(str(v))}</td></tr>"
        for k, v in run.get("environment", {}).items()
    )
    error_rows = "".join(
        f"<li><b>{html.escape(e['stage'])}</b>: {html.escape(e['message'])}</li>"
        for e in run.get("errors", [])
    ) or "<li>None</li>"
    css = "body{font:15px system-ui;max-width:1100px;margin:32px auto;padding:0 20px;color:#18212b}"
    css += "table{border-collapse:collapse;width:100%;margin:12px 0 26px}td,th{border:1px solid #d6dce2;padding:9px;text-align:left;vertical-align:top}th{background:#f2f5f8}.passed{color:#147d39}.failed{color:#b42318}.skipped{color:#737373}code{overflow-wrap:anywhere}"
    doc = f"""<!doctype html><html><head><meta charset='utf-8'><title>Run {html.escape(run_id)}</title><style>{css}</style></head><body>
<h1>Pipeline report</h1><h2 class='{html.escape(run['overall_status'])}'>Overall: {html.escape(run['overall_status'].upper())}</h2>
<h3>Run metadata</h3><table><tbody>
<tr><th>Run ID</th><td>{html.escape(run_id)}</td></tr><tr><th>Triggered</th><td>{html.escape(run['triggered_at'])}</td></tr>
<tr><th>Repository</th><td>{html.escape(run['repo_url'])}</td></tr><tr><th>Requested ref / checked out</th><td>{html.escape(run['requested_ref'])} / {html.escape(str(run.get('branch')))}</td></tr>
<tr><th>Commit SHA</th><td><code>{html.escape(str(run.get('commit_sha')))}</code></td></tr><tr><th>Author / message</th><td>{html.escape(str(run.get('commit_author')))} — {html.escape(str(run.get('commit_message')))}</td></tr>
<tr><th>Language</th><td>{html.escape(str(run.get('language')))}</td></tr><tr><th>Lint policy</th><td>{html.escape(run['lint_policy'])}</td></tr>
<tr><th>Total duration</th><td>{run['total_duration_seconds']:.3f}s</td></tr></tbody></table>
<h3>Stage timings</h3><table><thead><tr><th>Stage</th><th>Status</th><th>Duration</th><th>Details</th></tr></thead><tbody>{stage_rows}</tbody></table>
<h3>Lint report</h3><p>Tool: {html.escape(str(run['lint'].get('tool')))}; errors: {run['lint']['errors']}; warnings: {run['lint']['warnings']}. Policy: {html.escape(run['lint_policy'])}.</p>
<table><thead><tr><th>File</th><th>Line</th><th>Rule</th><th>Issue</th></tr></thead><tbody>{lint_issues}</tbody></table>
<h3>Test report</h3><p>Run: {run['tests']['run']} | Passed: {run['tests']['passed']} | Failed: {run['tests']['failed']} | Skipped: {run['tests']['skipped']}</p>
<h3>Published container image</h3><p>{image_line}</p>
<h3>Downloadable artifacts</h3><table><thead><tr><th>Name</th><th>Version</th><th>Size</th><th>SHA-256</th><th>Run ID</th></tr></thead><tbody>{artifact_rows}</tbody></table>
<h3>Environment</h3><table><tbody>{environment_rows}</tbody></table>
<h3>Errors</h3><ul>{error_rows}</ul><p><a href='/'>Back to run history</a></p></body></html>"""
    html_path.write_text(doc, encoding="utf-8")
