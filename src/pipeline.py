from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import time
import urllib.error
import urllib.request
import uuid
import venv
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .reporting import write_reports

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.environ.get("MINICI_DATA", Path.home() / ".minici-data")).resolve()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def run_cmd(args: list[str], *, cwd: Path | None = None, timeout: int = 900,
            env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Run commands without a shell, preserving output for reports."""
    return subprocess.run(
        args,
        cwd=str(cwd) if cwd else None,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=timeout,
        env=env,
        check=False,
    )


def slug_from_url(url: str) -> str:
    path = url.rstrip("/").split("/")[-1]
    if path.endswith(".git"):
        path = path[:-4]
    slug = re.sub(r"[^a-z0-9_.-]+", "-", path.lower()).strip("-_.")
    if not slug:
        raise ValueError("Could not derive a safe image name from repository URL")
    return slug[:100]


def validate_repo_url(url: str) -> None:
    from urllib.parse import urlparse
    parsed = urlparse(url)
    if parsed.scheme not in {"https", "http"} or not parsed.netloc:
        raise ValueError("Repository URL must be an http(s) URL")
    if parsed.username or parsed.password:
        raise ValueError("Do not embed credentials in the repository URL")


def stage_record(name: str) -> dict[str, Any]:
    return {"name": name, "status": "pending", "started_at": None,
            "ended_at": None, "duration_seconds": 0.0, "details": ""}


def execute_stage(run: dict[str, Any], name: str, fn) -> bool:
    stage = next(s for s in run["stages"] if s["name"] == name)
    stage["status"] = "running"
    stage["started_at"] = utc_now()
    started = time.perf_counter()
    try:
        fn()
        stage["status"] = "passed"
        return True
    except Exception as exc:  # stage boundary: record failure and continue to report
        stage["status"] = "failed"
        stage["details"] = str(exc)
        run["errors"].append({"stage": name, "message": str(exc)})
        return False
    finally:
        stage["ended_at"] = utc_now()
        stage["duration_seconds"] = round(time.perf_counter() - started, 3)


def skip_remaining(run: dict[str, Any], names: list[str], reason: str) -> None:
    for name in names:
        stage = next(s for s in run["stages"] if s["name"] == name)
        if stage["status"] == "pending":
            now = utc_now()
            stage["status"] = "skipped"
            stage["started_at"] = now
            stage["ended_at"] = now
            stage["duration_seconds"] = 0.0
            stage["details"] = reason


def _git(repo_dir: Path, *args: str, timeout: int = 900) -> str:
    result = run_cmd(["git", *args], cwd=repo_dir, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stdout[-4000:]}")
    return result.stdout.strip()


def _parse_ruff_output(output: str) -> list[dict[str, Any]]:
    try:
        raw = json.loads(output or "[]")
    except json.JSONDecodeError:
        return []
    issues = []
    for item in raw:
        loc = item.get("location") or {}
        issues.append({
            "code": item.get("code") or "RUFF",
            "message": item.get("message") or "",
            "file": item.get("filename") or "",
            "line": loc.get("row", 0),
            "column": loc.get("column", 0),
        })
    return issues


def _python_files(repo_dir: Path) -> bool:
    return any(repo_dir.rglob("*.py"))


def _detect_language(repo_dir: Path) -> str:
    if (repo_dir / "go.mod").exists():
        return "go"
    if (repo_dir / "package.json").exists():
        return "node"
    if _python_files(repo_dir) or (repo_dir / "pyproject.toml").exists():
        return "python"
    return "unknown"


def _find_python_requirements(repo_dir: Path) -> Path | None:
    for name in ("requirements-dev.txt", "requirements.txt"):
        for candidate in (repo_dir / name, repo_dir / "src" / name):
            if candidate.is_file():
                return candidate
    return None


def _safe_extract_exclusions(tarinfo: tarfile.TarInfo) -> tarfile.TarInfo | None:
    parts = Path(tarinfo.name).parts
    excluded = {".git", ".venv", "venv", "node_modules", "__pycache__",
                ".pytest_cache", ".mypy_cache", ".ruff_cache", "dist", "build"}
    if any(p in excluded for p in parts):
        return None
    return tarinfo


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _docker_available() -> None:
    result = run_cmd(["docker", "version", "--format", "{{.Server.Version}}"], timeout=20)
    if result.returncode:
        raise RuntimeError("Docker daemon is unavailable. Start Docker Desktop/Engine first. " + result.stdout[-1000:])


@contextmanager
def _publish_lock(lock_path: Path):
    """Cross-process lock around registry tag inspection and pushes."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as stream:
        if os.name == "nt":
            import msvcrt
            stream.seek(0, os.SEEK_END)
            if stream.tell() == 0:
                stream.write(b"\0")
                stream.flush()
            stream.seek(0)
            while True:
                try:
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.2)
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _registry_health(registry: str) -> None:
    url = f"http://{registry.rstrip('/')}/v2/"
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            if response.status not in (200, 401):
                raise RuntimeError(f"Registry health check returned HTTP {response.status}")
    except Exception as exc:
        raise RuntimeError(f"Local registry is unavailable at {url}. Run 'docker compose up -d': {exc}") from exc


def _registry_manifest(registry: str, image_name: str, tag: str) -> str | None:
    """Return registry manifest digest if a tag exists; None when it does not."""
    from urllib.parse import quote
    endpoint = registry.rstrip("/")
    url = f"http://{endpoint}/v2/{quote(image_name, safe='/')}/manifests/{quote(tag, safe=':._-')}"
    request = urllib.request.Request(url, method="HEAD", headers={
        "Accept": ", ".join([
            "application/vnd.oci.image.index.v1+json",
            "application/vnd.docker.distribution.manifest.list.v2+json",
            "application/vnd.oci.image.manifest.v1+json",
            "application/vnd.docker.distribution.manifest.v2+json",
        ])
    })
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.headers.get("Docker-Content-Digest")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise RuntimeError(f"Registry returned HTTP {exc.code} for {image_name}:{tag}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError(f"Cannot reach local registry at {url}: {exc}") from exc


def _registry_digest(registry: str, image_name: str, tag: str) -> str | None:
    return _registry_manifest(registry, image_name, tag)


def _write_auto_dockerfile(repo_dir: Path, language: str) -> tuple[Path, Path]:
    """Minimal fallback for repository choices that do not ship a Dockerfile."""
    generated = repo_dir / ".mini-ci" / "Dockerfile"
    generated.parent.mkdir(parents=True, exist_ok=True)
    if language == "python":
        requirements = "src/requirements.txt" if (repo_dir / "src/requirements.txt").exists() else "requirements.txt"
        generated.write_text(
            "FROM python:3.12-slim\nWORKDIR /app\n"
            f"COPY {requirements} /app/requirements.txt\n"
            "RUN pip install --no-cache-dir -r /app/requirements.txt\n"
            "COPY . /app\n"
            "EXPOSE 5000\n"
            "CMD [\"python\", \"-m\", \"flask\", \"--app\", \"src/app.py\", \"run\", "
            "\"--host=0.0.0.0\", \"--port=5000\"]\n",
            encoding="utf-8",
        )
    elif language == "go":
        generated.write_text(
            "FROM golang:1.23-alpine AS build\nWORKDIR /src\nCOPY . .\n"
            "RUN CGO_ENABLED=0 go build -o /app ./...\n"
            "FROM alpine:3.20\nCOPY --from=build /app /app\nENTRYPOINT [\"/app\"]\n",
            encoding="utf-8",
        )
    elif language == "node":
        generated.write_text(
            "FROM node:22-alpine\nWORKDIR /app\nCOPY package*.json ./\n"
            "RUN npm ci --omit=dev || npm install --omit=dev\nCOPY . .\n"
            "EXPOSE 3000\nCMD [\"npm\", \"start\"]\n",
            encoding="utf-8",
        )
    else:
        raise RuntimeError("No Dockerfile found and language could not be auto-detected")
    return generated, repo_dir


def run_pipeline(repo_url: str, ref: str = "main", version: str = "1.0.0",
                 registry: str = "localhost:5000", lint_policy: str = "warn",
                 save_sample: bool = True) -> dict[str, Any]:
    """Run checkout -> lint -> test -> build -> package -> publish -> report."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,49}", version):
        raise ValueError("Version must be a simple tag value (letters, numbers, ., _, +, -)")
    if lint_policy not in {"warn", "block"}:
        raise ValueError("lint_policy must be 'warn' or 'block'")
    if not ref or ref.startswith("-") or len(ref) > 255:
        raise ValueError("Ref must be a non-empty branch, tag, or commit value")
    if not re.fullmatch(r"[A-Za-z0-9.-]+(?::[0-9]{1,5})?", registry):
        raise ValueError("Registry must be a host or host:port, for example localhost:5000")

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "Z-" + uuid.uuid4().hex[:8]
    run_dir = DATA_DIR / "runs" / run_id
    repo_dir = run_dir / "repo"
    artifact_dir = DATA_DIR / "artifacts"
    report_dir = DATA_DIR / "reports"
    run_dir.mkdir(parents=True, exist_ok=False)
    artifact_dir.mkdir(parents=True, exist_ok=True)
    report_dir.mkdir(parents=True, exist_ok=True)

    run: dict[str, Any] = {
        "run_id": run_id, "triggered_at": utc_now(), "repo_url": repo_url,
        "repo": slug_from_url(repo_url), "requested_ref": ref, "branch": None,
        "commit_sha": None, "commit_author": None, "commit_message": None,
        "overall_status": "running", "lint_policy": lint_policy,
        "language": None, "stages": [stage_record(n) for n in
            ("checkout", "lint", "test", "build", "package", "publish", "report")],
        "lint": {"tool": None, "errors": 0, "warnings": 0, "issues": [], "output": ""},
        "tests": {"run": 0, "passed": 0, "failed": 0, "skipped": 0, "output": ""},
        "artifacts": [], "image": {}, "environment": {}, "errors": [],
        "total_duration_seconds": 0.0,
    }
    overall_start = time.perf_counter()
    python_exe: Path | None = None
    venv_dir = run_dir / ".venv"

    def checkout() -> None:
        validate_repo_url(repo_url)
        clone = run_cmd(["git", "clone", "--no-checkout", "--filter=blob:none", repo_url, str(repo_dir)], timeout=600)
        if clone.returncode:
            raise RuntimeError(f"git clone failed: {clone.stdout[-4000:]}")
        # Branch/tag refs are checked out directly; a commit SHA can be fetched on demand.
        checkout_result = run_cmd(["git", "checkout", "--detach", ref], cwd=repo_dir, timeout=120)
        if checkout_result.returncode:
            fetch = run_cmd(["git", "fetch", "--depth=1", "origin", ref], cwd=repo_dir, timeout=300)
            if fetch.returncode:
                raise RuntimeError(f"Could not fetch ref '{ref}': {fetch.stdout[-3000:]}")
            checkout_result = run_cmd(["git", "checkout", "--detach", "FETCH_HEAD"], cwd=repo_dir, timeout=120)
            if checkout_result.returncode:
                raise RuntimeError(f"Could not check out '{ref}': {checkout_result.stdout[-3000:]}")
        run["commit_sha"] = _git(repo_dir, "rev-parse", "HEAD")
        run["commit_author"] = _git(repo_dir, "show", "-s", "--format=%an", "HEAD")
        run["commit_message"] = _git(repo_dir, "show", "-s", "--format=%s", "HEAD")
        run["branch"] = _git(repo_dir, "branch", "--show-current") or ref
        run["language"] = _detect_language(repo_dir)
        if run["language"] == "unknown":
            raise RuntimeError("Could not detect Python, Go, or Node project")

    checkout_ok = execute_stage(run, "checkout", checkout)
    if not checkout_ok:
        skip_remaining(run, ["lint", "test", "build", "package", "publish"], "checkout failed")
    else:
        def lint() -> None:
            nonlocal python_exe
            language = run["language"]
            if language == "python":
                venv.EnvBuilder(with_pip=True).create(venv_dir)
                python_exe = venv_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
                requirements = _find_python_requirements(repo_dir)
                if requirements:
                    install = run_cmd([str(python_exe), "-m", "pip", "install", "-r", str(requirements)], timeout=600)
                    if install.returncode:
                        raise RuntimeError("Dependency installation failed: " + install.stdout[-3000:])
                else:
                    install = run_cmd([str(python_exe), "-m", "pip", "install", "ruff", "pytest"], timeout=600)
                    if install.returncode:
                        raise RuntimeError("Could not install Ruff/pytest: " + install.stdout[-3000:])
                # Ensure CI tools exist even if the project's dev requirements omit one.
                ensure = run_cmd([str(python_exe), "-m", "pip", "install", "ruff", "pytest"], timeout=600)
                if ensure.returncode:
                    raise RuntimeError("Could not provision lint/test tools: " + ensure.stdout[-3000:])
                ruff = run_cmd([str(python_exe), "-m", "ruff", "check", "--output-format=json", "."], cwd=repo_dir, timeout=300)
                run["lint"]["tool"] = "Ruff"
                run["lint"]["output"] = ruff.stdout[-12000:]
                run["lint"]["issues"] = _parse_ruff_output(ruff.stdout)
                run["lint"]["errors"] = len(run["lint"]["issues"])
                if ruff.returncode not in (0, 1):
                    raise RuntimeError("Ruff could not complete: " + ruff.stdout[-2000:])
                if ruff.returncode == 1:
                    raise RuntimeError(f"Ruff found {len(run['lint']['issues'])} issue(s); non-blocking policy={lint_policy}")
            elif language == "go":
                vet = run_cmd(["go", "vet", "./..."], cwd=repo_dir, timeout=300)
                run["lint"].update(tool="go vet", output=vet.stdout[-12000:])
                if vet.returncode:
                    run["lint"]["errors"] = max(1, len(vet.stdout.splitlines()))
                    raise RuntimeError("go vet found issues: " + vet.stdout[-2000:])
            elif language == "node":
                package = json.loads((repo_dir / "package.json").read_text(encoding="utf-8"))
                installer = "npm ci" if (repo_dir / "package-lock.json").exists() else "npm install"
                install = run_cmd(installer.split(), cwd=repo_dir, timeout=600)
                if install.returncode:
                    raise RuntimeError("npm dependency installation failed: " + install.stdout[-2000:])
                script = (package.get("scripts") or {}).get("lint")
                run["lint"].update(tool="npm run lint" if script else "not configured", output=install.stdout[-4000:])
                if script:
                    result = run_cmd(["npm", "run", "lint"], cwd=repo_dir, timeout=300)
                    run["lint"]["output"] += result.stdout[-8000:]
                    if result.returncode:
                        run["lint"]["errors"] = max(1, len(result.stdout.splitlines()))
                        raise RuntimeError("npm lint failed: " + result.stdout[-2000:])
            else:
                raise RuntimeError(f"Unsupported language: {language}")

        lint_ok = execute_stage(run, "lint", lint)
        if not lint_ok and lint_policy == "block":
            skip_remaining(run, ["test", "build", "package", "publish"], "lint failed and lint policy is block")
        else:
            def test() -> None:
                language = run["language"]
                if language == "python":
                    assert python_exe is not None
                    xml_path = run_dir / "junit.xml"
                    result = run_cmd([str(python_exe), "-m", "pytest", "-q", f"--junitxml={xml_path}"], cwd=repo_dir, timeout=600)
                    run["tests"]["output"] = result.stdout[-16000:]
                    if xml_path.exists():
                        import xml.etree.ElementTree as ET
                        root = ET.parse(xml_path).getroot()
                        suites = list(root) if root.tag == "testsuites" else [root]
                        for suite in suites:
                            run["tests"]["run"] += int(suite.attrib.get("tests", 0))
                            run["tests"]["failed"] += int(suite.attrib.get("failures", 0)) + int(suite.attrib.get("errors", 0))
                            run["tests"]["skipped"] += int(suite.attrib.get("skipped", 0))
                        run["tests"]["passed"] = max(0, run["tests"]["run"] - run["tests"]["failed"] - run["tests"]["skipped"])
                    if result.returncode:
                        raise RuntimeError("Tests failed; publish stage will not run. " + result.stdout[-2500:])
                elif language == "go":
                    result = run_cmd(["go", "test", "-json", "./..."], cwd=repo_dir, timeout=600)
                    run["tests"]["output"] = result.stdout[-16000:]
                    for line in result.stdout.splitlines():
                        try:
                            item = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if item.get("Action") == "pass" and item.get("Test"):
                            run["tests"]["passed"] += 1
                        elif item.get("Action") == "fail" and item.get("Test"):
                            run["tests"]["failed"] += 1
                        elif item.get("Action") == "skip" and item.get("Test"):
                            run["tests"]["skipped"] += 1
                    run["tests"]["run"] = sum(run["tests"][k] for k in ("passed", "failed", "skipped"))
                    if result.returncode:
                        raise RuntimeError("go test failed: " + result.stdout[-2500:])
                elif language == "node":
                    package = json.loads((repo_dir / "package.json").read_text(encoding="utf-8"))
                    if not (package.get("scripts") or {}).get("test"):
                        raise RuntimeError("package.json has no test script; refusing to claim tests passed")
                    result = run_cmd(["npm", "test", "--", "--runInBand"], cwd=repo_dir, timeout=600)
                    run["tests"]["output"] = result.stdout[-16000:]
                    if result.returncode:
                        raise RuntimeError("npm test failed: " + result.stdout[-2500:])
                    match = re.search(r"Tests:\s+(?:(\d+) failed,?\s*)?(?:(\d+) passed)?", result.stdout)
                    if match:
                        run["tests"]["failed"] = int(match.group(1) or 0)
                        run["tests"]["passed"] = int(match.group(2) or 0)
                        run["tests"]["run"] = run["tests"]["passed"] + run["tests"]["failed"]

            test_ok = execute_stage(run, "test", test)
            if not test_ok:
                skip_remaining(run, ["build", "package", "publish"], "tests failed; fail-fast policy blocks publication")
            else:
                def build() -> None:
                    language = run["language"]
                    if language == "python":
                        assert python_exe is not None
                        result = run_cmd([str(python_exe), "-m", "compileall", "-q", "."], cwd=repo_dir, timeout=300)
                    elif language == "go":
                        result = run_cmd(["go", "build", "./..."], cwd=repo_dir, timeout=600)
                    else:
                        result = run_cmd(["npm", "run", "build", "--if-present"], cwd=repo_dir, timeout=600)
                    if result.returncode:
                        raise RuntimeError("Build failed: " + result.stdout[-2500:])

                build_ok = execute_stage(run, "build", build)
                if not build_ok:
                    skip_remaining(run, ["package", "publish"], "build failed")
                else:
                    def package() -> None:
                        filename = f"{run['repo']}-{version}-{run['commit_sha'][:12]}-{run_id}.tar.gz"
                        output = artifact_dir / filename
                        with tarfile.open(output, "w:gz") as archive:
                            for item in repo_dir.iterdir():
                                archive.add(item, arcname=f"{run['repo']}/{item.name}", filter=_safe_extract_exclusions)
                        digest = _sha256(output)
                        run["artifacts"].append({
                            "name": filename, "version": version, "size_bytes": output.stat().st_size,
                            "sha256": digest, "run_id": run_id,
                            "download_url": f"/artifacts/{filename}",
                        })

                    package_ok = execute_stage(run, "package", package)
                    if package_ok:
                        def publish() -> None:
                            _docker_available()
                            _registry_health(registry)
                            image_name = f"{registry.split(':')[0].split('/')[0]}/{run['repo']}"
                            # Keep the registry hostname/port as supplied; normalise repository name.
                            image_name = f"{registry.split('/')[0]}/{run['repo']}"
                            sha_tag = f"sha-{run['commit_sha']}"
                            version_tag = f"v{version}-{run['commit_sha'][:12]}"
                            # Each run builds to a private local tag; only the short publish
                            # section below touches shared commit-derived tags.
                            temporary_tag = f"{image_name}:build-{run_id.replace('-', '')}"
                            dockerfile = repo_dir / "Dockerfile"
                            context = repo_dir
                            if not dockerfile.exists() and (repo_dir / "src" / "Dockerfile").exists():
                                dockerfile = repo_dir / "src" / "Dockerfile"
                                context = repo_dir / "src"
                            elif not dockerfile.exists():
                                dockerfile, context = _write_auto_dockerfile(repo_dir, run["language"])
                            build_cmd = ["docker", "build", "-f", str(dockerfile), "-t", temporary_tag, str(context)]
                            result = run_cmd(build_cmd, cwd=repo_dir, timeout=1200)
                            if result.returncode:
                                raise RuntimeError("Docker image build failed: " + result.stdout[-4000:])
                            inspect = run_cmd(["docker", "image", "inspect", "--format", "{{.Size}}", temporary_tag], timeout=30)
                            image_size = int(inspect.stdout.strip()) if inspect.returncode == 0 and inspect.stdout.strip().isdigit() else None
                            pushed: list[str] = []
                            digests: dict[str, str | None] = {}
                            with _publish_lock(DATA_DIR / "locks" / "registry-publish.lock"):
                                for tag in (sha_tag, version_tag):
                                    existing = _registry_manifest(registry, run["repo"], tag)
                                    if existing:
                                        # Immutable commit-derived tags: never overwrite an existing manifest.
                                        digests[tag] = existing
                                        pushed.append(f"{tag} (reused; already present)")
                                        continue
                                    tagged = run_cmd(["docker", "tag", temporary_tag, f"{image_name}:{tag}"], timeout=30)
                                    if tagged.returncode:
                                        raise RuntimeError(f"docker tag {tag} failed: {tagged.stdout[-2000:]}")
                                    push = run_cmd(["docker", "push", f"{image_name}:{tag}"], timeout=1200)
                                    if push.returncode:
                                        raise RuntimeError(f"docker push {tag} failed: {push.stdout[-3000:]}")
                                    digests[tag] = _registry_digest(registry, run["repo"], tag)
                                    pushed.append(tag)
                            run_cmd(["docker", "image", "rm", temporary_tag], timeout=30)
                            run["image"] = {
                                "name": image_name, "tags": [sha_tag, version_tag],
                                "digests": digests, "size_bytes": image_size,
                                "publish_actions": pushed,
                            }

                        execute_stage(run, "publish", publish)
                    else:
                        skip_remaining(run, ["publish"], "package failed")

    # Environment snapshot is best-effort and never masks the pipeline result.
    tool_commands = {
        "python": ["python", "--version"], "git": ["git", "--version"],
        "docker": ["docker", "--version"],
    }
    if run.get("language") == "go":
        tool_commands["go"] = ["go", "version"]
    elif run.get("language") == "node":
        tool_commands["node"] = ["node", "--version"]
        tool_commands["npm"] = ["npm", "--version"]
    for label, command in tool_commands.items():
        try:
            snap = run_cmd(command, timeout=10)
            run["environment"][label] = snap.stdout.strip() if snap.returncode == 0 else "unavailable"
        except Exception:
            run["environment"][label] = "unavailable"
    if python_exe and python_exe.exists():
        snap = run_cmd([str(python_exe), "-m", "ruff", "--version"], timeout=10)
        run["environment"]["ruff"] = snap.stdout.strip() if snap.returncode == 0 else "unavailable"

    critical_failed = any(s["status"] == "failed" for s in run["stages"] if s["name"] != "lint")
    lint_failed = next(s for s in run["stages"] if s["name"] == "lint")["status"] == "failed"
    run["overall_status"] = "failed" if critical_failed or (lint_failed and lint_policy == "block") else "passed"
    run["total_duration_seconds"] = round(time.perf_counter() - overall_start, 3)

    def report_stage() -> None:
        # First render is included in report-stage timing; render again after the
        # stage timer closes so the persisted report contains its final duration.
        write_reports(run, report_dir)
    execute_stage(run, "report", report_stage)
    run["total_duration_seconds"] = round(time.perf_counter() - overall_start, 3)
    write_reports(run, report_dir)
    if save_sample and run.get("commit_sha"):
        sample_dir = ROOT / "sample-reports"
        sample_dir.mkdir(exist_ok=True)
        shutil.copy2(report_dir / f"{run_id}.json", sample_dir / f"{run_id}.json")
        shutil.copy2(report_dir / f"{run_id}.html", sample_dir / f"{run_id}.html")
    return run
