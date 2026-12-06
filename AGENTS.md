# Meccanoid G15 — Shared Agent Instructions

This file is the working agreement for coding agents and AI reviewers contributing to the `stacey-barnett/meccanoid-brain-public` repository (a public snapshot of a private hobby repo). Read it alongside `README.md`, `CONTRIBUTING.md`, `SECURITY.md`, relevant device docs, and the code for the task. If instructions conflict, preserve physical safety, then obtain the owner's decision.

## Ownership and collaboration

- **Owner:** Stacey approves architecture tradeoffs, scope changes, and physical robot testing. He has given the Grok Bot assistant a standing rule for narrowly scoped noncritical merge/deploy operations, but **each physical motion test requires Stacey's explicit authorization** (below).
- **The Grok Bot assistant:** Primary developer and integrator; maintains repository documentation and coordinates the overall implementation and deployment. **Standing merge/deploy rule:** the Grok Bot assistant may merge and deploy *small, scoped, noncritical* changes without asking each time. Examples: documentation, isolated tests, and previously approved non-motion features that do not change safety or motor behavior. Follow the meccanoid-change workflow: one small change at a time; `scripts\win\deploy.ps1 --dry-run` first from my-windows-pc, then real deploy; timestamped target backups (for example `file.bak-YYYYMMDD-HHMM-<sha>`); health checks; then report results and rollback steps to Stacey. **This standing rule does not authorize physical motion tests** and does not authorize safety-critical or motion-affecting changes (defined below).
- **Codex:** Secondary developer for specifically assigned, bounded implementations, tests, model experiments, diagnostics, and troubleshooting. Do not assume ownership of unrelated work. Stacey grants standing permission for the Mac and Pi read-only diagnostics below. Keep the approve-each-change rule: no merge, deploy, restart, HA change, or push to `main` without Stacey's explicit approval.
- **ChatGPT:** Independent architect/researcher and reviewer; may specify tasks and review branches/PRs, but its recommendations are not deployment approval. Same approve-each-change rule as Codex: no merge, deploy, restart, HA change, or push to `main` without Stacey's explicit approval.
- **GitHub:** Source of truth for tracked code and documentation. Prefer a branch and pull request for nontrivial changes. A GitHub Issue is not required for every change; Codex work starts from a scoped ticket (see Working with outside AI tools).
- Coordinate through the branch/PR description and concise handoff notes. Do not presume that the Grok Bot assistant, Codex, and ChatGPT can see each other's private chat sessions.

## Working with outside AI tools

This repo is the integration point. ChatGPT designs; Codex codes; the Grok Bot assistant reviews, gates merges and deploys, and keeps status. Details:

- Current system and design rules: [ARCHITECTURE.md](ARCHITECTURE.md)
- Decision records: [docs/decisions/README.md](docs/decisions/README.md)
- Codex ticket template: [.github/ISSUE_TEMPLATE/codex-ticket.md](.github/ISSUE_TEMPLATE/codex-ticket.md)
- Pull request checklist: [.github/pull_request_template.md](.github/pull_request_template.md)
- The working agreement is [ADR 0001](docs/decisions/0001-repo-as-integration-point.md)

These links do not change the approval, safety, secrets, or deploy rules in this file. ChatGPT and Codex still need Stacey's explicit approval for every merge, deploy, restart, HA change, or push to `main`. Safety-critical and motion-affecting changes still need Stacey's per-change approval. Codex may use existing local access for the Mac and Pi diagnostics below. Never give outside tools credentials, SSH access, Home Assistant access, or production access. Deploys go only through the deploy, test, and status scripts, run by the Grok Bot assistant.

## Read-only diagnostics

- For Meccanoid development, Codex may use existing local or LAN access to the Mac and Pi without per-check approval. This includes capturing frames from the existing camera feeds, reading relevant logs and deployed version markers, checking service health and current state, inspecting configuration, and taking performance measurements that leave production services and robot state untouched.
- Keep raw frames, logs, configuration, and credentials local. Store any needed diagnostic captures outside the deployed runtime and out of Git. Share relevant sanitized findings and measurements. Never print or expose credentials or complete secret-bearing files.
- Production changes still require Stacey's explicit approval, including configuration or service changes, deployments, restarts, and Home Assistant changes. The physical motion authorization below still applies to every test involving robot motion.

## Current project direction

- Goal: a **friendly, aware, autonomous household robot**, with natural conversation, situational awareness, selective memory, appropriate gestures, and occasional humor. Jokes/roasts are supporting features, not the main behavior.
- Current feature priority: **coordinated spontaneous speech -> social/world context -> conversational personality -> selective memory -> expressive behavior -> contextual humor**.
- Keep all AI inference and orchestration on the **primary M5 Pro Mac, 24 GB**, unless Stacey separately authorizes offloading. No hardware purchases or cloud APIs are presumed necessary.
- **Deferred cleanup findings (record, do not implement without a separate task):** some recorded floor-hint intervals exceeded the Pi's freshness threshold. Do not describe this as fixed or tested. Highlight its implications if proposing live autonomous movement. (The earlier STOP-routing finding was fixed in PR #57, 2026-11-20: Home Assistant STOP now posts `/stop` straight to Pi motion-safety.)
- Do not turn a personality/voice assignment into unrelated refactors of STOP, navigation, floor steering, resource distribution, or deployment tooling.

## Architecture and deployment boundaries

- **Pi 5:** On-robot explorer, cameras, voice satellite, and `motion-safety`, which alone owns Nano serial access. Runtime is `~/safety` on `admin@<pi-ip>`, as systemd --user units: `motion-safety` (:8780 HTTP, heartbeat UDP :8781), `meccanoid-explorer`, `meccanoid-cam` (:8770), `meccanoid-cam-floor` (:8771), `meccanoid-gamepad`, `meccanoid-audio-select`, and `bb8`. Env settings live in `~/safety/safety.env` (never commit or print it).
- **Arduino Nano:** Existing servos, wheels, sonar, and firmware protections. Flashing is done from the Pi 3; see `docs/devices/nano.md`.
- **M5 Mac:** `brain_v2`, Ollama/local LLMs, sentry, depth/vision, heartbeat sender, and state publisher.
- **Home Assistant:** Voice pipelines, TTS, dashboard, and related automation.
- **Mac tracked repository:** `~/src/meccanoid-brain`. **Mac deployed runtime:** `~/meccanoid-brain-v2`. Editing or pulling the repository is not a deployment. Do not copy files into the runtime, change launchd units, or restart services unless you are the Grok Bot assistant following the standing deploy rule, or Stacey has explicitly approved the deploy.
- **Legacy v1** on Mac ports 8765/8766 is outside normal managed deployment: do not modify, restart, or remove it without explicit authorization.
- Before assessing a claimed implementation, compare the relevant GitHub/main code and docs against any available deployed-version information; distinguish **documented**, **implemented**, **deployed**, and **physically tested**.
- Follow `docs/howto/deploy-a-change.md` for deployment mechanics. The deploy table is `scripts/deploy_plan.py`. The Grok Bot assistant may run the deploy scripts under the standing rule above; Codex and ChatGPT must not execute them without explicit authorization.

## Non-negotiable physical safety

- `motion-safety` remains the sole Nano serial owner and final authority for every wheel/servo command. LLMs, social coordinators, and speech services must not issue raw Nano commands or bypass motion-safety.
- Preserve normal STOP (`/stop`) and latched ESTOP (`/estop`) as distinct behaviors, plus watchdogs, signed heartbeat, command expirations, operating caps, sonar protections, and any existing safety checks.
- Speech and personality processes are **noncritical observers**: their slow responses, crashes, cancellations, and missing network connections must not block the Pi drive loop or prevent an independent stop.
- **Physical motion testing (all agents, including the Grok Bot assistant):** Request Stacey's explicit permission *before each test or explicitly bounded test session*. Describe the movement, location/setup, maximum duration, and stopping method; do not interpret standing merge/deploy permission or a past approval as approval to move. Stacey **does not have to be physically beside the robot**, but he must decide that he is sufficiently nearby and available before granting permission. No permission or uncertain permission means **no movement**. Once authorized, use a 30 s maximum for each movement test, issue STOP afterward, report the result, and stop if a safety issue occurs. Start with offline/dry-run tests; prefer wheels-up before an approved floor test. Do not clear ESTOP or drive unasked. Explicit commands Stacey himself gives using HA/voice/buttons are separate from agent-initiated tests and do not require a redundant approval prompt.
- **Changes outside the Grok Bot assistant's standing merge/deploy permission:** Anything touching STOP/ESTOP, heartbeat, watchdogs, Nano firmware, motor/servo control, motion-safety, navigation and steering behavior, floor/obstacle avoidance, power protections, or HA actions that affect movement or safety. Such changes require Stacey's explicit per-change approval before merging or deploying, even if the patch is small. A noncritical deployment does not imply permission to physically exercise hardware.
- Shutdown/reboot of robot hosts always requires Stacey's explicit approval. Never intentionally interrupt safety services except under a separately approved maintenance/test plan.
- Never claim a movement or gesture succeeded based only on an AI request; use verified robot state/acknowledgment where available.
- A user request to defer a safety cleanup does **not** make unattended operation safe. Document any material risk rather than silently changing safety code.

## Safe development workflow

1. **Inspect first:** `git status -sb`, recent commits, relevant tests and documentation. `git fetch origin` is okay for checking; don't overwrite dirty local work. Confirm whether the checkout is up to date before coding.
2. **Scope:** State what you will and won't change. If asked for an evaluation, remain read-only. The standing diagnostic permission covers the measurements and local captures above. Installations, other benchmarks, or unrelated artifacts need separate authorization.
3. **Branch:** For approved implementation, use a descriptive feature branch from an up-to-date `origin/main`; do not develop directly on `main`. Never force-push, hard-reset, or discard someone else's work.
4. **Build incrementally:** Prefer isolated Python modules and dependency injection, mocks, recorded-event replay, and offline tests over large rewrites. Reuse the current HTTP interfaces and voice stack where practical.
5. **Validate:** Run targeted unit tests and existing safe dry-run tests where applicable; explicitly state which tests were run and which were not. **Every agent, including the Grok Bot assistant, must obtain Stacey's explicit approval before any physical motion test** and comply with the 30 s limit and STOP requirement above.
6. **Hand off:** Commit only scoped files on the feature branch; prepare a PR for the Grok Bot assistant or owner review. Codex and ChatGPT must not merge, deploy, restart services, change HA configuration, or push to `main` without explicit approval. The Grok Bot assistant may merge/deploy **only noncritical scoped changes** under its standing rule; escalate safety-critical or motion-affecting changes for explicit per-change approval. Always distinguish deployment approval from separate physical-test authorization.
7. **Document:** For substantive implementation changes, update `CHANGELOG.md` and the relevant `docs/devices/*.md` or how-to page as required by `CONTRIBUTING.md`; note rollout/rollback considerations.
8. If a task conflicts with the latest main branch, stop and report the conflict rather than silently reconciling it.

## Voice, social behavior, and AI-specific guidance

- First candidate implementation is a **Speech Director** coordinating unsolicited speech from Pi Explore, Mac Sentry/vision quips, and other producers. Human conversation must outrank optional chatter. Existing HA Assist owns its own replies until integration is intentionally designed.
- Design speech requests with priority, creation time, expiry, source/event ID, cancellation eligibility, and optional voice metadata. Drop stale or redundant lines rather than playing delayed narration.
- Distinguish observation from inference; attach confidence, freshness, and provenance to robot/world context. Do not hallucinate people, objects, successful actions, or memory.
- Keep speech production asynchronous relative to driving and health checks. Test HA/TTS failure, playback-state uncertainty, overlapping producers, late model responses, mode transitions, and user interruptions.
- Keep personality friendly and curious by default; jokes/roasts are opt-in or occasional. Support quiet periods, repetition controls, and deliberate speaking frequency.
- Prefer existing local models and Kokoro until a separate benchmark justifies a replacement. Explore new TTS voices/models in an isolated environment; **no downloads or package installation without approval**, and never alter running voice services for an experiment.
- If implementing memory, default to minimal intentional retention. Provide inspect/correct/delete controls and do not silently store household audio or camera frames.

## Secrets and private material

Follow `SECURITY.md`. Never commit or print passwords, tokens, Wi-Fi credentials, `.env` files, face images/embeddings, household camera snapshots, speech recordings, model weights, logs, or backups. Treat privacy-sensitive test artifacts as local and git-ignored. Do not send private sensor/media data to cloud APIs without explicit authorization.

## Required handoff format

For every implementation or diagnostic deliverable, provide:
- **Scope and status:** proposed / implemented locally / committed branch / deployed / physically tested.
- **Files changed and why**, plus branch/commit/PR identifiers.
- **Tests and results**, and measurements with conditions where performance is claimed.
- **Risk and safety impact**, including dependencies on Mac, Pi, Home Assistant, or network.
- **Next steps by authority:** identify what the Grok Bot assistant may complete under the standing noncritical merge/deploy rule; what needs Stacey's explicit per-change approval; and what requires a separate authorized physical test. Include rollback instructions for deployable changes.

If uncertain, prefer the smaller, reversible change and make the assumption visible.
