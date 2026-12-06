# ADR 0001: This repo is the integration point for outside AI tools

- **Date:** 2026-11-22 (America/Chicago)
- **Status:** Proposed (becomes Accepted when the pull request that adds this record is merged)
- **Deciders:** Stacey (2026-11-22: "yes, start with meccanoid-brain"), with the Grok Bot assistant as lead and gatekeeper

## Context

Stacey plans to offload technical architecture to ChatGPT and coding to Codex. Those tools must not get secrets or production access, and they must not merge or deploy on their own. The agreed model is that this GitHub repository is the integration point: design lives in documents, code lands on branches and pull requests, and the Grok Bot assistant reviews, gates merges and deploys, and keeps status.

## Decision

- This private repo, `stacey-barnett/meccanoid-brain-public`, is the integration point.
- ChatGPT designs in [ARCHITECTURE.md](../../ARCHITECTURE.md) and in decision records under `docs/decisions/`. Proposed design changes are pull requests that edit those files.
- Codex works only on branches, against scoped tickets (see the [Codex ticket template](../../.github/ISSUE_TEMPLATE/codex-ticket.md)), and opens pull requests. It does not invent architecture, and it does not push to `main`.
- Nothing merges without passing tests and a review against `ARCHITECTURE.md` and the relevant decision records. Merges happen on Stacey's yes, or under the existing [AGENTS.md](../../AGENTS.md) rules (the Grok Bot assistant's standing permission covers only small, scoped, noncritical changes; safety-critical or motion-affecting changes still need Stacey's explicit per-change approval).
- Outside tools never get secrets, tokens, SSH, Home Assistant, or production access.
- Deploys go only through the Grok Bot assistant's deploy, test, and status scripts (`scripts/win/deploy.ps1`, `test.ps1`, `status.ps1`, and the Mac equivalents), run by the Grok Bot assistant. Dry-run first.
- The Grok Bot assistant reviews work, gates merges and deploys, and keeps status.

These points do not weaken any existing safety, secrets, motion-test, or deploy rule in `AGENTS.md`.

## Consequences

- ChatGPT, Codex, the Grok Bot assistant, and Stacey share one picture of the system and one path for changes.
- Design discussion happens in pull requests on this repo, not only in a private chat that the others cannot see.
- Codex tickets must name the architecture section or decision they implement, the files in scope, and whether the work is safety-critical.
- Work that needs a device, a secret, a deploy, or a physical motion test still waits for the existing approvals.

## Alternatives considered

- Coordinating only through chat, without a repo-owned architecture doc. Rejected: the chats are not shared, and the running system would drift from the plan.
- Giving ChatGPT or Codex deploy or SSH access. Rejected: outside tools never get secrets or production access.

## Follow-up

- After this pull request merges, set this record's Status to Accepted if that was not done in the same merge.
- Confirm the open TBDs listed at the bottom of `ARCHITECTURE.md` (Pi rail voltage, the `bb8` unit, stale heartbeat-interval wording in older docs).

## Links

- Architecture: [ARCHITECTURE.md](../../ARCHITECTURE.md)
- Agent rules: [AGENTS.md](../../AGENTS.md)
- Codex ticket template: [codex-ticket.md](../../.github/ISSUE_TEMPLATE/codex-ticket.md)
- Pull request checklist: [pull_request_template.md](../../.github/pull_request_template.md)
