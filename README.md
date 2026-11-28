<div align="center">

# Mini CI/CD Platform

### A lightweight, self-hosted CI pipeline — from Git commit to a locally published container image.

<p>
  <a href="https://github.com/Sxxrya666/mini-ci-cd-platform">
    <img src="https://img.shields.io/badge/Repository-mini--ci--cd--platform-181717?style=for-the-badge&logo=github" alt="GitHub repository">
  </a>
  <img src="https://img.shields.io/badge/Python-3.10+-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/Docker-Compose-2496ED?style=for-the-badge&logo=docker&logoColor=white" alt="Docker Compose">
  <img src="https://img.shields.io/badge/CI%2FCD-Self--hosted-0A7B5E?style=for-the-badge" alt="Self-hosted CI/CD">
</p>

<p>
  <strong>Clone.</strong> <strong>Validate.</strong> <strong>Build.</strong> <strong>Package.</strong> <strong>Publish.</strong>
</p>

<p>
  A compact CI/CD orchestrator that accepts a public Git repository and ref, runs a policy-driven build pipeline, publishes commit-addressed images to a local Docker Registry, and keeps an auditable history of every run.
</p>

</div>

---

## The idea

CI/CD should be understandable, reproducible, and inspectable.

**Mini CI/CD Platform** is a small self-hosted pipeline runner written in Python. Give it a public Git repository, a branch/tag/commit, and a version. It checks out the exact source revision, detects the project ecosystem, runs the appropriate quality and build commands, packages the source, publishes a Docker image to a local registry, and produces HTML/JSON reports.

It does not depend on a hosted CI provider. The orchestration runs locally; Git, language toolchains, and Docker are invoked as external processes.

> **The core guarantee:** a failed test or build does not get published as a successful artifact.

## At a glance

| Capability | What it does |
|---|---|
| Source checkout | Clones a public Git repository/ref and records commit metadata |
| Project detection | Supports Python, Go, and Node.js conventions |
| Quality checks | Runs ecosystem-appropriate lint/static checks |
| Test gate | Stops downstream stages when tests fail |
| Build | Runs the detected ecosystem's build step |
| Image publishing | Builds and pushes to a local Docker Registry |
| Source artifact | Creates a `tar.gz` archive and SHA-256 checksum |
| Run reporting | Persists JSON and HTML reports with stage details |
| Run history | Lists previous executions from the CLI |
| Local dashboard | Serves run history and artifact downloads on port `8080` |

---

## Architecture

### 1. System context

The platform has three main boundaries: the command-line orchestrator, external build/publishing tools, and persistent local outputs.

```mermaid
flowchart LR
    U["Developer"] --> CLI["Python CLI<br/>src.cli"]
    CLI -->|"clone repository / ref"| GIT["Git remote"]
    CLI --> WS["Isolated run workspace"]
    WS --> PIPE["Pipeline stages"]
    PIPE --> TOOLS["Git + language toolchains"]
    PIPE --> DOCKER["Docker Engine"]
    DOCKER --> REG["Local Docker Registry<br/>registry:2"]
    PIPE --> REPORTS[("data/reports<br/>JSON + HTML")]
    PIPE --> ART[("data/artifacts<br/>tar.gz + SHA-256")]
    CLI --> HIST["Run history"]
    REPORTS --> WEB["Local dashboard / download server<br/>:8080"]
    ART --> WEB
    HIST --> WEB
    WEB --> BROWSER["Developer's browser"]

    classDef actor fill:#172554,stroke:#60a5fa,color:#eff6ff
    classDef core fill:#052e2b,stroke:#2dd4bf,color:#ecfdf5
    classDef infra fill:#27272a,stroke:#a1a1aa,color:#fafafa
    classDef store fill:#3b1d0a,stroke:#fb923c,color:#fff7ed
    class U,BROWSER actor
    class CLI,PIPE,WS,WEB core
    class GIT,TOOLS,DOCKER,REG infra
    class REPORTS,ART,HIST store
```

### 2. Pipeline execution

The pipeline is ordered. Lint can warn or block according to policy; tests and builds are hard gates. Packaging and publication happen only after the required validation/build steps succeed.

```mermaid
flowchart TD
    A(["Run requested"]) --> B["Validate repository URL and ref"]
    B --> C["Clone / checkout source"]
    C --> D["Capture commit SHA, author and message"]
    D --> E["Detect project ecosystem"]
    E --> F["Lint"]
    F --> G{"Lint policy"}
    G -->|"warn"| H["Record findings and continue"]
    G -->|"block + errors"| X1["Mark run failed"]
    G -->|"block + clean"| H
    H --> I["Test suite"]
    I --> J{"Tests pass?"}
    J -->|"No"| X2["Stop: downstream stages skipped"]
    J -->|"Yes"| K["Build"]
    K --> L{"Build succeeds?"}
    L -->|"No"| X3["Stop: package/publish skipped"]
    L -->|"Yes"| M["Package source + SHA-256"]
    M --> N["Build container image"]
    N --> O["Publish immutable tags"]
    O --> P["Persist JSON + HTML report"]
    P --> Q(["Run complete"])

    X1 --> R["Persist failure report"]
    X2 --> R
    X3 --> R
    R --> S(["Run failed"])

    classDef gate fill:#422006,stroke:#f59e0b,color:#fff7ed
    classDef fail fill:#450a0a,stroke:#f87171,color:#fee2e2
    classDef success fill:#052e2b,stroke:#2dd4bf,color:#ecfdf5
    class G,J,L gate
    class X1,X2,X3,R,S fail
    class P,Q success
```

### 3. What happens during a run

```mermaid
sequenceDiagram
    autonumber
    actor Dev as Developer
    participant CLI as Python CLI
    participant Git as Git
    participant Runner as Pipeline runner
    participant Docker as Docker Engine
    participant Registry as Local Registry
    participant Store as Local data/
    participant Server as Dashboard server

    Dev->>CLI: run --repo URL --ref REF --version VERSION
    CLI->>Git: Clone and checkout requested ref
    Git-->>CLI: Commit SHA + metadata
    CLI->>Runner: Execute stages in order
    Runner->>Runner: Detect ecosystem and prepare tools
    Runner->>Runner: Lint according to policy
    Runner->>Runner: Run tests

    alt Tests fail
        Runner->>Store: Save failure report; mark later stages skipped
    else Tests pass
        Runner->>Runner: Build project
        alt Build succeeds
            Runner->>Store: Write source archive + SHA-256
            Runner->>Docker: Build image with run-specific tag
            Docker->>Registry: Push commit-derived image tags
            Registry-->>Docker: Manifest / digest response
            Runner->>Store: Save report and artifact metadata
        else Build fails
            Runner->>Store: Save failure report; skip package and publish
        end
    end

    Dev->>CLI: serve
    CLI->>Server: Start local HTTP server
    Dev->>Server: Open localhost:8080
    Server->>Store: Read reports and artifacts
    Store-->>Server: Run history / download index
    Server-->>Dev: Dashboard and artifact links
```

### 4. Data and artifact lifecycle

```mermaid
flowchart TB
    subgraph INPUT["Input"]
      REPO["Public Git repository"]
      REF["Branch / tag / commit"]
      VER["Requested version"]
    end

    subgraph EXEC["Per-run execution"]
      ID["Unique run ID"]
      CHECKOUT["Checked-out source"]
      LOGS["Run logs"]
      META["Commit + environment metadata"]
    end

    subgraph OUTPUT["Persistent local state: data/"]
      REPORT["reports/<run>.json"]
      HTML["reports/<run>.html"]
      TAR["artifacts/<run>.tar.gz"]
      HASH["SHA-256 checksum"]
    end

    subgraph CONTAINER["Container distribution"]
      IMAGE["Built image"]
      TAG1["sha-<full-sha>"]
      TAG2["v<version>-<sha12>"]
      MANIFEST["Registry manifest / digest"]
    end

    REPO --> CHECKOUT
    REF --> CHECKOUT
    VER --> ID
    ID --> CHECKOUT
    CHECKOUT --> LOGS
    CHECKOUT --> META
    CHECKOUT --> TAR
    TAR --> HASH
    CHECKOUT --> IMAGE
    IMAGE --> TAG1
    IMAGE --> TAG2
    TAG1 --> MANIFEST
    TAG2 --> MANIFEST
    LOGS --> REPORT
    META --> REPORT
    HASH --> REPORT
    MANIFEST --> REPORT
    REPORT --> HTML
```

---

## Pipeline policy: correctness before publication

The runner deliberately treats each stage differently.

| Stage | Default behavior | Failure behavior |
|---|---|---|
| Checkout | Required | Run fails; error is reported where possible |
| Lint | `warn` | Findings are recorded; pipeline continues |
| Lint (`block`) | Configurable | Lint errors stop the run |
| Tests | Required hard gate | Build, package, and publish are skipped |
| Build | Required hard gate | Package and publish are skipped |
| Package | Runs after successful build | Publish does not proceed if packaging fails |
| Publish | Runs after successful validation/build/package | Publish failure is recorded; local report remains |

### Immutable image identity

A rerun should not silently replace an image that already represents a source revision. Image tags therefore derive from the checked-out commit:

- `sha-<full-sha>` — full commit-addressed tag.
- `v<version>-<sha12>` — version plus abbreviated commit tag.

There is no moving `latest` tag. If a commit-derived tag already exists, the runner reuses its existing manifest instead of overwriting it. Source archive filenames include a unique run ID, so reruns do not overwrite previous downloads.

---

## Supported project conventions

The runner detects common project layouts and provisions/runs the corresponding toolchain conventions.

| Ecosystem | Quality checks | Tests | Build |
|---|---|---|---|
| Python | Ruff | pytest | Project build convention |
| Go | `go vet` | `go test` | `go build` |
| Node.js | Optional npm `lint` script | Required npm `test` script | Optional npm `build` script |

**Python**
- Detected from Python files and/or `pyproject.toml`.
- Ruff and pytest are provisioned in a per-run virtual environment.
- `requirements-dev.txt` or `requirements.txt` is installed when present.
- JUnit XML is used for structured pytest test accounting.

**Go**
- Uses the standard `go vet`, `go test`, and `go build` workflow.

**Node.js**
- Uses `npm install` / `npm ci` conventions.
- Runs `lint` when the script exists.
- Expects a `test` script.
- Runs `build` when the script exists.
- npm test-count parsing is best-effort.

**Dockerfile selection**
- A root-level `Dockerfile` or `src/Dockerfile` is preferred.
- A basic generated Dockerfile is used as a fallback for supported Python, Go, and Node.js projects without one.

---

## Getting started

### Prerequisites

- Python **3.10+**
- Git
- Docker Engine or Docker Desktop
- Docker Compose plugin

### 1. Start the local registry

From the repository root:

```bash
docker compose up -d
```

### 2. Run a pipeline

```bash
python -m src.cli run \
  --repo https://github.com/pamelafox/simple-flask-api-container.git \
  --ref main \
  --version 1.0.0
```

The repository and ref are runtime inputs; they are not hardcoded to the demonstration project.

### 3. Start the dashboard

```bash
python -m src.cli serve
```

Open:

| Endpoint | Purpose |
|---|---|
| `http://127.0.0.1:8080` | Run history / dashboard |
| `http://127.0.0.1:8080/downloads` | Artifact index and downloads |

### Useful CLI commands

```bash
# Execute a pipeline
python -m src.cli run --repo <PUBLIC_GIT_URL> --ref <BRANCH_OR_TAG> --version <VERSION>

# List previous runs
python -m src.cli history

# Serve local reports and downloads
python -m src.cli serve
```

Lint policy can be selected at run time:

```bash
# Record lint findings and continue (default)
python -m src.cli run --repo <URL> --ref main --version 1.0.0 --lint-policy warn

# Treat lint errors as a pipeline failure
python -m src.cli run --repo <URL> --ref main --version 1.0.0 --lint-policy block
```

---

## Repository layout

```text
mini-ci-cd-platform/
├── src/                    # Python CLI and pipeline implementation
├── tests/                  # Automated tests
├── sample-reports/         # Example generated reports
├── docker-compose.yml      # Local service orchestration (registry)
├── AI_LOG.md               # AI usage, design corrections and limitations
└── README.md
```

Runtime state is persisted beneath `data/`:

```text
data/
├── runs/                   # Per-run workspaces, checkout and logs
├── reports/                # JSON and HTML run reports
└── artifacts/              # Downloadable source archives and checksums
```

The registry stores image layers in its named Docker volume. The exact runtime files created beneath `data/` are managed by the runner.

---

## Reports and observability

Each run produces a report intended to make the pipeline inspectable rather than opaque. Depending on the stage and available tool output, reports include:

- Stage status and execution timing.
- Lint findings and error counts.
- Test counts and structured test results where available.
- Image tags, registry digest (when exposed by the registry), and image size.
- Toolchain/environment versions.
- Artifact download location and SHA-256 checksum.
- Failure details and stages skipped after a hard-gate failure.

Both JSON and HTML reports are persisted locally. A registry/proxy that does not expose `Docker-Content-Digest` may result in a report where the digest is marked unavailable.

---

## Failure-path demonstration

The project includes a reproducible way to demonstrate the difference between a warning and a hard gate.

1. Fork [`pamelafox/simple-flask-api-container`](https://github.com/pamelafox/simple-flask-api-container).
2. Create a `lint-issues` branch with deliberate Ruff violations, such as an unused import or variable.
3. Create a `broken-tests` branch with a test assertion changed to an incorrect expected value.
4. Run both branches:

```bash
python -m src.cli run \
  --repo https://github.com/<YOUR_USER>/simple-flask-api-container.git \
  --ref lint-issues \
  --version 1.0.0

python -m src.cli run \
  --repo https://github.com/<YOUR_USER>/simple-flask-api-container.git \
  --ref broken-tests \
  --version 1.0.0
```

**Expected behavior**

| Scenario | Expected result |
|---|---|
| Upstream baseline | Pipeline completes and publishes |
| Lint violations under `warn` | Findings appear in report; pipeline continues |
| Broken tests | Pipeline stops before build, package, and publish |

This makes the pipeline's policy visible: lint is configurable, tests are not optional.

---

## Reliability and concurrency

The runner accounts for several operational edge cases:

- Unique run IDs and isolated workspaces prevent concurrent runs from sharing the same working directory.
- Each build uses a run-specific temporary Docker tag.
- A cross-process file lock serializes registry tag inspection and pushes.
- Commit-derived tags are treated as immutable; an existing tag is reused rather than overwritten.
- Unique artifact names prevent a rerun from replacing an earlier download.
- Registry publication errors are recorded without discarding the local run report.

---

## Security model and limitations

This is an **assessment-scale, local CI runner**, not a hardened multi-tenant CI service.

The runner validates repository inputs and invokes external commands using argument arrays rather than constructing shell command strings. That reduces shell-injection risk, but it does **not** make arbitrary build scripts safe.

Build and test commands execute code from the checked-out repository. Treat external repositories as untrusted.

**Do not expose the dashboard or unauthenticated registry to the public internet. Run untrusted builds only inside an isolated machine or VM.**

Current limitations:

- No dashboard authentication or authorization.
- No multi-tenant isolation.
- No distributed job queue.
- No build/test container sandbox.
- No resource quotas.
- No artifact/report retention policy.
- npm test-count parsing is best-effort.
- Registry digest reporting depends on the registry/proxy exposing `Docker-Content-Digest`.

These are explicit scope boundaries, not production-security guarantees.

---

## Design decisions worth noticing

| Decision | Why it matters |
|---|---|
| Tests are a hard gate | Broken code cannot proceed to image publication |
| Lint policy is explicit | Teams can choose warning-only or blocking behavior |
| Commit-derived tags | Image identity maps back to exact source |
| No `latest` tag | Avoids a mutable pointer hiding which source was published |
| Existing immutable tags are reused | Reruns do not silently overwrite a published commit |
| Run-specific artifact names | Previous run outputs remain addressable |
| JUnit XML for pytest | Structured results are more reliable than parsing console text |
| `shell=False` subprocess invocation | Avoids interpolating untrusted input into shell commands |
| Local reports survive publish failure | Debugging evidence remains available even when the registry is down |

---

## Roadmap directions

The following are potential extensions, not claims about current functionality:

- Sandboxed build execution with per-run resource limits.
- Authentication and authorization for the dashboard and registry.
- Retention and cleanup policies for workspaces, reports, and artifacts.
- A persistent job queue and worker model.
- More granular build caching and dependency caching.
- Stronger ecosystem-specific test-result normalization.
- Signed artifacts and software supply-chain attestations.

---

## Contributing

Contributions should preserve the pipeline's most important invariant:

> A failed required validation or build stage must never reach publication.

When proposing a change:
1. Explain the behavior and failure modes it affects.
2. Add or update tests for both successful and failing paths.
3. Keep run outputs isolated and reproducible.
4. Document new CLI options, policies, and limitations.
5. Avoid weakening immutable image-tag behavior.

---

## Project notes

The repository includes [`AI_LOG.md`](./AI_LOG.md), documenting AI-assisted implementation prompts, mistakes corrected during development, and remaining limitations. It is useful context for understanding why the pipeline uses explicit lint/test policies, immutable image tags, structured pytest output, and safe subprocess invocation.

---

<div align="center">

**Mini CI/CD Platform**

*Small enough to understand. Structured enough to inspect. Practical enough to run locally.*

[Repository](https://github.com/Sxxrya666/mini-ci-cd-platform) · [Issues](https://github.com/Sxxrya666/mini-ci-cd-platform/issues)

</div>

