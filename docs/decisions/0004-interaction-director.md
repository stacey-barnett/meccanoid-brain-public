# ADR 0004 — Live Interaction Director

- **Status** — Accepted (2026-11-24, Stacey; PR #75 merged as `b7863a8`)
- **Deciders** — Stacey, with the Grok Bot assistant reviewing

The Interaction Director owns admission of unsolicited Sentry greetings, jokes, Roast lines, vision quips, and Pi Explore commentary. The Mac Brain's existing HTTP service hosts one arbiter. Sentry submits over loopback and Explore submits from its existing arm worker. The endpoint uses a dedicated shared speech credential. Only Explore commentary is accepted from the LAN. Home Assistant Assist continues to produce its own replies.

The arbiter drops overlapping, stale, duplicate, or currently unsuitable requests. It checks the configured HA player and Assist satellite and requires both to indicate availability. It rechecks the existing Pi mode before submitting one Kokoro `tts.speak` action with the selected voice. A local busy estimate covers the gap before HA reports playback. An accepted response means HA accepted the service call. HA provides no playback ownership ID, so the Director leaves already submitted audio to HA and never sends a media stop.

Sentry uses the existing arrival policy and attaches its wave or hands gesture to successful speech admission. Unknown-face alerts keep their independent cooldown. Roast and Explore attach their existing gestures to accepted interactions and use their existing workers. Pi Explore drops the end line in Director mode because Explore is no longer active. Gesture keyframes, joint limits, drive decisions, STOP, ESTOP and watchdogs remain under the existing motion-safety paths.

This is the Stage C decision for these producers. ADR 0002 continues to govern the read-only shadow and ADR 0003 continues to govern standalone arrival greetings when the Director is off. Flight watch remains independent. A new listener, HA automation, speech engine, and delayed playback queue are outside this scope.
