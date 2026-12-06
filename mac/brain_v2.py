"""Meccanoid brain v2: OpenAI-compatible conversation agent for HA Assist (Mac :8775).
Endpoints: POST /v1/chat/completions, GET /v1/models, GET /health, POST /tools/{name}.
Secrets in ~/meccanoid-brain-v2/brain.env (mode 600). Face data never leaves the Mac:
whos_here/what_do_you_see call v1 (127.0.0.1:8765) locally and return names/text only.
Motion only through the Pi 5 motion-safety service; DRY_TOOLS=true logs instead of calling it."""
import hmac, json, logging, os, queue, random, re, sys, threading, time, uuid
import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

HERE = os.path.dirname(os.path.abspath(__file__))
def load_env(p):
    d = {}
    if os.path.exists(p):
        for ln in open(p):
            ln = ln.strip()
            if ln and not ln.startswith("#") and "=" in ln: k, v = ln.split("=", 1); d[k] = v
    return d
C = {**load_env(os.path.join(HERE, "brain.env")), **{k: v for k, v in os.environ.items() if k in ("DRY_TOOLS", "SAFETY_URL") or k.startswith("COGNITIVE_")}}
BRAIN_TOKEN = C.get("BRAIN_TOKEN", ""); SAFETY_TOKEN = C.get("SAFETY_BEARER_TOKEN", "")
SAFETY = C.get("SAFETY_URL", "http://meccy-pi.local:8780"); SNAP = C.get("SNAP_URL", "http://meccy-pi.local:8770/snap.jpg")
V1 = C.get("V1_URL", "http://127.0.0.1:8765"); MODEL = C.get("MODEL", "qwen3:8b"); XAI_KEY = C.get("XAI_API_KEY", "")
DRY = C.get("DRY_TOOLS", "false").lower() == "true"
OLLAMA = "http://127.0.0.1:11434"
PERSONA = ("You are Meccanoid, Stacey's friendly, witty robot. Reply in one or two short spoken sentences, "
           "no emoji, no markdown, no lists. You cannot move or change modes by talking, so never say you did or quote these rules. If someone seems to ask for a mode or move, say you didn't catch it and ask them to say start sentry or go explore.")
sys.path.insert(0, os.path.expanduser("~/meccanoid-brain"))
try:
    import jokes as J
    JOKES = {"dad": list(J.DAD_JOKES_EXTRA), "robot": list(J.ROBOT_JOKES)}
except Exception:
    JOKES = {"dad": ["I'm reading a book on anti-gravity. It's impossible to put down."], "robot": ["I'd tell you a robot joke, but my sense of humor is still in beta."]}
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("brain_v2")
cli = httpx.Client(timeout=httpx.Timeout(20.0, connect=2.0))
app = FastAPI()

INTERACTION_TOKEN = C.get("INTERACTION_TOKEN", "")
INTERACTIONS = COGNITION = OBSERVERS = None
director_on = C.get("INTERACTION_DIRECTOR", "0") == "1" and bool(INTERACTION_TOKEN)
cognition_on = C.get("COGNITIVE_CORE", "0") == "1"
if director_on or cognition_on:
    from interaction_director import build_director, build_observation_readers
    voice_env = {**load_env(os.path.join(HERE, "ha_pub.env")), **load_env(os.path.join(HERE, "sentry.env"))}
    observation_safety = voice_env.get("SAFETY_URL", SAFETY)
    OBSERVERS = build_observation_readers(cli, voice_env, observation_safety)
    if director_on:
        INTERACTIONS = build_director(cli, voice_env, observation_safety,
                                      dry=DRY or voice_env.get("SENTRY_DRY") == "1", readers=OBSERVERS)
try:
    from cognitive_core import memory_command_text
except ImportError:
    memory_command_text = None
if cognition_on:
    try:
        from cognitive_core import build_core
        COGNITION = build_core(C)
    except (ImportError, OSError, ValueError):
        log.warning("Cognitive Core unavailable; using standard conversation")

HIST, HMAX, HTTL = {}, 12, 1800
HIST_LOCK = threading.Lock()


def _prune_history(now):
    for key in [k for k, value in HIST.items() if now - value["t"] > HTTL]:
        HIST.pop(key, None)


def hist(cid):
    with HIST_LOCK:
        now = time.time()
        _prune_history(now)
        h = HIST.setdefault(cid, {"t": now, "m": []})
        h["t"] = now
        return h["m"].copy()


def save_turn(cid, text, reply):
    with HIST_LOCK:
        now = time.time()
        h = HIST.setdefault(cid, {"t": now, "m": []})
        h["t"] = now
        h["m"].extend([{"role": "user", "content": text}, {"role": "assistant", "content": reply}])
        del h["m"][:-HMAX]


def working_count():
    with HIST_LOCK:
        _prune_history(time.time())
        return sum(len(entry["m"]) // 2 for entry in HIST.values())


def auth(req: Request):
    h = req.headers.get("authorization", "")
    if not BRAIN_TOKEN or not hmac.compare_digest(h, "Bearer " + BRAIN_TOKEN): raise HTTPException(401, "token required")

def safety(path, body=None, token=True):
    if DRY: log.info("DRY safety %s %s", path, body); return 200, {"ok": True, "dry": True}
    hdr = {"Authorization": "Bearer " + SAFETY_TOKEN} if token else {}
    try:
        r = cli.post(SAFETY + path, json=body or {}, headers=hdr, timeout=3.0); return r.status_code, r.json()
    except Exception as e: return 0, {"ok": False, "error": type(e).__name__}
def _mode(mode, minutes, cap_min, source):
    m = max(1, min(int(minutes or cap_min), cap_min))
    st, r = safety("/mode", {"mode": mode, "max_s": m * 60, "source": source})
    if r.get("ok"): return f"Okay, {mode} mode for {m} minutes.", r
    why = str(r.get("result") or r.get("error") or "")
    if "compact rest" in why: return "Lower my arms before starting travel.", r
    if "heartbeat" in why: return f"I can't start {mode}: my safety heartbeat isn't healthy.", r
    return f"The safety system said no to {mode}.", r
def t_start_explore(minutes=10, source="voice"): return _mode("explore", minutes, 60, source)
def t_calibrate_trim(**_):
    """Button: drive straight a few times and let the Pi set the trim if it settles."""
    return _mode("calibrate", 1, 1, "button")
def _voice_move(move, line):
    _, mode = safety("/mode", {"mode": "explore", "max_s": 20, "source": "voice"})
    if not mode.get("ok"):
        return ("Lower my arms before starting travel." if "compact rest" in str(mode.get("result")) else
                "My safety system refused travel."), mode
    _, result = safety("/voice", {"move": move})
    return (line if result.get("ok") else "I couldn't confirm the travel command."), result
def t_follow(**_): return _mode("follow", 10, 60, "button")
def t_start_patrol(**_): return _mode("patrol", 10, 10, "button")
def t_reset_map(**_):
    import room_map
    room_map.MAP.reset()
    return "Map cleared.", {}
def t_come(**_): return _voice_move("forward", "Coming.")
def t_spin(**_): return _voice_move("spin", "Spinning.")
def t_go_back(**_): return _voice_move("back", "Backing up.")
def t_start_sentry(minutes=10, source="voice"): return _mode("sentry", minutes, 60, source)
def t_start_roast(minutes=10, source="voice"): return _mode("roast", minutes, 30, source)  # t190u: cap 30 min
def t_roast(name="", **_):
    """One-shot roast, no mode needed (t190u). 'roast me' -> whoever the camera sees; 'roast jordan' -> by name."""
    import roast
    who = name.capitalize() if name and name.lower() not in ("me", "us", "him", "her", "them", "everyone", "everybody") else None
    if not who:
        try: who = cli.post(V1 + "/people/identify?speak=0", content=_snap(), timeout=10.0).json().get("who")
        except Exception: who = None
    text, src = roast.roast_for(who); return text, {"who": who or "mystery guest", "src": src}
def t_stop(**_):
    st, r = safety("/stop", token=False)
    if r.get("logical_stop") and not r.get("wheel_stop_acknowledged"):
        return "Stop was requested. I can't confirm the wheels stopped.", r
    return ("Stopped." if r.get("ok") else "I couldn't reach the safety system. Use the stop button."), r
def t_gesture(name="wave", **_):
    if name not in ("wave", "dab", "hit", "hands"): return "I don't know that move.", {}
    import gestures  # 2026-10-30 sentry2 (t186u): real arm moves via motion-safety /arm
    if DRY: return f"Dry run: I would {name}.", {"ok": True, "dry": True}
    ok, why = gestures.run(SAFETY, SAFETY_TOKEN, name)
    if ok: return {"wave": "Hello!", "dab": "Dab!", "hit": "Hi-yah!", "hands": "Hands up!"}[name], {"ok": True}
    if "locked" in why: return "My arms only move while I'm in a mode. Start sentry or explore first.", {"ok": False, "reason": why}
    if "servos" in why: return "My arm servos aren't answering. Check their power.", {"ok": False, "reason": why}
    return "My arms didn't move.", {"ok": False, "reason": why}
def t_arm_position(action):
    if DRY:
        return "Dry run. I received the arm command.", {"dry": True}
    import gestures
    outcome, detail = gestures.submit(cli, SAFETY, SAFETY_TOKEN, {"action": action}, wait_s=3.0)
    if outcome == "acknowledged":
        lines = {"pause": "Automatic gestures paused.", "resume": "Automatic gestures resumed."}
        return lines.get(action, "Arm command acknowledged. I'll hold that pose."), {"outcome": outcome}
    if outcome == "requested":
        return "Arm movement requested. I'm waiting for confirmation.", {"outcome": outcome}
    if outcome == "refused":
        return "My safety system refused that arm command.", {"outcome": outcome, "reason": detail}
    return "I can't confirm my arm position.", {"outcome": outcome}


def _snap():
    r = cli.get(SNAP, timeout=3.0); r.raise_for_status(); return r.content
def t_whos_here(**_):
    try:
        r = cli.post(V1 + "/people/identify?speak=0", content=_snap(), timeout=10.0).json()
        return r.get("text") or "I can't tell right now.", {"who": r.get("who"), "faces": r.get("faces")}
    except Exception as e: return "My eyes aren't working right now.", {"error": type(e).__name__}
def t_what_do_you_see(**_):
    try:
        r = cli.post(V1 + "/vision/describe?speak=0", content=_snap(), timeout=20.0).json(); return r.get("text", "Nothing much."), {"ms": r.get("ms")}
    except Exception as e: return "My eyes aren't working right now.", {"error": type(e).__name__}
def t_learn_face(name="", **_):
    """2026-10-30 (Stacey t184u): 'learn my face, I'm Alex'. Grabs several frames from the Pi camera, enrolls them
    with the v1 face DB on this Mac (/people/enroll), then checks recognition. Frames are only held in memory."""
    import base64
    if not name: return "Tell me your name too. Say: learn my face, I'm, and then your name.", {"ok": False}
    imgs = []
    for _ in range(10):
        try: imgs.append(base64.b64encode(_snap()).decode())
        except Exception: pass
        time.sleep(0.35)
    if not imgs: return "My eyes aren't working right now, so I couldn't learn your face.", {"ok": False, "error": "no frames"}
    try: r = cli.post(V1 + "/people/enroll", json={"name": name, "images": imgs}, timeout=40.0).json()
    except Exception as e: return "I couldn't reach my face memory.", {"ok": False, "error": type(e).__name__}
    finally: imgs.clear()
    if r.get("error") == "unknown name": return f"I can only learn household names right now: {', '.join(r.get('allowed', []))}.", {"ok": False}
    call = r.get("call") or r.get("name")
    if not r.get("ok"):
        return f"I only got {r.get('added', 0)} good pictures of your face. Look right at my eyes and say it again.", {"ok": False, "added": r.get("added"), "of": r.get("of")}
    try: chk = cli.post(V1 + "/people/identify?speak=0", content=_snap(), timeout=10.0).json().get("who")
    except Exception: chk = None
    tail = " And I recognize you already." if chk == r.get("name") else ""
    return f"Got it, {call}. I learned your face from {r['added']} pictures.{tail}", {"ok": True, "name": r.get("name"), "added": r.get("added"), "of": r.get("of"), "total": r.get("total"), "check": chk}
def t_tell_joke(kind="any", **_):
    pool = JOKES.get(kind) or JOKES["dad"] + JOKES["robot"]; return random.choice(pool), {}
def t_ask_grok(question="", **_):
    if not XAI_KEY: return None, {"grok": "no key"}
    try:
        r = cli.post("https://api.x.ai/v1/chat/completions", headers={"Authorization": "Bearer " + XAI_KEY},
                     json={"model": "grok-3-mini", "messages": [{"role": "system", "content": PERSONA}, {"role": "user", "content": question}]}, timeout=15.0)
        return r.json()["choices"][0]["message"]["content"].strip(), {"grok": "ok"}
    except Exception as e: return None, {"grok": type(e).__name__}
TOOLS = {k[2:]: v for k, v in list(globals().items()) if k.startswith("t_")}

MIN = r"(?:for\s+(\d+)\s*min)"
ROUTES = [
    (r"\bpatrol\b", "start_patrol"),
    (r"\breset map\b", "reset_map"),
    (r"\bfollow me\b", "follow"),
    (r"calibrat\w* trim", "calibrate_trim"),
    (r"\b(stop|halt|freeze|e-?stop)\b", "stop"),
    (r"\bcome here\b", "come"),
    (r"\bspin\b", "spin"),
    (r"\bgo back\b|\bback up\b", "go_back"),
    (r"\bexplor", "start_explore"), (r"\bsentr|\bcentur|\bsentin|guard (the )?(room|house)", "start_sentry"), (r"\broast(ing)? mode|start (the |a )?roast|roast (session|battle)|\broast\w* for \d+ min", "start_roast"), (r"\broast\b", "roast"),  # t188u: Whisper hears "sentry" as "century"
    (r"\b(wave|dab)\b", "gesture"),
    (r"\b(learn|remember|memori[sz]e) (my|this|your|the) face|\benroll\b", "learn_face"),
    (r"who('?s| is) (here|there)|who do you see|who am i|recogni[sz]e me", "whos_here"),
    (r"what do you see|what('?s| is) in front|look around", "what_do_you_see"),
    (r"\bjoke\b", "tell_joke"),
]
ARM_COMMAND = re.compile(
    r"(?:please )?(?:(raise|lower) (?:your |both )?(?:(left|right) )?arms?|"
    r"(arms down|put your arms down|put your arms up|stop gesturing|resume gesturing))(?: please)?[.!?]*"
)
ARM_ALIASES = {
    "arms down": "lower_both",
    "put your arms down": "lower_both",
    "put your arms up": "raise_both",
    "stop gesturing": "pause",
    "resume gesturing": "resume",
}


def route(text):
    t = " ".join(text.lower().strip().split())
    arm = ARM_COMMAND.fullmatch(t)
    if arm:
        direction, side, alias = arm.groups()
        return "arm_position", {"action": ARM_ALIASES[alias] if alias else f"{direction}_{side or 'both'}"}
    for pat, tool in ROUTES:
        if re.search(pat, t):
            m = re.search(MIN, t); args = {}
            if tool.startswith("start_") and m: args["minutes"] = int(m.group(1))
            if tool == "gesture": args["name"] = "dab" if "dab" in t else "wave"
            if tool == "roast":
                nm = re.search(r"\broast\s+([a-z]+)", t); args["name"] = nm.group(1) if nm else ""
            if tool == "tell_joke": args["kind"] = "robot" if "robot" in t else "any"
            if tool == "learn_face":
                nm = re.search(r"\b(?:i'?m|i am|my name is|name'?s|this is|it'?s)\s+([a-z]+)", t); args["name"] = nm.group(1).capitalize() if nm else ""
            return tool, args
    return None, {}
def clean(s):
    s = re.sub(r"<think>.*?</think>", "", s, flags=re.S); s = re.sub(r"[*_#`>]+", "", s)
    return re.sub(r"\s+", " ", s).strip()
def llm_chunks(msgs, model):
    """Yield reply text as Ollama produces it. think is off so tokens can be spoken immediately."""
    with cli.stream("POST", OLLAMA + "/api/chat", json={"model": model, "messages": msgs, "stream": True,
            "think": False, "keep_alive": "24h", "options": {"num_predict": 80}}) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if not line: continue
            try: obj = json.loads(line)
            except Exception: continue
            tok = ((obj.get("message") or {}).get("content")) or ""
            if tok: yield tok
            if obj.get("done"): break
def llm(msgs, model):
    return clean("".join(llm_chunks(msgs, model)))
# Clean Pi shutdown with spoken confirmation (Oct 30, Stacey t162u). Request, then "yes" within SHUT_WIN s in the same conversation.
SHUT_ASK = re.compile(r"^\W*(please\s+)?(shut ?down|shut it down|power (off|down))\b|\b(shut ?down|power off|power down|turn off)\b.*\b(robot|meccanoid|pi|yourself|computer)\b|\bshut (yourself|the robot|it) down\b")  # Oct 30 fix: any utterance starting with "shut down" (Whisper heard "shut down" / "shut down the roll out")
SHUT_YES = re.compile(r"^\W*(yes|yeah|yep|confirm|confirmed|do it)\b")
SHUT_YES_EXPLICIT = re.compile(r"\b(yes|confirm)\b.*\bshut ?down\b|\bconfirm shutdown\b")  # accepted from a new conversation too, within SHUT_WIN of any request
SHUT_WIN = 20.0; SHUT_PENDING = {}
def shutdown_flow(text, cid):
    t = text.lower().strip(); now = time.time(); pend = SHUT_PENDING.pop(cid, None)
    if not pend and SHUT_YES_EXPLICIT.search(t):
        fresh = [k for k, v in SHUT_PENDING.items() if now - v < SHUT_WIN]
        if fresh: pend = SHUT_PENDING.pop(fresh[-1])
    if pend and now - pend < SHUT_WIN and (SHUT_YES.search(t) or SHUT_YES_EXPLICIT.search(t)):
        st, r = safety("/shutdown", {})
        if r.get("ok"): return ("Okay. Stopping the motors and shutting down. Goodbye." if not r.get("dry") else "Dry run: motors stopped, and I would shut down now."), {"route": "tool", "tool": "shutdown", "result": r}
        return "I couldn't reach the safety system, so I didn't shut down.", {"route": "tool", "tool": "shutdown", "result": r}
    if SHUT_ASK.search(t):  # 2026-10-30 Stacey t178u: no confirmation, shut down immediately
        st, r = safety("/shutdown", {})
        if r.get("ok"): return ("Okay. Stopping the motors and shutting down. Goodbye." if not r.get("dry") else "Dry run: motors stopped, and I would shut down now."), {"route": "tool", "tool": "shutdown", "result": r}
        return "I couldn't reach the safety system, so I didn't shut down.", {"route": "tool", "tool": "shutdown", "result": r}
    if pend: return None, {"cancelled": True}
    return None, None
REBOOT_ASK = re.compile(
    r"\W*(?:please[,:]?\s+)?"
    r"(?:confirm reboot|(?:re ?boot|restart)\s+(?:(?:the|your)\s+)?"
    r"(?:robot|meccanoid|pi(?:\s+5)?|yourself|computer|it))"
    r"(?:\s+(?:now|please))?[.!?]*"
)
def reboot_flow(text, cid):
    t = text.lower().strip()
    if not REBOOT_ASK.fullmatch(t):
        return None, None
    st, r = safety("/reboot", {})
    if r.get("ok"):
        msg = "Dry run: motors stopped, and I would reboot now." if r.get("dry") else "Okay. Stopping the motors and rebooting. I'll be back in a minute."
        return msg, {"route": "tool", "tool": "reboot", "result": r}
    return "I couldn't reach the safety system, so I didn't reboot.", {"route": "tool", "tool": "reboot", "result": r}
def cleaned_deltas(chunks):
    """Run each growing reply through clean() and return only the new visible suffix."""
    shown, out, buf = "", [], ""
    for tok in chunks:
        buf += tok
        nxt = clean(buf)
        delta = nxt[len(shown):] if nxt.startswith(shown) else nxt
        if delta: out.append(delta)
        shown = nxt
    return out, shown
def answer(text, cid, on_token=None):
    core = COGNITION
    if core is None:
        return _answer(text, cid, on_token, None)
    core.world.turn(True)
    try:
        return _answer(text, cid, on_token, core)
    finally:
        core.world.turn(False)


def _answer(text, cid, on_token, core):
    t0 = time.time()
    def emit(text_out):
        if on_token and text_out: on_token(text_out)
    if core is not None:
        reply = core.command(text)
    elif memory_command_text is not None and memory_command_text(text) is not None:
        reply = "My long-term memory is turned off."
    else:
        reply = None

    if reply is not None:
        # A memory turn consumes any same-conversation shutdown confirmation.
        SHUT_PENDING.pop(cid, None)
        meta = {"route": "memory"}
    else:
        reply, meta = shutdown_flow(text, cid)
        if not reply:
            reply, meta = reboot_flow(text, cid)
    if reply is not None:
        reply = clean(reply)
        emit(reply)
        meta["ms"] = round((time.time() - t0) * 1000)
        log.info("cid=%s %s", cid[:12], {k: meta[k] for k in meta if k != "result"})
        return reply, meta

    tool, args = route(text); meta = {"route": "llm"}
    if tool:
        reply, res = TOOLS[tool](**args); reply = clean(reply); emit(reply)
        meta = {"route": "tool", "tool": tool, "args": args, "result": res}
    else:
        h = hist(cid)
        persona = PERSONA
        if core is not None:
            persona += "\n" + core.prompt(text)
        msgs = [{"role": "system", "content": persona}, *h, {"role": "user", "content": text}]
        parts, raw = [], []
        try:
            for tok in llm_chunks(msgs, MODEL):
                raw.append(tok)
                deltas, _shown = cleaned_deltas(raw)
                prev = "".join(parts)
                whole = "".join(deltas)
                delta = whole[len(prev):] if whole.startswith(prev) else whole
                if delta:
                    parts.append(delta); emit(delta)
            reply = clean("".join(raw)) or "One second, I missed that."
            if not parts: emit(reply)
        except Exception:
            log.warning("llm stream failed")
            reply = clean("".join(parts)) or "One second, I missed that."
            if not parts: emit(reply)
        save_turn(cid, text, reply)
    meta["ms"] = round((time.time() - t0) * 1000); log.info("cid=%s %s", cid[:12], {k: meta[k] for k in meta if k != "result"})
    return reply, meta
def _sse(rid, now, model, content=None, finish=None, role=None):
    delta = {}
    if role: delta["role"] = role
    if content: delta["content"] = content
    return "data: " + json.dumps({"id": rid, "object": "chat.completion.chunk", "created": now, "model": model,
           "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}) + "\n\n"
def stream_events(text, cid, model="meccanoid"):
    """SSE lines for a streamed reply. Always ends with a final chunk and [DONE], including on error."""
    rid, now = "chatcmpl-" + uuid.uuid4().hex[:12], int(time.time())
    q = queue.Queue()
    def run():
        try: answer(text, cid, on_token=q.put)
        except Exception: log.warning("answer failed")
        finally: q.put(None)
    threading.Thread(target=run, daemon=True).start()
    yield _sse(rid, now, model, role="assistant")
    try:
        while True:
            tok = q.get(timeout=30)
            if tok is None: break
            if tok: yield _sse(rid, now, model, content=tok)
    finally:
        yield _sse(rid, now, model, finish="stop")
        yield "data: [DONE]\n\n"

def load_chat_knobs():
    """One read at brain startup for a one-shot chat roast. A restart picks up those two sliders."""
    import settings, roast
    try: s = settings.all_settings()
    except Exception: s = settings.defaults()
    roast.begin(s["roast_profanity"], s["roast_use_llm"])
    return s
@app.on_event("startup")
def _chat_knobs():
    try: load_chat_knobs()
    except Exception: log.warning("chat knobs unavailable, defaults")
@app.post("/map/segments")
async def map_segments(req: Request):
    import room_map
    body = await req.json()
    room_map.MAP.add(body.get("segments") or [])
    return {"ok": True}
@app.post("/map/reset")
def map_reset():
    import room_map
    room_map.MAP.reset()
    return {"ok": True}
@app.get("/patrol/latest.jpg")
def patrol_jpg():
    p = os.path.join(HERE, "patrol-latest.jpg")
    if not os.path.exists(p): raise HTTPException(404, "no snapshot yet")
    return Response(open(p, "rb").read(), media_type="image/jpeg")
@app.get("/map.png")
def map_png():
    import room_map
    return Response(room_map.MAP.png(), media_type="image/png")
@app.get("/health")
def health():
    def ok(url, t=1.5):
        try: return cli.get(url, timeout=t).status_code == 200
        except Exception: return False
    return {"ok": True, "model": MODEL, "ollama": ok(OLLAMA + "/api/tags"), "grok_key": bool(XAI_KEY),
            "safety": ok(SAFETY + "/state"), "v1": ok(V1 + "/health"), "dry_tools": DRY}
@app.get("/settings")
def get_settings():
    """One Home Assistant read for the caller. The Pi explorer calls this once per explore cycle."""
    import settings
    values = settings.all_settings()
    if COGNITION is None or not INTERACTION_TOKEN:
        return values
    return {**values, "cognitive_navigation_events": True}

COGNITIVE_STOP = threading.Event()


def _observe_cognition():
    from cognitive_core import poll_world
    follow_url = C.get("COGNITIVE_FOLLOW_URL", "http://127.0.0.1:8790/follow_hint")

    def follow():
        response = cli.get(follow_url, timeout=0.25)
        response.raise_for_status()
        return response.json()

    voices, motion_state = OBSERVERS
    while not COGNITIVE_STOP.is_set():
        try:
            poll_world(COGNITION.world, voices, motion_state, follow)
            COGNITION.tick(INTERACTIONS)
        except Exception as error:
            log.warning("Cognitive observation unavailable (%s)", type(error).__name__)
        COGNITIVE_STOP.wait(1)


@app.on_event("startup")
def _start_cognition():
    if COGNITION is not None:
        COGNITIVE_STOP.clear()
        app.state.cognitive_worker = threading.Thread(target=_observe_cognition, daemon=True, name="cognitive-observer")
        app.state.cognitive_worker.start()


@app.on_event("shutdown")
def _stop_cognition():
    COGNITIVE_STOP.set()
    worker = getattr(app.state, "cognitive_worker", None)
    if worker is not None:
        worker.join(timeout=2)


def _local(req):
    return req.client is not None and req.client.host in ("127.0.0.1", "::1")


def _producer_auth(req, token):
    header = req.headers.get("authorization", "").encode()
    if not token or not hmac.compare_digest(header, ("Bearer " + token).encode()):
        raise HTTPException(401, "producer token required")


@app.get("/expression")
def expression():
    if COGNITION is None:
        now = time.time()
        return JSONResponse({"schema_version": 1, "activity": "idle", "expression": "neutral", "intensity": 0.0,
                             "attention_target": None, "gaze": None, "observed_at": now, "expires_at": now + 1},
                            headers={"Cache-Control": "no-store"})
    return JSONResponse(COGNITION.world.expression(COGNITION.quiet_after), headers={"Cache-Control": "no-store"})


@app.get("/cognitive/status")
def cognitive_status(req: Request):
    auth(req)
    result = COGNITION.status(working_count(), INTERACTIONS is not None) if COGNITION else {"enabled": False}
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@app.post("/cognitive/observations/sentry")
def observe_sentry(req: Request, body: dict):
    if COGNITION is None:
        raise HTTPException(404, "cognitive core disabled")
    if not _local(req):
        raise HTTPException(403, "source must be local")
    _producer_auth(req, INTERACTION_TOKEN or BRAIN_TOKEN)
    observed = COGNITION.observe_camera(body)
    result = {"observed": observed}
    if body.get("mode") == "explore" and INTERACTIONS is not None:
        result["allow_quip"] = observed and COGNITION.allow_vision_quip()
    return result


@app.post("/cognitive/observations/explorer")
def observe_explorer(req: Request, body: dict):
    if COGNITION is None:
        raise HTTPException(404, "cognitive core disabled")
    _producer_auth(req, INTERACTION_TOKEN)
    return {"observed": COGNITION.observe_navigation(body)}


@app.post("/interaction/offer")
def interaction_offer(req: Request, body: dict):
    # A speech-only credential. The LAN producer may submit Explore commentary only.
    if INTERACTIONS is None:
        raise HTTPException(404, "interaction director disabled")
    _producer_auth(req, INTERACTION_TOKEN)
    source = body.get("source")
    if source != "explore_talk" and not _local(req):
        raise HTTPException(403, "source must be local")
    if source in ("sentry_scene", "recovery_help", "recovery_success"):
        raise HTTPException(403, "internal source")
    args = (source, body.get("text"), body.get("voice"), body.get("event_id"), body.get("ttl_s"))
    pending = source == "greeting" and body.get("pending") is True
    if pending and (not isinstance(args[3], str) or not re.fullmatch(r"[0-9a-f]{32}", args[3])):
        raise HTTPException(400, "invalid greeting id")
    if COGNITION is not None:
        kind = "recovered" if source == "explore_talk" and body.get("kind") == "recovered" else None
        return COGNITION.admit(INTERACTIONS, *args, kind=kind, pending=pending).response()
    return INTERACTIONS.admit(*args).response()

@app.get("/v1/models")
def models(req: Request):
    auth(req); return {"object": "list", "data": [{"id": "meccanoid", "object": "model"}, {"id": "meccanoid-local", "object": "model"}]}
@app.post("/tools/{name}")
async def tool_call(name: str, req: Request):
    auth(req)
    if name not in TOOLS: raise HTTPException(404, "unknown tool")
    args = (await req.json()) if (await req.body()) else {}
    reply, res = TOOLS[name](**args); return {"reply": reply, "result": res}
@app.post("/v1/chat/completions")
async def chat(req: Request):
    auth(req); d = await req.json()
    msgs = d.get("messages") or []; user_msgs = [m for m in msgs if m.get("role") == "user"]
    text = user_msgs[-1]["content"] if user_msgs else ""
    if isinstance(text, list): text = " ".join(p.get("text", "") for p in text if isinstance(p, dict))
    cid = req.headers.get("x-conversation-id") or d.get("user") or "default"
    text = str(text)
    rid, now, model = "chatcmpl-" + uuid.uuid4().hex[:12], int(time.time()), d.get("model", "meccanoid")
    if d.get("stream"):
        return StreamingResponse(stream_events(text, cid, model), media_type="text/event-stream")
    reply, meta = answer(text, cid)
    return JSONResponse({"id": rid, "object": "chat.completion", "created": now, "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": reply}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}, "x_meccanoid": {k: meta[k] for k in ("route", "ms") if k in meta}})
