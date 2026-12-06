"""File-to-service map and LF payload rules for one-step deploy.

One table, TABLE, is the only place a repo path is tied to a device path and
the service that must restart. Payloads come from `git show REV:path` (the git
blob). The CRLF working tree on my-windows-pc is never hashed and never copied.
"""
from __future__ import annotations

import hashlib
import re
import subprocess

# repo path, target, path under $HOME, services, kind
# kind "code": Pi `systemctl --user restart` or Mac `launchctl kickstart -k`
# kind "plist": copy to LaunchAgents, then bootout + bootstrap (kickstart does
#   not reload a changed plist)
# kind "manual": copy only. p2hw.py moves hardware and is never started.
# Pi user units (ssh pi5, user admin). motion-safety comes up idle/ready.
# Mac labels are launchd ids. Imports decide extra restarts:
#   settings/roast/gestures: brain-v2 and sentry
#   follow.py is the depth service's follow vision (depth_steer imports it)
#   patrol.py and quips.py are imported by sentry.py
TABLE = (
    ("pi/explorer.py", "pi", "safety/explorer.py", ("meccanoid-explorer",), "code"),
    ("pi/follow_steer.py", "pi", "safety/follow_steer.py", ("meccanoid-explorer",), "code"),
    ("pi/trim_cal.py", "pi", "safety/trim_cal.py", ("meccanoid-explorer",), "code"),
    ("pi/explore_navigation.py", "pi", "safety/explore_navigation.py", ("meccanoid-explorer",), "code"),
    ("pi/recovery_trace.py", "pi", "safety/recovery_trace.py", ("meccanoid-explorer",), "code"),
    ("pi/explore_arms.py", "pi", "safety/explore_arms.py", ("meccanoid-explorer",), "code"),
    ("pi/explore_talk.py", "pi", "safety/explore_talk.py", ("meccanoid-explorer",), "code"),
    ("pi/safety.py", "pi", "safety/safety.py", ("motion-safety",), "code"),
    ("pi/limits.py", "pi", "safety/limits.py", ("motion-safety",), "code"),
    ("pi/p2test.py", "pi", "safety/p2test.py", (), "manual"),
    ("pi/p2hw.py", "pi", "safety/p2hw.py", (), "manual"),
    ("pi/vision/cam_server.py", "pi", "meccanoid/body/vision/cam_server.py", ("meccanoid-cam", "meccanoid-cam-floor"), "code"),
    ("pi/vision/cams.py", "pi", "meccanoid/body/vision/cams.py", ("meccanoid-cam", "meccanoid-cam-floor"), "code"),
    ("pi/voice/audio_metrics.py", "pi", "safety/audio_metrics.py", ("meccanoid-audio-select",), "code"),
    ("pi/voice/audio_select.py", "pi", "safety/audio_select.py", ("meccanoid-audio-select",), "code"),
    ("pi/flight_watch.py", "pi", "safety/flight_watch.py", ("meccanoid-flight-watch",), "code"),
    ("pi/gamepad.py", "pi", "safety/gamepad.py", ("meccanoid-gamepad",), "code"),
    ("mac/brain_v2.py", "mac", "meccanoid-brain-v2/brain_v2.py", ("com.barnettlabs.meccanoid-brain-v2",), "code"),
    ("mac/cognitive_core.py", "mac", "meccanoid-brain-v2/cognitive_core.py", ("com.barnettlabs.meccanoid-brain-v2",), "code"),
    ("mac/cognitive_memory.py", "mac", "meccanoid-brain-v2/cognitive_memory.py", ("com.barnettlabs.meccanoid-brain-v2",), "code"),
    ("mac/cognitive_world.py", "mac", "meccanoid-brain-v2/cognitive_world.py", ("com.barnettlabs.meccanoid-brain-v2",), "code"),
    ("mac/cognitive_scene.py", "mac", "meccanoid-brain-v2/cognitive_scene.py", ("com.barnettlabs.meccanoid-sentry",), "code"),
    ("mac/interaction_director.py", "mac", "meccanoid-brain-v2/interaction_director.py", ("com.barnettlabs.meccanoid-brain-v2",), "code"),
    ("mac/settings.py", "mac", "meccanoid-brain-v2/settings.py", ("com.barnettlabs.meccanoid-brain-v2", "com.barnettlabs.meccanoid-sentry"), "code"),
    ("mac/room_map.py", "mac", "meccanoid-brain-v2/room_map.py", ("com.barnettlabs.meccanoid-brain-v2",), "code"),
    ("mac/roast.py", "mac", "meccanoid-brain-v2/roast.py", ("com.barnettlabs.meccanoid-brain-v2", "com.barnettlabs.meccanoid-sentry"), "code"),
    ("mac/gestures.py", "mac", "meccanoid-brain-v2/gestures.py", ("com.barnettlabs.meccanoid-brain-v2", "com.barnettlabs.meccanoid-sentry"), "code"),
    ("mac/depth_steer.py", "mac", "meccanoid-brain-v2/depth_steer.py", ("com.barnettlabs.meccanoid-depth",), "code"),
    ("mac/depth_core.py", "mac", "meccanoid-brain-v2/depth_core.py", ("com.barnettlabs.meccanoid-depth",), "code"),
    ("mac/floor_hint.py", "mac", "meccanoid-brain-v2/floor_hint.py", ("com.barnettlabs.meccanoid-depth",), "code"),
    ("mac/dell_floor.py", "mac", "meccanoid-brain-v2/dell_floor.py", ("com.barnettlabs.meccanoid-depth",), "code"),
    ("mac/dell_motion.py", "mac", "meccanoid-brain-v2/dell_motion.py", ("com.barnettlabs.meccanoid-depth",), "code"),
    ("mac/motion_check.py", "mac", "meccanoid-brain-v2/motion_check.py", ("com.barnettlabs.meccanoid-depth",), "code"),
    ("mac/follow.py", "mac", "meccanoid-brain-v2/follow.py", ("com.barnettlabs.meccanoid-depth",), "code"),
    ("mac/sentry.py", "mac", "meccanoid-brain-v2/sentry.py", ("com.barnettlabs.meccanoid-sentry",), "code"),
    ("mac/patrol.py", "mac", "meccanoid-brain-v2/patrol.py", ("com.barnettlabs.meccanoid-sentry",), "code"),
    ("mac/quips.py", "mac", "meccanoid-brain-v2/quips.py", ("com.barnettlabs.meccanoid-sentry",), "code"),
    ("mac/camstream.py", "mac", "meccanoid-brain-v2/camstream.py", ("com.barnettlabs.meccanoid-sentry",), "code"),
    ("mac/shadow_log.py", "mac", "meccanoid-brain-v2/shadow_log.py", ("com.barnettlabs.meccanoid-sentry",), "code"),
    ("social_core/__init__.py", "mac", "meccanoid-brain-v2/social_core/__init__.py", ("com.barnettlabs.meccanoid-sentry", "com.barnettlabs.meccanoid-brain-v2"), "code"),
    ("social_core/greetings.py", "mac", "meccanoid-brain-v2/social_core/greetings.py", ("com.barnettlabs.meccanoid-sentry", "com.barnettlabs.meccanoid-brain-v2"), "code"),
    ("social_core/speech.py", "mac", "meccanoid-brain-v2/social_core/speech.py", ("com.barnettlabs.meccanoid-brain-v2",), "code"),
    ("mac/hb_sender.py", "mac", "meccanoid-brain-v2/hb_sender.py", ("com.barnettlabs.meccanoid-hb",), "code"),
    ("mac/state_pub.py", "mac", "meccanoid-brain-v2/state_pub.py", ("com.barnettlabs.meccanoid-state-pub",), "code"),
    ("mac/view3d.py", "mac", "meccanoid-brain-v2/view3d.py", (), "manual"),
    ("mac/com.barnettlabs.meccanoid-brain-v2.plist", "mac", "Library/LaunchAgents/com.barnettlabs.meccanoid-brain-v2.plist", ("com.barnettlabs.meccanoid-brain-v2",), "plist"),
    ("mac/com.barnettlabs.meccanoid-depth.plist", "mac", "Library/LaunchAgents/com.barnettlabs.meccanoid-depth.plist", ("com.barnettlabs.meccanoid-depth",), "plist"),
    ("mac/com.barnettlabs.meccanoid-sentry.plist", "mac", "Library/LaunchAgents/com.barnettlabs.meccanoid-sentry.plist", ("com.barnettlabs.meccanoid-sentry",), "plist"),
    ("mac/com.barnettlabs.meccanoid-hb.plist", "mac", "Library/LaunchAgents/com.barnettlabs.meccanoid-hb.plist", ("com.barnettlabs.meccanoid-hb",), "plist"),
    ("mac/com.barnettlabs.meccanoid-state-pub.plist", "mac", "Library/LaunchAgents/com.barnettlabs.meccanoid-state-pub.plist", ("com.barnettlabs.meccanoid-state-pub",), "plist"),
)

# Copied next to the Mac run dir only so settings_setup.py can import ws.py.
# They are not launchd jobs. settings_setup.py backs up the HA dashboard itself.
HA_TOOL_FILES = (
    ("ha/settings_setup.py", "meccanoid-brain-v2/ha_tools/settings_setup.py"),
    ("ha/chat_setup.py", "meccanoid-brain-v2/ha_tools/chat_setup.py"),
    ("ha/ws.py", "meccanoid-brain-v2/ha_tools/ws.py"),
)

PI_SERVICE_ORDER = ("motion-safety", "meccanoid-cam", "meccanoid-cam-floor", "meccanoid-explorer", "meccanoid-audio-select", "meccanoid-flight-watch", "meccanoid-gamepad")
MAC_SERVICE_ORDER = (
    "com.barnettlabs.meccanoid-depth",
    "com.barnettlabs.meccanoid-sentry",
    "com.barnettlabs.meccanoid-hb",
    "com.barnettlabs.meccanoid-state-pub",
    "com.barnettlabs.meccanoid-brain-v2",
)
MAC_HTTP = (
    ("v1_health", "http://127.0.0.1:8765/health"),
    ("settings", "http://127.0.0.1:8775/settings"),
    ("floor_hint", "http://127.0.0.1:8790/floor_hint"),
)
PI_DEPLOYED = "safety/.deployed"
MAC_DEPLOYED = "meccanoid-brain-v2/.deployed"
HA_DEPLOYED = "meccanoid-brain-v2/ha_tools/.deployed"
ESTOP_WARNING = (
    "restarting motion-safety comes up idle/ready with wheels stopped. "
    "The robot will not drive until a new command."
)
WIN_DEPLOY = r"powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\YOUR_USER\meccanoid\repo\scripts\win\deploy.ps1"
MAC_DEPLOY = "~/src/meccanoid-brain/scripts/mac/deploy.sh"
WIN_HA_CONFIG = r"C:\Users\YOUR_USER\meccanoid\ha-config"
WIN_HA_PYTHON = r"C:\Users\YOUR_USER\meccanoid\ha-config\.venv\Scripts\python.exe"
_BAK = re.compile(r"^(?P<dest>.+)\.bak-(?P<stamp>\d{8}-\d{4})-(?P<short>[0-9a-f]{4,40})$")
_SHA = re.compile(r"^[0-9a-f]{7,40}$")


def bytes_to_deploy(blob: bytes) -> bytes:
    """LF bytes from a git blob. CR is stripped so a CRLF pipe cannot ship."""
    return blob.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def select_payload(blob: bytes, working_tree: bytes | None = None) -> bytes:
    """Deploy the git blob. working_tree is ignored (my-windows-pc checkout is CRLF)."""
    del working_tree
    return bytes_to_deploy(blob)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def git_show_bytes(repo: str, rev: str, path: str) -> bytes:
    """Raw `git show REV:path` bytes, with autocrlf forced off, then LF."""
    proc = subprocess.run(
        ["git", "-c", "core.autocrlf=false", "-c", "core.eol=lf", "show", f"{rev}:{path}"],
        cwd=repo,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace").strip()
        raise RuntimeError(f"git show {rev}:{path} failed: {err}")
    return bytes_to_deploy(proc.stdout)


def is_secret(path: str) -> bool:
    name = path.replace("\\", "/").rstrip("/").split("/")[-1]
    if name == "secrets.env":
        return True
    if name == ".env" or (name.endswith(".env") and not name.endswith(".env.example")):
        return True
    return "secrets.env" in path.replace("\\", "/")


def table_by_repo() -> dict:
    out = {}
    for row in TABLE:
        out.setdefault(row[0], []).append(row)
    return out


def live_repo_paths() -> list[str]:
    return [row[0] for row in TABLE]


def _ordered(names: set, order: tuple) -> list:
    return [n for n in order if n in names] + sorted(names.difference(order))


def paths_from_name_status(text: str) -> tuple[list[str], list[str]]:
    """Parse `git diff --name-status FROM TO`. Renames keep the new path."""
    changed, deleted = [], []
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        code = parts[0][:1]
        if code == "D":
            deleted.append(parts[-1])
        else:
            changed.append(parts[-1])
    return changed, deleted


def ha_should_run(paths: list[str]) -> bool:
    for path in paths:
        if is_secret(path):
            continue
        if path == "mac/settings.py" or path.startswith("ha/"):
            return True
    return False


def plan_changes(paths: list[str], deleted: list[str] | None = None) -> dict:
    """Map changed repo paths onto Pi, Mac, and whether HA setup runs."""
    by_repo = table_by_repo()
    selected = {"pi": [], "mac": []}
    skipped = []
    ignored = []
    warnings = []
    seen = set()
    for path in paths:
        norm = path.replace("\\", "/")
        if norm in seen:
            continue
        seen.add(norm)
        if is_secret(norm):
            skipped.append(norm)
            warnings.append(f"refusing {norm}; secrets stay on the device")
            continue
        rows = by_repo.get(norm)
        if rows:
            for row in rows:
                selected[row[1]].append(row)
            continue
        if norm.startswith("pi/systemd/"):
            skipped.append(norm)
            warnings.append(
                f"{norm} is not installed by deploy. Copy it to ~/.config/systemd/user/ and run systemctl --user daemon-reload"
            )
            continue
        if norm.startswith("ha/"):
            continue
        ignored.append(norm)
    for path in deleted or []:
        if path in by_repo or path.startswith("ha/"):
            warnings.append(f"{path} was deleted in git; the live file was left in place")
    targets = {}
    for target, rows in selected.items():
        order = PI_SERVICE_ORDER if target == "pi" else MAC_SERVICE_ORDER
        kick, boot = set(), set()
        for repo, _tgt, dest, services, kind in rows:
            if kind == "plist":
                boot.update(services)
            elif kind == "code":
                kick.update(services)
        kick -= boot
        notes = []
        for repo, _tgt, _dest, _services, kind in rows:
            if kind == "manual":
                notes.append(f"{repo} copied only; not started")
        warnings_t = list(notes)
        if "motion-safety" in kick:
            warnings_t.append(ESTOP_WARNING)
        targets[target] = {
            "files": [
                {"repo": repo, "dest": dest, "services": list(services), "kind": kind}
                for repo, _tgt, dest, services, kind in rows
            ],
            "services": _ordered(kick | boot, order),
            "kick": _ordered(kick, order),
            "boot": _ordered(boot, order),
            "warnings": warnings_t,
        }
    return {
        "pi": targets.get("pi") or _empty_target(),
        "mac": targets.get("mac") or _empty_target(),
        "ha": {"run": ha_should_run(paths)},
        "skipped": skipped,
        "ignored": ignored,
        "warnings": warnings,
    }


def _empty_target() -> dict:
    return {"files": [], "services": [], "kick": [], "boot": [], "warnings": []}


def parse_deployed(text: str) -> dict:
    """Read a .deployed file. A bare sha from a hand edit is accepted."""
    out = {"sha": None, "prev": None, "stamp": None, "short": None}
    raw = (text or "").strip()
    if not raw:
        return out
    if _SHA.fullmatch(raw):
        out["sha"] = raw
        return out
    for line in raw.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[0] in out:
            out[parts[0]] = None if parts[1].strip() in ("-", "") else parts[1].strip()
    return out


def format_deployed(sha: str, prev: str | None, stamp: str, short: str) -> str:
    prev_s = prev if prev else "-"
    return f"sha {sha}\nprev {prev_s}\nstamp {stamp}\nshort {short}\n"


def latest_bak_set(paths: list[str]) -> list[tuple[str, str]]:
    """Newest stamp+short across bak paths, and every file in that set."""
    groups = {}
    for path in paths:
        norm = path.replace("\\", "/")
        match = _BAK.match(norm)
        if not match:
            continue
        key = (match.group("stamp"), match.group("short"))
        groups.setdefault(key, []).append((match.group("dest"), norm))
    if not groups:
        return []
    return groups[max(groups)]


def redact(text: str) -> str:
    """Strip token-shaped text. Hashes and service names stay."""
    if not text:
        return ""
    text = re.sub(r"(?i)(authorization:\s*bearer\s+)\S+", r"\1[redacted]", text)
    text = re.sub(r"(?i)(bearer\s+)\S+", r"\1[redacted]", text)
    text = re.sub(
        r"(?i)((?:HA_PUB_TOKEN|HA_TOKEN|ACCESS_TOKEN|API_KEY|PASSWORD|SECRET)[\"']?\s*[=:]\s*)[\"']?[^\s\"',}]+",
        r"\1[redacted]",
        text,
    )
    return text


def rollback_command(windows: bool) -> str:
    return (WIN_DEPLOY if windows else MAC_DEPLOY) + " rollback"


def deploy_command(windows: bool) -> str:
    return WIN_DEPLOY if windows else MAC_DEPLOY


def _bash_sq(value: str) -> str:
    return "'" + value.replace("'", "'\\''") + "'"


def _home_word(rel: str) -> str:
    """Double-quoted $HOME path so the remote shell expands HOME."""
    rel = rel.replace("\\", "/").lstrip("/")
    if not re.fullmatch(r"[A-Za-z0-9_./-]+", rel) or ".." in rel.split("/"):
        raise ValueError("unsafe deploy path: " + rel)
    return '"$HOME/' + rel + '"'


def render_apply_script(job: dict) -> str:
    """One bash script: backup, write LF bytes, check sha256, restart, health."""
    lines = [
        "#!/bin/bash",
        "set -u",
        "set -o pipefail",
        "fail=0",
        "CHANGED_DESTS=' '",
        "mark_changed() { CHANGED_DESTS=\"$CHANGED_DESTS$1 \"; }",
        "dest_changed() {",
        "  case \"$CHANGED_DESTS\" in",
        "    *\" $1 \"*) return 0;;",
        "  esac",
        "  return 1",
        "}",
        "install_one() {",
        "  if [ \"$fail\" != 0 ]; then return; fi",
        "  dest=$1; b64=$2; want=$3; bak=$4",
        "  case \"$dest\" in",
        "    *secrets.env|*.env) echo \"REFUSE $dest\"; fail=1; return;;",
        "  esac",
        "  mkdir -p \"$(dirname \"$dest\")\" || { echo \"WRITE_FAIL $dest\"; fail=1; return; }",
        "  if [ -f \"$dest\" ]; then",
        "    cur=$(python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],\"rb\").read()).hexdigest())' \"$dest\") || { echo \"HASH_MISMATCH $dest\"; fail=1; return; }",
        "    if [ \"$cur\" = \"$want\" ]; then echo \"UNCHANGED $dest $cur\"; return; fi",
        "    cp -a \"$dest\" \"$bak\" || { echo \"BACKUP_FAIL $dest\"; fail=1; return; }",
        "  else",
        "    bak='-'",
        "  fi",
        "  printf '%s' \"$b64\" | python3 -c 'import base64,sys,pathlib; pathlib.Path(sys.argv[1]).write_bytes(base64.b64decode(sys.stdin.buffer.read()))' \"$dest.new\" || { echo \"WRITE_FAIL $dest\"; fail=1; return; }",
        "  got=$(python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],\"rb\").read()).hexdigest())' \"$dest.new\") || { echo \"HASH_MISMATCH $dest\"; fail=1; return; }",
        "  if [ \"$got\" != \"$want\" ]; then",
        "    echo \"HASH_MISMATCH $dest\"",
        "    rm -f \"$dest.new\"",
        "    if [ \"$bak\" != '-' ] && [ -f \"$bak\" ]; then cp -a \"$bak\" \"$dest\"; fi",
        "    fail=1",
        "    return",
        "  fi",
        "  mv -f \"$dest.new\" \"$dest\" || { echo \"WRITE_FAIL $dest\"; fail=1; return; }",
        "  mark_changed \"$dest\"",
        "  echo \"FILE $dest $got $bak\"",
        "}",
        "write_deployed() {",
        "  dfile=$1",
        "  mkdir -p \"$(dirname \"$dfile\")\"",
        "  printf '%s\\n' \"sha $2\" \"prev $3\" \"stamp $4\" \"short $5\" > \"$dfile\"",
        "  echo \"DEPLOYED $dfile\"",
        "}",
    ]
    if job.get("kind") == "pi":
        lines += [
            "export XDG_RUNTIME_DIR=\"${XDG_RUNTIME_DIR:-/run/user/$(id -u)}\"",
            "export DBUS_SESSION_BUS_ADDRESS=\"${DBUS_SESSION_BUS_ADDRESS:-unix:path=$XDG_RUNTIME_DIR/bus}\"",
        ]
    for item in job.get("files") or []:
        lines.append(
            "install_one "
            + _home_word(item["dest"])
            + " "
            + _bash_sq(item["b64"])
            + " "
            + _bash_sq(item["sha256"])
            + " "
            + _home_word(item["dest"] + ".bak-" + job["stamp"] + "-" + job["short"])
        )
    lines.append('if [ "$fail" != 0 ]; then echo "FAIL 1"; exit 1; fi')
    lines.append("did_restart=0")
    for svc in job.get("services") or []:
        lines.append("need=0")
        for dest in svc["dests"]:
            lines.append("if dest_changed " + _home_word(dest) + "; then need=1; fi")
        lines.append('if [ "$need" = 1 ]; then')
        name = svc["name"]
        if job.get("kind") == "pi":
            lines.append("  if systemctl --user restart " + _bash_sq(name) + "; then")
            lines.append('    echo "RESTARTED ' + name + '"')
            lines.append("    did_restart=1")
            lines.append("  else")
            lines.append('    echo "RESTART_FAIL ' + name + '"')
            lines.append("    fail=1")
            lines.append("  fi")
            lines.append("  st=$(systemctl --user is-active " + _bash_sq(name) + " || true)")
            lines.append('  echo "HEALTH ' + name + ' ${st:-unknown}"')
            lines.append('  if [ "$st" != "active" ]; then fail=1; fi')
            if name == "motion-safety":
                lines.append('  echo "WARNING ' + ESTOP_WARNING + '"')
        elif svc.get("kind") == "boot":
            lines.append("  uid=$(id -u)")
            lines.append('  launchctl bootout "gui/${uid}/' + name + '" >/dev/null 2>&1 || true')
            lines.append(
                '  if launchctl bootstrap "gui/${uid}" "$HOME/Library/LaunchAgents/'
                + name
                + '.plist"; then'
            )
            lines.append('    echo "RESTARTED ' + name + '"')
            lines.append("    did_restart=1")
            lines.append("  else")
            lines.append('    echo "RESTART_FAIL ' + name + '"')
            lines.append("    fail=1")
            lines.append("  fi")
        else:
            lines.append("  uid=$(id -u)")
            lines.append('  if launchctl kickstart -k "gui/${uid}/' + name + '"; then')
            lines.append('    echo "RESTARTED ' + name + '"')
            lines.append("    did_restart=1")
            lines.append("  else")
            lines.append('    echo "RESTART_FAIL ' + name + '"')
            lines.append("    fail=1")
            lines.append("  fi")
        lines.append("fi")
    if job.get("kind") == "mac" and (job.get("services") or []):
        lines.append('if [ "$fail" = 0 ] && [ "$did_restart" = 1 ]; then')
        for http_name, url in MAC_HTTP:
            lines += [
                "  code=000; ok=0; try=0",
                "  while [ \"$try\" -lt 8 ]; do",
                "    code=$(curl -s -o /dev/null -m 3 -w '%{http_code}' "
                + _bash_sq(url)
                + " || true)",
                "    if [ \"$code\" = 200 ]; then ok=1; break; fi",
                "    try=$((try + 1)); sleep 1",
                "  done",
                "  echo \"HTTP " + http_name + " ${code:-000}\"",
                "  if [ \"$ok\" != 1 ]; then fail=1; fi",
            ]
        lines.append("fi")
    lines.append('if [ "$fail" != 0 ]; then echo "FAIL 1"; exit 1; fi')
    if job.get("deployed"):
        prev = job.get("prev") or "-"
        lines.append(
            "write_deployed "
            + _home_word(job["deployed"])
            + " "
            + _bash_sq(job["sha"])
            + " "
            + _bash_sq(prev)
            + " "
            + _bash_sq(job["stamp"])
            + " "
            + _bash_sq(job["short"])
        )
    lines.append('if [ "$fail" != 0 ]; then echo "FAIL 1"; exit 1; fi')
    lines.append('echo "FAIL 0"')
    script = "\n".join(lines) + "\n"
    return script.replace("\r\n", "\n").replace("\r", "\n")


def services_for_files(target: str, dests: list[str]) -> list[dict]:
    """Restart entries for dests that changed, plist rows separate from code."""
    order = PI_SERVICE_ORDER if target == "pi" else MAC_SERVICE_ORDER
    wanted = set(dests)
    kick, boot = {}, {}
    for _repo, tgt, dest, services, kind in TABLE:
        if tgt != target or dest not in wanted:
            continue
        bucket = boot if kind == "plist" else kick
        if kind == "manual":
            continue
        for name in services:
            bucket.setdefault(name, [])
            if dest not in bucket[name]:
                bucket[name].append(dest)
    for name in list(kick):
        if name in boot:
            boot[name] = list(dict.fromkeys(boot[name] + kick.pop(name)))
    out = []
    names = _ordered(set(kick) | set(boot), order)
    for name in names:
        if name in boot:
            out.append({"name": name, "kind": "boot", "dests": boot[name]})
        else:
            out.append({"name": name, "kind": "kick", "dests": kick[name]})
    return out


def copy_ha_settings(config_dir, payload: bytes, stamp: str, short: str) -> dict:
    """Write repo mac/settings.py into the HA config dir before settings_setup.py.

    settings_setup.py imports settings from MECCANOID_CONFIG_DIR. On my-windows-pc that
    directory is C:\\Users\\YOUR_USER\\meccanoid\\ha-config. A stale settings.py there
    skips new helpers such as explore_steer. The previous file is kept as
    settings.py.bak-<stamp>-<short>.
    """
    import pathlib

    dest = pathlib.Path(config_dir) / "settings.py"
    info = install_bytes(dest, payload, stamp, short)
    info["settings"] = str(dest)
    return info


def install_bytes(dest, payload: bytes, stamp: str, short: str) -> dict:
    """Write LF bytes on this machine. Restore the backup if sha256 does not match."""
    import pathlib
    import shutil

    dest = pathlib.Path(dest)
    if is_secret(str(dest)):
        raise RuntimeError("refusing to write a secret file")
    payload = bytes_to_deploy(payload)
    want = sha256_hex(payload)
    dest.parent.mkdir(parents=True, exist_ok=True)
    bak = dest.with_name(dest.name + ".bak-" + stamp + "-" + short)
    if dest.is_file() and sha256_hex(dest.read_bytes()) == want:
        return {"dest": str(dest), "sha256": want, "match": True, "changed": False, "backup": None}
    if dest.is_file():
        shutil.copy2(dest, bak)
    tmp = dest.with_name(dest.name + ".new")
    tmp.write_bytes(payload)
    got = sha256_hex(tmp.read_bytes())
    if got != want:
        tmp.unlink(missing_ok=True)
        if bak.is_file() and dest.is_file():
            shutil.copy2(bak, dest)
        raise RuntimeError("hash mismatch for " + dest.name)
    tmp.replace(dest)
    return {
        "dest": str(dest),
        "sha256": got,
        "match": True,
        "changed": True,
        "backup": str(bak) if bak.is_file() else None,
    }


def render_rollback_script(target: str, extra_dests: list[str] | None = None, dry: bool = False) -> str:
    """Restore the newest .bak-<stamp>-<short> set for one device and restart."""
    import json

    rows = []
    for _repo, tgt, dest, services, kind in TABLE:
        if tgt == target:
            rows.append({"dest": dest, "services": list(services), "kind": kind})
    for dest in extra_dests or []:
        rows.append({"dest": dest, "services": [], "kind": "manual"})
    payload = json.dumps({"target": target, "rows": rows, "estop": ESTOP_WARNING, "http": list(MAC_HTTP)})
    # The script finds baks, restores that set, and restarts only those services.
    dry_line = "export MECC_DRY_RUN=1" if dry else "unset MECC_DRY_RUN"
    return f"""#!/bin/bash
set -u
set -o pipefail
{dry_line}
export MECC_ROLLBACK_JSON={_bash_sq(payload)}
python3 - << 'PY'
import json, os, pathlib, re, shutil, subprocess, sys
spec = json.loads(os.environ["MECC_ROLLBACK_JSON"])
home = pathlib.Path.home()
bak_re = re.compile(r"^(?P<dest>.+)\\.bak-(?P<stamp>\\d{{8}}-\\d{{4}})-(?P<short>[0-9a-f]{{4,40}})$")
found = {{}}
by_name = {{}}
for row in spec["rows"]:
    by_name.setdefault(str((home / row["dest"]).parent), {{}})[ (home / row["dest"]).name ] = row
for parent_s, names in by_name.items():
    parent = pathlib.Path(parent_s)
    if not parent.is_dir():
        continue
    for path in parent.iterdir():
        m = bak_re.match(path.name)
        if not m or m.group("dest") not in names:
            continue
        row = names[m.group("dest")]
        rel = str(path.relative_to(home)).replace("\\\\", "/")
        found[(m.group("stamp"), m.group("short"), row["dest"])] = (row["dest"], rel, row)
groups = {{}}
for (stamp, short, _dest), item in found.items():
    groups.setdefault((stamp, short), []).append(item)
if not groups:
    print("ROLLBACK_NONE")
    print("FAIL 1")
    sys.exit(1)
key = max(groups)
changed = []
dry = os.environ.get("MECC_DRY_RUN") == "1"
for dest, rel, row in groups[key]:
    src = home / rel
    target_path = home / dest
    if not dry:
        shutil.copy2(src, target_path)
    print("RESTORED %s %s" % (dest, rel))
    changed.append(row)
if dry:
    seen = []
    for row in changed:
        for name in row["services"]:
            if name in seen:
                continue
            seen.append(name)
            print("RESTARTED " + name)
            if name == "motion-safety":
                print("WARNING " + spec["estop"])
    print("FAIL 0")
    sys.exit(0)
fail = 0
kick = {{}}
boot = {{}}
for row in changed:
    bucket = boot if row["kind"] == "plist" else kick
    for name in row["services"]:
        bucket.setdefault(name, row["kind"])
for name in list(kick):
    if name in boot:
        kick.pop(name, None)
order_pi = {list(PI_SERVICE_ORDER)!r}
order_mac = {list(MAC_SERVICE_ORDER)!r}
order = order_pi if spec["target"] == "pi" else order_mac
names = [n for n in order if n in kick or n in boot] + sorted(set(list(kick) + list(boot)) - set(order))
if spec["target"] == "pi":
    uid = str(os.getuid())
    os.environ["XDG_RUNTIME_DIR"] = os.environ.get("XDG_RUNTIME_DIR") or ("/run/user/" + uid)
    os.environ["DBUS_SESSION_BUS_ADDRESS"] = os.environ.get("DBUS_SESSION_BUS_ADDRESS") or ("unix:path=" + os.environ["XDG_RUNTIME_DIR"] + "/bus")
    for name in names:
        r = subprocess.run(["systemctl", "--user", "restart", name])
        if r.returncode != 0:
            print("RESTART_FAIL " + name); fail = 1; continue
        st = subprocess.run(["systemctl", "--user", "is-active", name], stdout=subprocess.PIPE, text=True)
        status = (st.stdout or "").strip() or "unknown"
        print("HEALTH " + name + " " + status)
        print("RESTARTED " + name)
        if status != "active":
            fail = 1
        if name == "motion-safety":
            print("WARNING " + spec["estop"])
else:
    uid = str(os.getuid())
    restarted_any = False
    for name in names:
        if name in boot:
            subprocess.run(["launchctl", "bootout", "gui/%s/%s" % (uid, name)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            r = subprocess.run(["launchctl", "bootstrap", "gui/%s" % uid, str(home / "Library/LaunchAgents" / (name + ".plist"))])
        else:
            r = subprocess.run(["launchctl", "kickstart", "-k", "gui/%s/%s" % (uid, name)])
        if r.returncode != 0:
            print("RESTART_FAIL " + name); fail = 1; continue
        print("RESTARTED " + name)
        restarted_any = True
    if restarted_any and fail == 0:
        for http_name, url in spec["http"]:
            code = "000"; ok = False
            for _ in range(8):
                c = subprocess.run(["curl", "-s", "-o", "/dev/null", "-m", "3", "-w", "%{{http_code}}", url], stdout=subprocess.PIPE, text=True)
                code = (c.stdout or "000").strip() or "000"
                if code == "200":
                    ok = True; break
                import time; time.sleep(1)
            print("HTTP " + http_name + " " + code)
            if not ok:
                fail = 1
dep = home / ("safety/.deployed" if spec["target"] == "pi" else "meccanoid-brain-v2/.deployed")
if fail == 0 and dep.is_file():
    info = {{}}
    for line in dep.read_text().splitlines():
        bits = line.split(None, 1)
        if len(bits) == 2:
            info[bits[0]] = bits[1]
    sha, prev = info.get("sha"), info.get("prev")
    if sha and prev and prev != "-":
        info["prev"], info["sha"] = sha, prev
    elif sha:
        info["prev"] = sha
        info["sha"] = "rolled-back"
    if sha:
        dep.write_text("".join("%s %s\\n" % (k, info.get(k, "-")) for k in ("sha", "prev", "stamp", "short")))
        print("DEPLOYED " + str(dep))
print("FAIL " + ("0" if fail == 0 else "1"))
sys.exit(fail)
PY
""".replace("\r\n", "\n").replace("\r", "\n")


def parse_remote_log(text: str) -> dict:
    files, health, http, restarted, warnings, ha_log, errors = [], {}, {}, [], [], [], []
    deployed, fail = [], None
    for line in (text or "").splitlines():
        if line.startswith("FILE "):
            parts = line.split(" ")
            if len(parts) >= 4:
                files.append({"dest": parts[1], "sha256": parts[2], "backup": None if parts[3] == "-" else parts[3], "match": True, "changed": True})
        elif line.startswith("UNCHANGED "):
            parts = line.split(" ")
            if len(parts) >= 3:
                files.append({"dest": parts[1], "sha256": parts[2], "backup": None, "match": True, "changed": False})
        elif line.startswith("HEALTH "):
            parts = line.split(" ", 2)
            if len(parts) == 3:
                health[parts[1]] = parts[2]
        elif line.startswith("HTTP "):
            parts = line.split(" ")
            if len(parts) >= 3:
                http[parts[1]] = parts[2]
        elif line.startswith("RESTARTED "):
            restarted.append(line.split(" ", 1)[1])
        elif line.startswith("WARNING "):
            warnings.append(line[len("WARNING "):])
        elif line.startswith("HA_LOG "):
            ha_log.append(line[len("HA_LOG "):])
        elif line.startswith("DEPLOYED "):
            deployed.append(line.split(" ", 1)[1])
        elif line.startswith("RESTORED "):
            parts = line.split(" ")
            if len(parts) >= 3:
                files.append({"dest": parts[1], "backup": parts[2], "match": True, "changed": True, "sha256": None})
        elif line.startswith("FAIL "):
            bits = line.split()
            if len(bits) == 2 and bits[1].isdigit():
                fail = int(bits[1])
        elif line.startswith(("HASH_MISMATCH", "BACKUP_FAIL", "WRITE_FAIL", "RESTART_FAIL", "HA_FAIL", "REFUSE", "ROLLBACK_NONE")):
            errors.append(line)
    return {
        "files": files,
        "health": health,
        "http": http,
        "restarted": restarted,
        "warnings": warnings,
        "ha_log": ha_log,
        "deployed": deployed,
        "errors": errors,
        "fail": fail,
    }
