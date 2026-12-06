# Security
- **Never commit:** passwords, tokens, API keys, the Wi-Fi password, `.env` files, face images or encodings, camera snapshots, model weights, logs or backups. `.gitignore` blocks the common ones. A secret scan runs before every push.
- Secrets live only in mode-600 env files on each device ([how-to](docs/howto/add-secrets-env.md)).
- Face data stays on the Mac.
- Nothing is exposed to the internet. :8790 and :8770 are LAN only and must never be port-forwarded.
- **Report an issue:** tell Stacey directly (not in a public place). If a secret was committed, **rotate it first**, then remove it from history.
