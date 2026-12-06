# Decision records

A decision record (often called an ADR) is a short note that captures a design choice and why we made it. We keep them so ChatGPT, Codex, the Grok Bot assistant, and Stacey can all see the same history.

Read these alongside [ARCHITECTURE.md](../../ARCHITECTURE.md). A design change that alters the system shape should update that file in the same pull request as the new record.

## How to add one

1. Copy [0000-template.md](0000-template.md) to a new file named `NNNN-short-title.md`. Use the next free number, with four digits (`0002`, `0003`, …).
2. Fill in every section. Write in plain language.
3. Set **Status** to `Proposed`.
4. Open a pull request that includes the new record and, when the decision changes the system shape, the matching edits to `ARCHITECTURE.md`.
5. After the pull request is reviewed and merged, set Status to `Accepted`. That change can be in the same pull request once the decision is agreed, or in a tiny follow-up.
6. If a later decision replaces this one, set Status to `Superseded`, leave the old file in place, and link to the new record.

Do not delete old records. Do not put passwords, tokens, keys, or other secrets in these files.

## Status

| Status | Meaning |
|---|---|
| Proposed | Written for review. Not the agreed plan yet. |
| Accepted | Agreed and in effect. |
| Superseded | Replaced by a later record. Keep the old file and link to the new one. |

## Index

| Number | Title | Status |
|---|---|---|
| [0001](0001-repo-as-integration-point.md) | This repo is the integration point for outside AI tools | Proposed |
| [0002](0002-social-core-shadow-mode.md) | Social Core read-only shadow observation ([Grok Bot review, R1–R10 resolved](0002-social-core-shadow-mode-review.md)) | Accepted |
| [0003](0003-sentry-arrival-greetings.md) | Opt-in Sentry arrival greetings | Accepted |
| [0004](0004-interaction-director.md) | Live Interaction Director | Accepted |
| [0005](0005-cognitive-core-v1.md) | Cognitive Core v1 | Accepted |
| [0006](0006-estop-recovery-policy.md) | ESTOP recovery policy | Proposed |
