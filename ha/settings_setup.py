"""t236u: create per-mode settings helpers and one dashboard card per mode on robot-meccanoid. Rerunnable.
Backs up the live dashboard to $MECCANOID_CONFIG_DIR (default ~/meccanoid-brain-v2)/robot-dashboard.bak-<stamp>-settings.json first.
Helpers mirror mac/settings.py SPEC (ranges = clamps; defaults = old behavior). Safety is not exposed."""
import asyncio, json, os, sys, time
CFG = os.environ.get("MECCANOID_CONFIG_DIR") or os.path.expanduser("~/meccanoid-brain-v2")
sys.path.insert(0, CFG)   # settings.py (and ha_pub.env via ws) ; Mac default is ~/meccanoid-brain-v2
UNITS = {"wheel_trim": "%", "reverse_trim": "%", "explore_steer": "%", "flight_max_nm": "nmi", "flight_max_ft": "ft"}
ICON = {"explore": "mdi:robot-mower", "sentry": "mdi:shield-account", "roast": "mdi:fire", "general": "mdi:account-voice", "follow": "mdi:walk", "patrol": "mdi:cctv", "flights": "mdi:airplane"}

def number_range_update(current, oid, lo, hi, step, fallback_name, unit=None):
    """HA input_number/update requires name. Resend the existing name and icon; do not set the value."""
    cur = current or {}
    msg = {"type": "input_number/update", "input_number_id": oid,
           "name": cur.get("name") or fallback_name, "min": lo, "max": hi, "step": step, "mode": "slider"}
    if cur.get("icon"): msg["icon"] = cur["icon"]
    if unit: msg["unit_of_measurement"] = unit
    return msg

def has_stored_initial(item):
    """True when a UI helper still has `initial` in its config. HA applies that value on every restart."""
    return isinstance(item, dict) and "initial" in item

def helper_create_payload(kind, oid, icon, lo=None, hi=None, step=None):
    """Create a helper without `initial` so a restart restores the last state.
    The first `name` is the object id with underscores turned into spaces; a later update sets the friendly name."""
    domain = {"number": "input_number", "bool": "input_boolean", "select": "input_select"}[kind]
    m = {"type": domain + "/create", "name": oid.replace("_", " "), "icon": icon}
    if kind == "number":
        m.update(min=lo, max=hi, step=step, mode="slider")
    elif kind == "select":
        m.update(options=step)
    return m

def set_helper_service(kind, entity_id, value):
    """One call_service message that writes a helper's current value, used after create or after dropping initial."""
    if kind == "number":
        domain, service, data = "input_number", "set_value", {"value": value}
    elif kind == "bool":
        on = value in (True, "on", "True", "true", 1, "1")
        domain, service, data = "input_boolean", ("turn_on" if on else "turn_off"), {}
    else:
        domain, service, data = "input_select", "select_option", {"option": value}
    return {"type": "call_service", "domain": domain, "service": service,
            "service_data": data, "target": {"entity_id": entity_id}}

async def drop_stored_initial(call, kind, item, current, shown, icon, lo=None, hi=None, step=None):
    """Delete and recreate without `initial`, then write `current` back. The entity id stays the same."""
    domain = {"number": "input_number", "bool": "input_boolean", "select": "input_select"}[kind]
    oid = item["id"]
    deleted = (await call([{"type": domain + "/delete", domain + "_id": oid}]))[0]
    if not deleted.get("success"):
        raise SystemExit("HA did not delete %s to drop initial" % oid)
    m = helper_create_payload(kind, oid, icon, lo, hi, step)
    if kind == "number" and item.get("unit_of_measurement"):
        m["unit_of_measurement"] = item["unit_of_measurement"]
    created = (await call([m]))[0]
    if not created.get("success"):
        raise SystemExit("HA did not recreate %s without initial" % oid)
    m.update(type=domain + "/update", name=shown); m[domain + "_id"] = created["result"]["id"]
    # update must not send initial; helper_create_payload never added it
    await call([m])
    if current is not None and current not in ("unknown", "unavailable", ""):
        r = (await call([set_helper_service(kind, domain + "." + oid, current)]))[0]
        if not r.get("success"):
            raise SystemExit("HA did not restore %s to %s" % (oid, current))
    print("drop_initial", oid, current)
    return created

async def main():
    import settings as S
    from ws import call
    if "--purge-misnamed" in sys.argv:   # one-off fix for the first run (ids came from friendly names)
        for d in ("input_number", "input_boolean", "input_select"):
            for x in (await call([{"type": d + "/list"}]))[0]["result"]:
                if x["name"].startswith("Meccanoid ") and x["id"] not in [S.entity(k).split(".")[1] for k in S.SPEC] and x["id"] not in ("meccanoid_command", "meccanoid_last_reply"):
                    print("purge", x["id"], (await call([{"type": d + "/delete", d + "_id": x["id"]}]))[0]["success"])
    have = {}
    for d in ("input_number", "input_boolean", "input_select"):
        have[d] = {x["id"]: x for x in (await call([{"type": d + "/list"}]))[0]["result"]}
    st = (await call([{"type": "get_states"}]))[0]
    if not st.get("success"):
        raise SystemExit("HA did not return states")
    states = {x["entity_id"]: x.get("state") for x in (st.get("result") or []) if isinstance(x, dict) and x.get("entity_id")}
    for k, (kind, dflt, lo, hi, step, label, mode) in S.SPEC.items():
        d, oid = S.entity(k).split(".")
        shown = "Wheel trim" if k == "wheel_trim" else "Reverse trim" if k == "reverse_trim" else ("Meccanoid " + mode + ": " + label)
        if oid in have[d]:
            if has_stored_initial(have[d][oid]):
                # `initial` on a UI helper is applied on every HA restart (same as YAML initial:).
                cur = states.get(S.entity(k))
                await drop_stored_initial(call, kind, have[d][oid], cur, shown, ICON[mode], lo, hi, step)
            elif kind == "number":   # widen or narrow the slider; do not write the current value
                unit = UNITS.get(k)
                m = number_range_update(have[d][oid], oid, lo, hi, step, shown, unit)
                r = (await call([m]))[0]; print("range", k, r.get("success"), lo, hi)
                if not r.get("success"): raise SystemExit("HA did not update %s" % k)
            continue
        m = helper_create_payload(kind, oid, ICON[mode], lo, hi, step)
        if kind == "number" and UNITS.get(k):
            m["unit_of_measurement"] = UNITS[k]
        r = (await call([m]))[0]; print("create", k, r["success"])
        if r["success"]:   # then give it a friendly name (entity id stays)
            m.update(type=d + "/update", name=shown); m[d + "_id"] = r["result"]["id"]; await call([m])
        if r["success"]:   # first-create only: write the SPEC default, not a sticky initial
            await call([set_helper_service(kind, S.entity(k), dflt)])
    cfg = (await call([{"type": "lovelace/config", "url_path": "robot-meccanoid"}]))[0]["result"]
    json.dump(cfg, open(os.path.join(CFG, "robot-dashboard.bak-%s-settings.json" % time.strftime("%Y%m%d-%H%M%S")), "w"), indent=1)
    cards = cfg["views"][0]["cards"]; cards[:] = [c for c in cards if not str(c.get("title", "")).startswith("Settings: ")]
    for mode in ("explore", "flights", "sentry", "roast", "general", "follow", "patrol"):
        # Explore includes Reverse time (explore_back_s), Max turn time (explore_turn_max_s), and Steer strength (explore_steer).
        # Existing slider values are not rewritten.
        cards.append({"type": "entities", "title": "Settings: " + mode.capitalize(), "state_color": True,
                      "entities": [{"entity": S.entity(k), "name": v[5]} for k, v in S.SPEC.items() if v[6] == mode]})
    await install_action_buttons(cards)
    await install_reboot_button(cards)
    place_pi_health_card(cards)
    await ensure_floor_camera()
    place_floor_cam_card(cards)
    print("dash", (await call([{"type": "lovelace/config/save", "url_path": "robot-meccanoid", "config": cfg}]))[0]["success"])

# Dell chest cam (floor feed on the Pi, :8771). Same MJPEG integration as the head cam (camera.meccanoid).
FLOOR_CAM_TITLE = "Meccanoid floor"
FLOOR_CAM_ENTITY = "camera.meccanoid_floor"
PI_HOST = os.environ.get("PI_HOST", "meccy-pi.local")
MAC_HOST = os.environ.get("MAC_HOST", "meccy-mac.local")
FLOOR_CAM_STREAM = "http://%s:8771/stream.mjpg" % PI_HOST
FLOOR_CAM_SNAP = "http://%s:8771/snap.jpg" % PI_HOST
HEAD_CAM_ENTITY = "camera.meccanoid"
FLOOR_CAM_CARD = {"type": "picture-entity", "entity": FLOOR_CAM_ENTITY, "camera_view": "live",
                  "show_state": False, "name": "Floor camera (Dell)"}

def place_floor_cam_card(cards):
    """Exactly one floor camera card, right after the head camera card (or first if that is gone)."""
    cards[:] = [c for c in cards if not (isinstance(c, dict) and c.get("entity") == FLOOR_CAM_ENTITY)]
    at = next((i + 1 for i, c in enumerate(cards) if isinstance(c, dict) and c.get("entity") == HEAD_CAM_ENTITY), 0)
    cards.insert(at, dict(FLOOR_CAM_CARD))

async def ensure_floor_camera():
    """Add the MJPEG camera for the Dell feed once. A rerun finds it by title and leaves it alone."""
    import httpx
    from ws import E
    base = E.get("HA_URL", "http://homeassistant.local:8123").rstrip("/")
    headers = {"Authorization": "Bearer " + E["HA_PUB_TOKEN"]}
    r = httpx.get(base + "/api/config/config_entries/entry", params={"domain": "mjpeg"}, headers=headers, timeout=10)
    if any(e.get("title") == FLOOR_CAM_TITLE for e in r.json()):
        print("floor camera exists"); return
    flow = httpx.post(base + "/api/config/config_entries/flow", headers=headers, timeout=10,
                      json={"handler": "mjpeg", "show_advanced_options": False}).json()
    done = httpx.post(base + "/api/config/config_entries/flow/" + flow["flow_id"], headers=headers, timeout=20,
                      json={"name": FLOOR_CAM_TITLE, "mjpeg_url": FLOOR_CAM_STREAM,
                            "still_image_url": FLOOR_CAM_SNAP, "verify_ssl": False}).json()
    print("floor camera", done.get("type"), done.get("title") or done.get("errors"))

# name, script id, sentence the brain already routes, icon. Defaults off until the button is pressed.
ACTION_BUTTONS = [
    ("Calibrate trim", "meccanoid_calibrate_trim", "calibrate trim", "mdi:arrow-left-right"),
    ("Follow me", "meccanoid_follow", "follow me", "mdi:walk"),
    ("Patrol", "meccanoid_patrol", "patrol", "mdi:cctv"),
    ("Reset map", "meccanoid_reset_map", "reset map", "mdi:map-marker-remove"),
    ("Come here", "meccanoid_come", "come here", "mdi:account-arrow-right"),
    ("Spin", "meccanoid_spin", "spin", "mdi:rotate-right"),
    ("Go back", "meccanoid_back", "go back", "mdi:arrow-down-bold"),
    ("Explore", "meccanoid_explore_say", "explore", "mdi:compass"),
    ("Stop", "meccanoid_say_stop", "stop", "mdi:stop"),
]
def is_map_picture(card):
    """A Lovelace picture card whose image is the room map (any host, as long as it is map.png)."""
    return isinstance(card, dict) and card.get("type") == "picture" and "map.png" in str(card.get("image") or "")

def place_action_cards(cards):
    """Leave exactly one map picture. Earlier runs appended another copy every time."""
    cards[:] = [c for c in cards if not (isinstance(c, dict) and c.get("title") == "Meccanoid actions") and not is_map_picture(c)]
    cards.append({"type": "entities", "title": "Meccanoid actions", "entities": [
        {"type": "button", "name": name, "icon": icon,
         "tap_action": {"action": "perform-action", "perform_action": "script." + sid}}
        for name, sid, sentence, icon in ACTION_BUTTONS]})
    cards.append({"type": "picture", "image": "http://%s:8775/map.png" % MAC_HOST, "tap_action": {"action": "none"}})
    return cards

BRAIN_AGENT = "conversation.extended_openai_conversation"
STOP_REST_COMMAND = "rest_command.meccanoid_stop"
STOP_DESCRIPTION = (
    "User STOP: POST /stop to Pi motion-safety first "
    "(rest_command.meccanoid_stop -> http://meccy-pi.local:8780/stop), "
    "then tell the Mac brain with continue_on_error so a dead Mac does not block STOP."
)

def stop_script_body(alias, icon, notify=False):
    """Dashboard STOP script: Pi /stop first, Mac brain second."""
    seq = [
        {"action": STOP_REST_COMMAND},
        {"action": "conversation.process",
         "continue_on_error": True,
         "data": {"agent_id": BRAIN_AGENT, "text": "stop"},
         "response_variable": "r"},
    ]
    if notify:
        seq.append({
            "action": "persistent_notification.create",
            "continue_on_error": True,
            "data": {
                "title": "Meccanoid stop",
                "message": "{{ r.response.speech.plain.speech }}",
                "notification_id": "meccanoid_last_action",
            },
        })
    return {"alias": alias, "icon": icon, "mode": "single",
            "description": STOP_DESCRIPTION, "sequence": seq}

async def install_action_buttons(cards):
    """Dashboard buttons that say a sentence. STOP posts to the Pi first; other buttons go to the brain."""
    import httpx
    from ws import E
    base = E.get("HA_URL", "http://homeassistant.local:8123").rstrip("/")
    headers = {"Authorization": "Bearer " + E["HA_PUB_TOKEN"]}
    for name, sid, sentence, icon in ACTION_BUTTONS:
        if sid == "meccanoid_say_stop":
            body = stop_script_body(name, icon, notify=False)
        else:
            body = {"alias": name, "icon": icon, "mode": "single",
                    "sequence": [{"action": "conversation.process",
                                  "data": {"agent_id": BRAIN_AGENT, "text": sentence}}]}
        r = httpx.post(base + "/api/config/script/config/" + sid, headers=headers, json=body, timeout=10)
        print("script", sid, r.status_code)
    r = httpx.post(base + "/api/config/script/config/meccanoid_stop", headers=headers,
                   json=stop_script_body("Meccanoid stop", "mdi:hand-back-left", notify=True), timeout=10)
    print("script", "meccanoid_stop", r.status_code)
    place_action_cards(cards)

REBOOT_SCRIPT_ID = "meccanoid_reboot"
REBOOT_CONFIRM = "Reboot the robot's Pi 5? The motors stop first. It will come back on its own after a minute or two."
REBOOT_BUTTON = {
    "type": "button", "name": "Reboot", "icon": "mdi:restart",
    "tap_action": {
        "action": "perform-action",
        "perform_action": "script.meccanoid_reboot",
        "confirmation": {"text": REBOOT_CONFIRM},
    },
}

def is_power_grid(card):
    """The top mode grid that already has Shut down robot."""
    if not isinstance(card, dict) or card.get("type") != "grid":
        return False
    for b in card.get("cards") or []:
        ta = (b or {}).get("tap_action") or {}
        if ta.get("perform_action") == "script.meccanoid_shutdown":
            return True
    return False

def is_reboot_button(card):
    ta = (card or {}).get("tap_action") or {}
    return ta.get("perform_action") == "script.meccanoid_reboot" or (card or {}).get("name") == "Reboot"

def place_reboot_button(cards):
    """Put one Reboot button immediately after Shut down robot, with a confirm dialog."""
    for card in cards:
        if not is_power_grid(card):
            continue
        buttons = [b for b in (card.get("cards") or []) if not is_reboot_button(b)]
        idx = next((i for i, b in enumerate(buttons)
                    if ((b or {}).get("tap_action") or {}).get("perform_action") == "script.meccanoid_shutdown"), None)
        if idx is None:
            continue
        buttons.insert(idx + 1, dict(REBOOT_BUTTON))
        card["cards"] = buttons
        return cards
    return cards

async def install_reboot_button(cards):
    """HA script plus the dashboard button. The brain routes 'reboot the robot' to POST /reboot."""
    import httpx
    from ws import E
    base = E.get("HA_URL", "http://homeassistant.local:8123").rstrip("/")
    headers = {"Authorization": "Bearer " + E["HA_PUB_TOKEN"]}
    body = {
        "alias": "Meccanoid reboot",
        "icon": "mdi:restart",
        "mode": "single",
        "description": "Reboot the Pi 5. The dashboard button asks for confirmation first. motion-safety stops the motors, then runs shutdown -r now.",
        "sequence": [
            {"action": "conversation.process",
             "data": {"agent_id": "conversation.extended_openai_conversation", "text": "reboot the robot"},
             "response_variable": "r"},
            {"action": "persistent_notification.create",
             "data": {"title": "Meccanoid reboot",
                      "message": "{{ r.response.speech.plain.speech }}",
                      "notification_id": "meccanoid_last_action"}},
        ],
    }
    r = httpx.post(base + "/api/config/script/config/" + REBOOT_SCRIPT_ID, headers=headers, json=body, timeout=10)
    print("script", REBOOT_SCRIPT_ID, r.status_code)
    try:
        import chat_setup
        cr = httpx.post(base + "/api/config/script/config/meccanoid_chat_send", headers=headers, json=chat_setup.script, timeout=10)
        print("script meccanoid_chat_send", cr.status_code)
    except Exception as e:
        print("chat send script skipped", type(e).__name__)
    place_reboot_button(cards)

PI_HEALTH_TITLE = "Pi 5 health"
PI_HEALTH_MD = (
    "{% set uv = states('binary_sensor.meccanoid_pi_undervoltage') %}"
    "{% set uvb = states('binary_sensor.meccanoid_pi_undervoltage_since_boot') %}"
    "{% if uv in ['unavailable', 'unknown'] %}\u26aa **Pi 5 not reporting** (off or camera service down)"
    "{% elif uv == 'on' %}\U0001F534 **Undervoltage NOW**"
    "{% elif uvb == 'on' %}\U0001F7E0 **Power OK now, but undervoltage since boot**"
    "{% else %}\U0001F7E2 **Power OK** (no undervoltage since boot){% endif %}  \n"
    "Input {{ states('sensor.meccanoid_pi_input_volts') }} V \u00b7 core {{ states('sensor.meccanoid_pi_core_volts') }} V"
    " \u00b7 {{ states('sensor.meccanoid_pi_cpu_temp') }} \u00b0C \u00b7 get_throttled {{ states('sensor.meccanoid_pi_throttled_raw') }}"
)

def pi_health_card():
    """One card: a red/green markdown line plus the raw entities (posted by mac/state_pub.py every 30 s)."""
    return {"type": "vertical-stack", "title": PI_HEALTH_TITLE, "cards": [
        {"type": "markdown", "content": PI_HEALTH_MD},
        {"type": "entities", "state_color": True, "entities": [
            {"entity": "binary_sensor.meccanoid_pi_undervoltage", "name": "Undervoltage now"},
            {"entity": "binary_sensor.meccanoid_pi_undervoltage_since_boot", "name": "Undervoltage since boot"},
            {"entity": "binary_sensor.meccanoid_pi_throttled", "name": "Throttled / capped now"},
            {"entity": "binary_sensor.meccanoid_pi_throttled_since_boot", "name": "Throttled / capped since boot"},
            {"entity": "sensor.meccanoid_pi_input_volts", "name": "Input voltage (5V)"},
            {"entity": "sensor.meccanoid_pi_core_volts", "name": "Core voltage"},
            {"entity": "sensor.meccanoid_pi_cpu_temp", "name": "CPU temp"},
            {"entity": "sensor.meccanoid_pi_load", "name": "Load (1 min)"},
            {"entity": "sensor.meccanoid_pi_uptime", "name": "Uptime"},
        ]},
    ]}

def place_pi_health_card(cards):
    """Exactly one Pi 5 health card, right after the power grid (top of the view). Rerun-safe."""
    cards[:] = [c for c in cards if not (isinstance(c, dict) and c.get("title") == PI_HEALTH_TITLE)]
    idx = next((i for i, c in enumerate(cards) if is_power_grid(c)), -1)
    cards.insert(idx + 1, pi_health_card())
    return cards

if __name__ == "__main__":
    asyncio.run(main())
