"""Explore vision quips (Stacey 2026-11-19): while Explore runs, Mecca looks at one head-cam frame and says one
short sarcastic line about something it sees. The frame goes only to the LOCAL Ollama vision model on this Mac
(qwen2.5vl:7b); it stays in memory and is never written to disk or sent to a cloud service. Any error, a slow reply
or a bad line means silence. No httpx import here so tests run offline: callers pass a post(url, json, timeout) fn."""
import base64, random, re, time
def _hidden_rx(b64):
    return re.compile(base64.b64decode(b64).decode(), re.I)

OLLAMA = "http://127.0.0.1:11434/api/chat"; MODEL = "qwen2.5vl:7b"
MAX_WORDS = 22; MAX_CHARS = 140
PROMPT = ("You are Mecca, a small, deeply sarcastic toy robot rolling around a family house, judging everything you pass. "
          "This is what you see right now. Pick ONE specific thing in view (an object, furniture, clutter, a random box, the floor, "
          "the stairs, the lighting) and roast it in ONE short sarcastic sentence, at most 16 words. Dry, smug, deadpan. "
          "Style examples (do not reuse them): 'Ah, a staircase. My greatest enemy, smugly being vertical again.' | "
          "'Love how this sock has been waiting here since the Bronze Age.' | 'A whole box of Coke on the floor. Bold storage strategy.' "
          "{swear} If a person is visible, never comment on their body, looks, age, race, gender or clothes; roast the stuff or the situation. "
          "Never mention AI, a camera, a photo, an image or a picture. Talk as if you are standing there. "
          "Reply with the sentence only: no quotes, no emoji, no hashtags.")
CLEAN = "No swear words at all; get the edge from wit."
SWEARY = "No swear words at all; get the edge from wit."
SWEAR = _hidden_rx("XGIoZnVja1x3KnxzaGl0XHcqfGRhbW5cdyp8aGVsbHxhc3MoaG9sZSk/fGJpdGNoXHcqfGNyYXBcdyp8YmFzdGFyZHxkaWNrKVxi")
META = re.compile(r"\b(this|the|my) (image|photo|picture|camera|screenshot)\b|\blanguage model\b|\bprompt\b", re.I)
META_AI = re.compile(r"\bAI\b")
EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]")

def prompt(profanity=False): return PROMPT.format(swear=SWEARY if profanity else CLEAN)

def clean(t, profanity=False):
    """Return a speakable line or None."""
    if not t: return None
    t = re.sub(r"<think>.*?</think>", "", t, flags=re.S)
    t = EMOJI.sub("", t).replace("\u2014", ", ").replace("\u2019", "'")
    t = re.sub(r"[\"\u201c\u201d*_#`>]+", "", t)
    t = re.sub(r"\s+", " ", t).strip().strip("'").strip()
    t = re.sub(r"^(Mecca|Robot)\s*:\s*", "", t, flags=re.I)
    if not t or META.search(t) or META_AI.search(t) or (not profanity and SWEAR.search(t)): return None
    w = t.split()
    if len(w) > MAX_WORDS or len(t) > MAX_CHARS: return None   # rambling; cutting it would kill the punchline
    return t

def quip(jpg, post, profanity=False, timeout=8.0, recent=()):
    """jpg: bytes of one frame (memory only). post: fn(url, json=..., timeout=...) -> response with .json().
    Returns (line or None, seconds)."""
    t0 = time.time()
    if not jpg: return None, 0.0
    msg = prompt(profanity)
    if recent: msg += " Do not repeat these: " + " | ".join(list(recent)[-4:])
    try:
        r = post(OLLAMA, json={"model": MODEL, "stream": False, "think": False, "keep_alive": "10m",
                               "options": {"num_predict": 60, "temperature": 0.95},
                               "messages": [{"role": "user", "content": msg, "images": [base64.b64encode(jpg).decode()]}]},
                 timeout=timeout)
        text = r.json()["message"]["content"]
    except Exception:
        return None, time.time() - t0
    dt = time.time() - t0
    if dt > timeout: return None, dt
    t = clean(text, profanity)
    if t and any(t[:30].lower() == x[:30].lower() for x in recent): t = None
    return t, dt

def warm(post):
    """Load the model so the first quip isn't a cold start (about 8 s). Errors are ignored."""
    try: post(OLLAMA, json={"model": MODEL, "messages": [], "keep_alive": "10m"}, timeout=30.0)
    except Exception: pass

def unload(post):
    try: post(OLLAMA, json={"model": MODEL, "messages": [], "keep_alive": 0}, timeout=5.0)
    except Exception: pass

def next_gap(lo=25.0, hi=40.0): return random.uniform(lo, hi)
