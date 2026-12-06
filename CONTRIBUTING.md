# Contributing
1. Pull first, then use a branch and PR for anything non-trivial ([git basics](docs/howto/git-basics.md)).
2. Don't weaken safety: STOP, heartbeat, sonar, caps, motion-safety final authority.
3. No secrets, face data, models, logs or backups in commits ([SECURITY](SECURITY.md)).
4. Run dry tests before deploying. **Physical motion tests require Stacey's explicit approval for each test or bounded session**, including tests run by the Grok Bot assistant. Stacey may approve when nearby and available without being physically beside the robot. Cap each movement test at 30 s and STOP afterward. Standing merge/deploy permission does not authorize movement; see [AGENTS.md](AGENTS.md).
5. Update `CHANGELOG.md` and the matching `docs/devices/*.md` page.
6. Don't touch v1 (ports 8765/8766).
7. The Grok Bot assistant's standing merge/deploy permission covers small noncritical changes only. Safety-critical or motion-affecting changes require Stacey's explicit per-change approval; see [AGENTS.md](AGENTS.md).
8. For work with ChatGPT or Codex, start from a scoped ticket and follow [ARCHITECTURE.md](ARCHITECTURE.md), the [decision records](docs/decisions/README.md), and the [pull request checklist](.github/pull_request_template.md). See [AGENTS.md](AGENTS.md#working-with-outside-ai-tools).
