# Send a typed command from the HA dashboard

1. Open the **Robot** dashboard, card **Chat command**.
2. Type a command, such as `stop`, `go explore`, `sentry`, `roast Nemo`, or any question, then press Enter. You can also click **Send**.
3. The box clears. **Last reply** shows `> your text | brain reply`, and the same reply appears as an HA notification.
4. Shutdown: typing `shutdown` only returns a prompt. Type `confirm shutdown` to actually shut down. Reboot is the same: typing `reboot` only returns a prompt. Type `confirm reboot` to actually reboot.

The dashboard **STOP** buttons post `/stop` straight to Pi motion-safety (`rest_command.meccanoid_stop` at `http://<pi-ip>:8780/stop`), then tell the brain with `continue_on_error`. Chat commands still go through the brain, so heartbeat, sonar, time caps and motion-safety still apply.

Spoken phrases: `stop` (the robot lands in a normal ready state, not ESTOP), `come here` (drives forward a short way; the microphone does not say which side the voice is on), `spin`, `go back`, and `explore`. Buttons for those are on **Meccanoid actions**. To make spoken `mecca stop` also skip the brain, add the `intent_script` and `custom_sentences` from `ha/voice_drive.yaml` to the Home Assistant config and reload (the `rest_command` is already in `configuration.yaml`). Heartbeat loss is unchanged. A separate `/estop` path still latches ESTOP.

**Rollback:** delete `automation.meccanoid_chat_send_on_enter`, `script.meccanoid_chat_send` and the two input_text helpers.
Then restore the dashboard from `~/meccanoid-brain-v2/robot-dashboard.bak-20261103-chat.json` with `lovelace/config/save`.
