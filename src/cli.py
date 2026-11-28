from __future__ import annotations

import argparse
import json
import mimetypes
import os
import sys
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from .pipeline import DATA_DIR, ROOT, run_pipeline


def history() -> int:
    report_dir = DATA_DIR / "reports"
    files = sorted(report_dir.glob("*.json"), reverse=True) if report_dir.exists() else []
    if not files:
        print("No runs yet. Start one with: python -m src.cli run --repo URL --ref BRANCH")
        return 0
    print(f"{'RUN ID':34} {'STATUS':10} {'COMMIT':14} {'DURATION':10} REPOSITORY")
    for path in files:
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
            print(f"{item['run_id']:34} {item['overall_status']:10} {str(item.get('commit_sha') or '-')[:12]:14} "
                  f"{item.get('total_duration_seconds', 0):.2f}s       {item.get('repo', '-')}")
        except (OSError, ValueError, KeyError):
            continue
    return 0


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(DATA_DIR), **kwargs)

    def do_GET(self) -> None:
        path = unquote(urlparse(self.path).path)
        if path == "/":
            self._history_page()
            return
        if path == "/downloads":
            self._downloads_page()
            return
        if path.startswith("/runs/"):
            run_id = path.rsplit("/", 1)[-1]
            target = DATA_DIR / "reports" / f"{run_id}.html"
            self._serve_file(target)
            return
        if path.startswith("/artifacts/"):
            name = Path(path).name
            self._serve_file(DATA_DIR / "artifacts" / name, attachment=True)
            return
        self.send_error(404, "Not found")

    def _serve_file(self, target: Path, attachment: bool = False) -> None:
        root = (DATA_DIR / ("artifacts" if attachment else "reports")).resolve()
        try:
            resolved = target.resolve(strict=True)
            if root not in resolved.parents or not resolved.is_file():
                raise FileNotFoundError
        except FileNotFoundError:
            self.send_error(404, "File not found")
            return
        content = resolved.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream" if attachment else "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{resolved.name}"')
        self.end_headers()
        self.wfile.write(content)

    def _history_page(self) -> None:
        report_dir = DATA_DIR / "reports"
        report_files = sorted(report_dir.glob("*.json"), reverse=True) if report_dir.exists() else []
        rows = []
        for path in report_files:
            try:
                run = json.loads(path.read_text(encoding="utf-8"))
                rows.append("<tr><td><a href='/runs/{0}'>{0}</a></td><td>{1}</td><td>{2}</td><td>{3}</td></tr>".format(
                    run["run_id"], run["overall_status"], run.get("repo", ""), str(run.get("commit_sha") or "-")[:12]))
            except (OSError, ValueError, KeyError):
                continue
        table = "".join(rows) or "<tr><td colspan='4'>No runs yet</td></tr>"
        body = "<!doctype html><html><head><meta charset='utf-8'><title>Mini CI/CD</title>" \
               "<style>body{font:16px system-ui;max-width:1000px;margin:40px auto;padding:0 20px}" \
               "table{border-collapse:collapse;width:100%}td,th{padding:10px;border:1px solid #ddd;text-align:left}</style>" \
               f"</head><body><h1>Mini CI/CD — run history</h1><p><a href='/downloads'>All downloadable artifacts</a></p><table><thead><tr><th>Run ID</th><th>Status</th><th>Repository</th><th>Commit</th></tr></thead><tbody>{table}</tbody></table>" \
               "<p>Trigger new runs from the CLI. Artifacts are linked from each report.</p></body></html>"
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _downloads_page(self) -> None:
        report_dir = DATA_DIR / "reports"
        rows = []
        report_files = sorted(report_dir.glob("*.json"), reverse=True) if report_dir.exists() else []
        for path in report_files:
            try:
                run = json.loads(path.read_text(encoding="utf-8"))
                for artifact in run.get("artifacts", []):
                    rows.append("<tr><td><a href='{0}'>{1}</a></td><td>{2}</td><td>{3:,} bytes</td>"
                                "<td><code>{4}</code></td><td>{5}</td></tr>".format(
                                    artifact.get("download_url", ""), artifact.get("name", ""),
                                    artifact.get("version", ""), int(artifact.get("size_bytes", 0)),
                                    artifact.get("sha256", ""), artifact.get("run_id", "")))
            except (OSError, ValueError, KeyError, TypeError):
                continue
        table = "".join(rows) or "<tr><td colspan='5'>No artifacts published yet</td></tr>"
        body = "<!doctype html><html><head><meta charset='utf-8'><title>Downloads</title>"
        body += "<style>body{font:16px system-ui;max-width:1100px;margin:40px auto;padding:0 20px}"
        body += "table{border-collapse:collapse;width:100%}td,th{padding:10px;border:1px solid #ddd;text-align:left}code{overflow-wrap:anywhere}</style>"
        body += f"</head><body><h1>Published artifacts</h1><table><thead><tr><th>Name / Download</th><th>Version</th><th>Size</th><th>SHA-256</th><th>Run ID</th></tr></thead><tbody>{table}</tbody></table><p><a href='/'>Back to run history</a></p></body></html>"
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt: str, *args) -> None:
        print(f"[web] {self.address_string()} - {fmt % args}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Self-hosted mini CI/CD pipeline")
    sub = parser.add_subparsers(dest="command", required=True)
    run_parser = sub.add_parser("run", help="run the pipeline")
    run_parser.add_argument("--repo", required=True, help="public Git repository URL")
    run_parser.add_argument("--ref", default="main", help="branch, tag, or commit SHA (default: main)")
    run_parser.add_argument("--version", default="1.0.0", help="artifact/image version")
    run_parser.add_argument("--registry", default="localhost:5000", help="local registry host:port")
    run_parser.add_argument("--lint-policy", choices=("warn", "block"), default="warn",
                            help="warn continues after lint findings; block stops")
    run_parser.add_argument("--no-sample-copy", action="store_true", help="do not copy reports into sample-reports/")
    sub.add_parser("history", help="list previous runs")
    serve_parser = sub.add_parser("serve", help="serve run history, reports and downloads")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()

    if args.command == "run":
        try:
            run = run_pipeline(args.repo, args.ref, args.version, args.registry,
                               args.lint_policy, save_sample=not args.no_sample_copy)
        except Exception as exc:
            print(f"Pipeline could not start: {exc}", file=sys.stderr)
            return 2
        print(json.dumps({
            "run_id": run["run_id"], "status": run["overall_status"],
            "commit": str(run.get("commit_sha") or "-")[:12],
            "report": str(DATA_DIR / "reports" / f"{run['run_id']}.html"),
            "dashboard": "http://127.0.0.1:8080/",
        }, indent=2))
        return 0 if run["overall_status"] == "passed" else 1
    if args.command == "history":
        return history()
    if args.command == "serve":
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        server = ThreadingHTTPServer((args.host, args.port), Handler)
        print(f"Dashboard: http://{args.host}:{args.port}/ (Ctrl+C to stop)")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nStopping dashboard")
        finally:
            server.server_close()
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
