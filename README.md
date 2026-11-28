# Mini CI/CD Platform

A small self-hosted CI pipeline orchestrated by Python. It clones any public Git repository/ref, records the exact commit, runs lint/tests/build, packages the source, pushes an image to a local Docker Registry, and writes HTML/JSON reports with run history.

## Architecture

```text
CLI (Python)
   |
   +--> GitHub (clone branch/tag/commit)
   |       |
   |       +--> checkout metadata (SHA, author, message)
   |
   +--> stages: lint -> test [hard gate] -> build -> package -> publish
   |       |                                      |          |
   |       |                                      |          +--> Docker Engine -> registry:2
   |       |                                      +--> tar.gz + SHA-256
   |       |
   |       +--> local run workspace
   |
   +--> data/reports/*.json + *.html
   +--> data/artifacts/*
                 |
                 +--> local dashboard/download endpoint :8080
```

State is persisted under `data/`: per-run clone/logs, reports, and artifacts. The registry stores image layers in its named Docker volume. The CLI has no hosted-CI dependency and uses subprocesses to invoke Git, language toolchains, and Docker.

## Run in under 3 commands

Prerequisites: Python 3.10+, Git, Docker Engine/Desktop with the Compose plugin.

```bash
docker compose up -d
python -m src.cli run --repo https://github.com/pamelafox/simple-flask-api-container.git --ref main --version 1.0.0
python -m src.cli serve
```

Open http://127.0.0.1:8080 for run history and http://127.0.0.1:8080/downloads for the artifact index. The individual report shows stage timing, lint findings, test counts, image tags/digests/size, environment versions, and artifact checksum/download link.

To run a different branch or commit, change `--ref`. `--repo` is an input; repository names/branches are not hardcoded. To list runs in a terminal use `python -m src.cli history`.

## Pipeline policy

- **Lint is non-blocking by default** (`--lint-policy warn`). Findings and the Ruff error count are recorded, then the pipeline continues. Use `--lint-policy block` to stop on lint errors.
- **Tests are a hard gate.** Any non-zero test exit stops build/package/publish. The report marks later stages skipped; no image is pushed and no downloadable artifact is created.
- **Build is also a hard gate.** A build failure prevents packaging and publication.
- Image tags include the full commit SHA (`sha-<full-sha>`) and a version+commit tag (`v<version>-<sha12>`); no `latest` tag is used.
- The registry uses commit-derived immutable tags. If a tag already exists, the pipeline reuses its existing manifest rather than overwriting it. Artifact filenames include a unique run ID so a rerun does not overwrite an earlier download.

## Supported project conventions

Python projects are detected by Python files/`pyproject.toml`; Ruff and pytest are provisioned in a per-run virtual environment, and `requirements-dev.txt` or `requirements.txt` is installed when present. Go projects use `go vet`, `go test`, and `go build`. Node projects use npm install/ci, the optional `lint` script, the required `test` script, and the optional `build` script. A Dockerfile at the repository root or `src/Dockerfile` is preferred. A basic generated Dockerfile is used as a fallback for Python/Go/Node projects without one.

## Failure handling and limitations

- A bad URL/ref fails checkout and is recorded in a report where possible.
- A failed test never reaches publish. A failed package/build never reaches publish.
- A registry outage is recorded as a publish failure; the run report remains available locally.
- Concurrent runs have unique run IDs and isolated workspaces. Each build uses a run-specific temporary Docker tag; a cross-process file lock serializes registry tag inspection/pushes. Commit-derived tags are treated as immutable and existing tags are not pushed over.
- This is an assessment-scale local runner, not a hardened multi-tenant CI service. Do not expose the dashboard or unauthenticated registry to the public internet. There is no distributed queue, authentication, retention policy, resource quota, or container sandbox for build/test commands. Treat repositories as untrusted code and run only in an isolated machine/VM.
- Registry digests are collected from the Docker Registry HTTP API. If a registry/proxy does not expose `Docker-Content-Digest`, the report records that the digest was unavailable.

## Failure-path demo

Fork `pamelafox/simple-flask-api-container` to your GitHub account. In the fork, create `broken-tests` with one test assertion changed to an incorrect expected value, and `lint-issues` with deliberate Ruff violations (for example an unused import and an unused variable). Then run:

```bash
python -m src.cli run --repo https://github.com/<YOUR_USER>/simple-flask-api-container.git --ref lint-issues
python -m src.cli run --repo https://github.com/<YOUR_USER>/simple-flask-api-container.git --ref broken-tests
```

Expected: lint findings are reported but do not block under the default `warn` policy; the broken test run stops before build/package/publish. Keep the upstream run as the successful baseline.

## AI usage

See [AI_LOG.md](AI_LOG.md). Review every pipeline command before running this against repositories you do not trust.
