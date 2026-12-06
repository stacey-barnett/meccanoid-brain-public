"""Robot mic / Robot speaker selector for the LVA voice satellite (t338u).

Listens to Home Assistant over the websocket (event-driven, no HA polling) for
input_select.meccanoid_robot_mic (Jabra | Webcam) and
input_select.meccanoid_robot_speaker (Jabra | Bluetooth). On a change it writes
~/.config/meccanoid/lva-audio.env (read by the LVA drop-in zz-audio-select.conf)
and restarts linux-voice-assistant. A missing device falls back to the other one.
What is really in use is posted to sensor.meccanoid_robot_audio.
HA_TOKEN comes from ~/safety/secrets.env and is never logged. No motion, no safety calls."""
import asyncio, json, logging, os, subprocess, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
HA_URL = os.environ.get("HA_URL", "http://homeassistant.local:8123").rstrip("/")
MIC_ENTITY = "input_select.meccanoid_robot_mic"
SPK_ENTITY = "input_select.meccanoid_robot_speaker"
STATUS_ENTITY = "sensor.meccanoid_robot_audio"
ENV_FILE = os.path.expanduser(os.environ.get("AUDIO_ENV_FILE", "~/.config/meccanoid/lva-audio.env"))
LVA = "linux-voice-assistant.service"
BT_MAC = os.environ.get("BT_SPEAKER_MAC") or os.environ.get("AUDIO_BT_MAC", "")   # env only; set BT_SPEAKER_MAC in the audio env file
MIC_PREFIX = {"Webcam": "alsa_input.usb-046d_Logitech_Webcam_C930e", "Jabra": "alsa_input.usb-0b0e_Jabra"}
SPK_PREFIX = {"Bluetooth": "bluez_output." + BT_MAC.replace(":", "_"), "Jabra": "alsa_output.usb-0b0e_Jabra"}
DEFAULT_MIC, DEFAULT_SPK = "Webcam", "Bluetooth"
RECHECK_S = 30   # local pactl re-check, only while a fallback is in use
BT_RETRY_S = 120   # while the speaker is off, page it at most this often (a pick in HA always tries)
_bt_last_try = [0.0]
log = logging.getLogger("audio_select")


def pick(want, prefixes, names):
    """(label, device) for the wanted device, else the first other one present, else (want, None)."""
    if want not in prefixes:
        want = next(iter(prefixes))
    for label in [want] + [k for k in prefixes if k != want]:
        for name in names:
            if name.startswith(prefixes[label]) and not name.endswith(".monitor"):
                return label, name
    return want, None


def render_env(mic_dev, spk_dev):
    """Env lines for LVA. A missing device leaves the base unit value in place."""
    lines = ["# written by meccanoid-audio-select (audio_select.py); edits are overwritten"]
    if mic_dev:
        lines.append("AUDIO_INPUT_DEVICE=" + mic_dev)
    if spk_dev:
        lines.append("AUDIO_OUTPUT_DEVICE=pulse/" + spk_dev)
    return "\n".join(lines) + "\n"


def status_text(want_mic, got_mic, mic_dev, want_spk, got_spk, spk_dev):
    s = "mic %s, speaker %s" % (got_mic if mic_dev else "none", got_spk if spk_dev else "none")
    notes = []
    for kind, want, got, dev in (("mic", want_mic, got_mic, mic_dev), ("speaker", want_spk, got_spk, spk_dev)):
        if not dev:
            notes.append("no %s found" % kind)
        elif got != want:
            notes.append("%s %s missing" % (want, kind))
    return s + (" (" + "; ".join(notes) + ")" if notes else "")


def option(state, allowed, default):
    return state if state in allowed else default


# ---- device side ----
def sh(args, timeout=10):
    try:
        return subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=timeout)
    except Exception as e:   # timeout or missing tool
        log.warning("%s failed: %s", args[0], e)
        return None


def pulse_names(kind):
    r = sh(["pactl", "list", "short", kind])
    return [ln.split("\t")[1] for ln in (r.stdout if r else "").splitlines() if "\t" in ln]


def ensure_bluetooth(force=True):
    """Connect the BT speaker (A2DP only, see 81-bluez-a2dp-only.conf) and wait for its sink."""
    if any(n.startswith(SPK_PREFIX["Bluetooth"]) for n in pulse_names("sinks")):
        return True
    if not force and time.time() - _bt_last_try[0] < BT_RETRY_S:
        return False
    _bt_last_try[0] = time.time()
    if not BT_MAC:
        log.warning("BT_SPEAKER_MAC is not set; cannot connect a Bluetooth speaker")
        return False
    log.info("connecting Bluetooth speaker %s", BT_MAC)
    sh(["bluetoothctl", "connect", BT_MAC], timeout=12)
    for _ in range(16):
        if any(n.startswith(SPK_PREFIX["Bluetooth"]) for n in pulse_names("sinks")):
            sh(["pactl", "set-card-profile", "bluez_card." + BT_MAC.replace(":", "_"), "a2dp-sink"])
            return True
        time.sleep(0.5)
    log.warning("Bluetooth speaker did not connect")
    return False


def restart_lva():
    sh(["sudo", "-n", "systemctl", "reset-failed", LVA])
    r = sh(["sudo", "-n", "systemctl", "restart", "--no-block", LVA])
    log.info("restarted LVA rc=%s", r.returncode if r else "n/a")


def apply(want_mic, want_spk, picked=True):
    """Resolve, write the env file, restart LVA if anything changed. Returns (status, fallback_in_use)."""
    want_mic = option(want_mic, MIC_PREFIX, DEFAULT_MIC)
    want_spk = option(want_spk, SPK_PREFIX, DEFAULT_SPK)
    if want_spk == "Bluetooth" or not any(n.startswith(SPK_PREFIX["Jabra"]) for n in pulse_names("sinks")):
        ensure_bluetooth(force=picked)
    got_mic, mic_dev = pick(want_mic, MIC_PREFIX, pulse_names("sources"))
    got_spk, spk_dev = pick(want_spk, SPK_PREFIX, pulse_names("sinks"))
    status = status_text(want_mic, got_mic, mic_dev, want_spk, got_spk, spk_dev)
    body = render_env(mic_dev, spk_dev)
    old = open(ENV_FILE).read() if os.path.exists(ENV_FILE) else None
    if body != old:
        os.makedirs(os.path.dirname(ENV_FILE), exist_ok=True)
        with open(ENV_FILE + ".new", "w") as f:
            f.write(body)
        os.replace(ENV_FILE + ".new", ENV_FILE)
    if body != old:
        log.info("apply %s -> %s / %s", status, mic_dev, spk_dev)
        restart_lva()
    post_status(status, want_mic, want_spk, mic_dev, spk_dev)
    return status, (got_mic != want_mic or got_spk != want_spk or not mic_dev or not spk_dev)


# ---- HA side ----
def ha_token():
    """HA_TOKEN from ~/safety/secrets.env. Never log the value."""
    try:
        for ln in open(os.path.join(HERE, "secrets.env")):
            if ln.startswith("HA_TOKEN="):
                return ln.split("=", 1)[1].strip()
    except OSError:
        pass
    return None


def post_status(status, want_mic, want_spk, mic_dev, spk_dev):
    token = ha_token()
    if not token:
        return
    body = {"state": status[:250], "attributes": {"friendly_name": "Robot audio now", "icon": "mdi:account-voice",
            "wanted_mic": want_mic, "wanted_speaker": want_spk, "mic_device": mic_dev, "speaker_device": spk_dev}}
    req = urllib.request.Request(HA_URL + "/api/states/" + STATUS_ENTITY, data=json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=5).read()
    except Exception as e:
        log.warning("status post failed: %s", type(e).__name__)


async def run():
    import websockets
    url = HA_URL.replace("http", "ws", 1) + "/api/websocket"
    want = {MIC_ENTITY: None, SPK_ENTITY: None}
    fallback = False
    while True:
        try:
            token = ha_token()
            if not token:
                raise RuntimeError("no HA_TOKEN in secrets.env")
            async with websockets.connect(url, max_size=None, ping_interval=30) as w:
                await w.recv()
                await w.send(json.dumps({"type": "auth", "access_token": token}))
                if json.loads(await w.recv()).get("type") != "auth_ok":
                    raise RuntimeError("HA auth failed")
                await w.send(json.dumps({"id": 1, "type": "subscribe_trigger",
                                         "trigger": {"platform": "state", "entity_id": [MIC_ENTITY, SPK_ENTITY]}}))
                await w.send(json.dumps({"id": 2, "type": "get_states"}))
                log.info("connected to HA, listening for %s and %s", MIC_ENTITY, SPK_ENTITY)
                while True:
                    try:
                        msg = json.loads(await asyncio.wait_for(w.recv(), RECHECK_S))
                    except asyncio.TimeoutError:
                        if fallback:   # a preferred device may have come back (Jabra plugged in, BT back)
                            _, fallback = await asyncio.to_thread(apply, want[MIC_ENTITY], want[SPK_ENTITY], False)
                        continue
                    if msg.get("id") == 1 and msg.get("type") == "result" and not msg.get("success"):
                        raise RuntimeError("subscribe failed: %s" % msg.get("error"))
                    try_bt = True   # page the BT speaker now only on start-up or a speaker pick
                    if msg.get("id") == 2 and msg.get("type") == "result":
                        for st in msg.get("result") or []:
                            if st["entity_id"] in want:
                                want[st["entity_id"]] = st["state"]
                    elif msg.get("type") == "event":
                        to = ((msg.get("event") or {}).get("variables") or {}).get("trigger", {}).get("to_state") or {}
                        if to.get("entity_id") not in want:
                            continue
                        want[to["entity_id"]] = to.get("state")
                        try_bt = to["entity_id"] == SPK_ENTITY
                        log.info("HA picked %s = %s", to["entity_id"], to.get("state"))
                    else:
                        continue
                    _, fallback = await asyncio.to_thread(apply, want[MIC_ENTITY], want[SPK_ENTITY], try_bt)
        except Exception as e:
            log.warning("HA link: %s; retry in 10 s", e)
            await asyncio.sleep(10)


async def main():
    from audio_metrics import observe

    await asyncio.gather(run(), observe())


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    asyncio.run(main())
