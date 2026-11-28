import json
import tempfile
import unittest
from pathlib import Path

from src.reporting import write_reports


class ReportingTests(unittest.TestCase):
    def test_writes_json_and_html_with_stage_and_artifact_data(self):
        run = {
            "run_id": "test-run-001", "triggered_at": "2026-11-28T10:00:00+00:00",
            "repo_url": "https://github.com/example/project.git", "repo": "project",
            "requested_ref": "main", "branch": "main", "commit_sha": "abc123",
            "commit_author": "Dev", "commit_message": "initial", "overall_status": "passed",
            "lint_policy": "warn", "language": "python", "total_duration_seconds": 2.5,
            "stages": [{"name": "test", "status": "passed", "duration_seconds": 1.2, "details": ""}],
            "lint": {"tool": "Ruff", "errors": 0, "warnings": 0, "issues": []},
            "tests": {"run": 2, "passed": 2, "failed": 0, "skipped": 0},
            "artifacts": [{"name": "bundle.tgz", "version": "1.0.0", "size_bytes": 20,
                           "sha256": "f" * 64, "run_id": "test-run-001", "download_url": "/artifacts/bundle.tgz"}],
            "image": {}, "environment": {"python": "Python 3"}, "errors": [],
        }
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            write_reports(run, out)
            data = json.loads((out / "test-run-001.json").read_text())
            page = (out / "test-run-001.html").read_text()
            self.assertEqual(data["overall_status"], "passed")
            self.assertIn("Stage timings", page)
            self.assertIn("bundle.tgz", page)
            self.assertIn("f" * 64, page)


if __name__ == "__main__":
    unittest.main()
