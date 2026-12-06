"""t338u: "Robot mic" and "Robot speaker" selectors plus a "Robot audio" card on robot-meccanoid. Rerunnable.
Backs up the live dashboard to $MECCANOID_CONFIG_DIR/robot-dashboard.bak-<stamp>-audio.json first.
The Pi service meccanoid-audio-select (pi/voice/audio_select.py) does the switching and posts
sensor.meccanoid_robot_audio. A rerun keeps the current picks."""
import asyncio, json, os, sys, time
CFG = os.environ.get("MECCANOID_CONFIG_DIR") or os.path.expanduser("~/meccanoid-brain-v2")
CARD_TITLE = "Robot audio"
# object id, friendly name, options, default on first create, icon
SELECTS = (
    ("meccanoid_robot_mic", "Robot mic", ["Jabra", "Webcam"], "Webcam", "mdi:microphone"),
    ("meccanoid_robot_speaker", "Robot speaker", ["Jabra", "Bluetooth"], "Bluetooth", "mdi:speaker"),
)
STATUS = "sensor.meccanoid_robot_audio"


def audio_card():
    ents = [{"entity": "input_select." + oid, "name": name} for oid, name, _o, _d, _i in SELECTS]
    ents.append({"entity": STATUS, "name": "Using now"})
    return {"type": "entities", "title": CARD_TITLE, "state_color": True, "entities": ents}


def place_audio_card(cards):
    """Exactly one Robot audio card, just before the first Settings card (or at the end)."""
    cards[:] = [c for c in cards if not (isinstance(c, dict) and c.get("title") == CARD_TITLE)]
    at = next((i for i, c in enumerate(cards) if isinstance(c, dict) and str(c.get("title", "")).startswith("Settings: ")), len(cards))
    cards.insert(at, audio_card())
    return cards


async def main():
    sys.path.insert(0, CFG)
    from ws import call
    have = {x["id"]: x for x in (await call([{"type": "input_select/list"}]))[0]["result"]}
    for oid, name, options, dflt, icon in SELECTS:
        if oid in have:
            if have[oid].get("options") != options or have[oid].get("name") != name:
                r = (await call([{"type": "input_select/update", "input_select_id": oid, "name": name, "options": options, "icon": icon}]))[0]
                print("update", oid, r["success"])
            continue
        r = (await call([{"type": "input_select/create", "name": oid.replace("_", " "), "options": options, "icon": icon}]))[0]
        print("create", oid, r["success"])
        if not r["success"]:
            raise SystemExit("HA did not create %s" % oid)
        await call([{"type": "input_select/update", "input_select_id": r["result"]["id"], "name": name, "options": options, "icon": icon}])
        await call([{"type": "call_service", "domain": "input_select", "service": "select_option",
                     "service_data": {"option": dflt}, "target": {"entity_id": "input_select." + oid}}])
    cfg = (await call([{"type": "lovelace/config", "url_path": "robot-meccanoid"}]))[0]["result"]
    json.dump(cfg, open(os.path.join(CFG, "robot-dashboard.bak-%s-audio.json" % time.strftime("%Y%m%d-%H%M%S")), "w"), indent=1)
    place_audio_card(cfg["views"][0]["cards"])
    print("dash", (await call([{"type": "lovelace/config/save", "url_path": "robot-meccanoid", "config": cfg}]))[0]["success"])


if __name__ == "__main__":
    asyncio.run(main())
