# AI_LOG.md

## Key prompts used
1. "Design a minimal self-hosted CI orchestrator that accepts a public Git URL and branch/commit, records commit metadata, and executes ordered stages."
2. "Implement Python/Go/Node project detection with lint, test, and build stages and accurate fail-fast behaviour."
3. "Add Docker Registry publishing with commit/version tags, a downloadable source artifact, SHA-256, and run-specific filenames."
4. "Generate JSON/HTML reports with timings, lint/test summaries, environment versions, artifact links, and persistent history."

## AI mistakes / design corrections
1. **Overly broad publishing behaviour:** a naive implementation would push `latest` or overwrite tags on reruns. Corrected by using commit-derived tags (`sha-<full-sha>` and `v<version>-<sha12>`) and reusing an already-present manifest instead of pushing over it. Tarball names include the unique run ID.
2. **Unsafe shell execution:** an early approach could have constructed a shell command from a user-provided Git URL/ref. Corrected by validating the URL and invoking all external commands as argument arrays with `shell=False` (the default for `subprocess.run`).
3. **Incorrect failure semantics:** treating lint and tests identically would either make lint findings block unnecessarily or allow failed tests to publish. Corrected with an explicit `warn|block` lint policy and an unconditional test hard gate; build/package/publish are skipped after test failure.
4. **Misleading test summaries:** parsing human-readable pytest output is brittle. Corrected by asking pytest to emit JUnit XML and deriving counts from structured results.

## Remaining limitations
- No authentication/authorization, multi-tenant isolation, job queue, retention controls, or build sandbox. Only run untrusted code inside an isolated VM.
- npm test count parsing is best-effort; Python's JUnit XML accounting is the most complete path in this time-boxed implementation.
