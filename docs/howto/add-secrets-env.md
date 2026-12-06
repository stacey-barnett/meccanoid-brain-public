# Add secrets and env settings
Secrets **never** go in git, chat or cloud drives. `.gitignore` blocks `*.env`, except `.env.example`.

1. See which names a file needs in [`.env.example`](../../.env.example) (names only).
2. On the device, edit the env file directly, e.g. Mac `~/meccanoid-brain-v2/brain.env`, `hb.env`, `ha_pub.env`, or Pi `~/safety/secrets.env` and `~/safety/safety.env`.
3. Lock it down: `chmod 600 <file>`. `scripts/mac/test.sh` warns if a Mac env file isn't 600.
4. [Restart the service](restart-a-service.md) that reads it.
5. When adding a **new** variable, add the empty name to `.env.example` and commit that.

Rotate a token by changing it in both places that share it (e.g. `HEARTBEAT_KEY` on the Mac and the heartbeat key on the Pi), then restart both.
