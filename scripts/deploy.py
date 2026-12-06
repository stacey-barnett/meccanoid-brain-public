#!/usr/bin/env python3
"""One-step deploy of a merged main, from my-windows-pc or the Mac.

my-windows-pc (PowerShell, CRLF checkout):
  powershell -NoProfile -ExecutionPolicy Bypass -File C:\\Users\\YOUR_USER\\meccanoid\\repo\\scripts\\win\\deploy.ps1
Mac (LF checkout):
  ~/src/meccanoid-brain/scripts/mac/deploy.sh

Optional arguments: --dry-run, rollback, FROM_SHA, TO_SHA.
The default range is the sha in each device's .deployed file through origin/main.
File bytes are `git show` (LF). The working tree is not copied.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deploy_plan as plan

HELP = """\
deploy [--dry-run] [FROM_SHA] [TO_SHA]
deploy [--dry-run] rollback

my-windows-pc: powershell -NoProfile -ExecutionPolicy Bypass -File C:\\Users\\YOUR_USER\\meccanoid\\repo\\scripts\\win\\deploy.ps1
Mac:    ~/src/meccanoid-brain/scripts/mac/deploy.sh
"""


class DeployError(Exception):
    pass


def is_windows() -> bool:
    host = os.environ.get("MECC_HOST", "")
    if host == "win":
        return True
    if host == "mac":
        return False
    return os.name == "nt"


def repo_root() -> Path:
    env = os.environ.get("MECC_REPO")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[1]


def pi_host() -> str:
    return os.environ.get("MECC_PI_SSH", "pi5")


def mac_host(windows: bool) -> str:
    env = os.environ.get("MECC_MAC_SSH")
    if env:
        return env
    return "YOUR_USER@meccy-mac.local" if windows else "local"


def ha_config_dir(windows: bool) -> str:
    env = os.environ.get("MECCANOID_CONFIG_DIR")
    if env:
        return env
    if windows:
        return plan.WIN_HA_CONFIG
    return str(Path.home() / "meccanoid-brain-v2")


def ha_python(windows: bool) -> str:
    env = os.environ.get("MECC_HA_PYTHON")
    if env:
        return env
    if windows:
        return plan.WIN_HA_PYTHON
    return str(Path.home() / "meccanoid-brain-v2" / ".venv" / "bin" / "python")


def git(repo: Path, args: list[str]) -> str:
    proc = subprocess.run(
        ["git", *args], cwd=repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False
    )
    if proc.returncode != 0:
        err = plan.redact((proc.stderr or proc.stdout).decode("utf-8", "replace")).strip()
        raise DeployError(err or "git " + " ".join(args) + " failed")
    return proc.stdout.decode("utf-8", "replace")


def run_bash(host: str, script: str, timeout: int = 180) -> tuple[int, str, str]:
    script = script.replace("\r\n", "\n").replace("\r", "\n")
    if "sudo " in script:
        raise DeployError("refusing a remote script that uses sudo")
    cmd = ["bash", "-s"] if host == "local" else [
        "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host, "bash", "-s"
    ]
    try:
        proc = subprocess.run(
            cmd, input=script.encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, check=False
        )
    except subprocess.TimeoutExpired:
        raise DeployError(host + " timed out")
    except FileNotFoundError:
        raise DeployError("bash or ssh is not installed")
    out = plan.redact(proc.stdout.decode("utf-8", "replace"))
    err = plan.redact(proc.stderr.decode("utf-8", "replace"))
    return proc.returncode, out, err


def read_remote(host: str, rel: str) -> str:
    if not rel.replace("/", "").replace(".", "").replace("_", "").replace("-", "").isalnum():
        raise DeployError("bad remote path")
    script = 'if [ -f "$HOME/%s" ]; then cat "$HOME/%s"; else echo __MISSING__; fi\n' % (rel, rel)
    code, out, err = run_bash(host, script, timeout=30)
    if "__MISSING__" in out.split():
        return ""
    if code != 0:
        raise DeployError("%s unreachable (%s)" % (host, (err or out).strip()[:300]))
    return out


def resolve(repo: Path, rev: str) -> str:
    return git(repo, ["rev-parse", "--verify", rev + "^{commit}"]).strip()


def prepare_repo(repo: Path, dry: bool, to_arg: str | None) -> tuple[str, str]:
    git(repo, ["fetch", "origin", "main"])
    if not dry:
        git(repo, ["checkout", "main"])
        git(repo, ["pull", "--ff-only", "origin", "main"])
    to = resolve(repo, to_arg or "origin/main")
    short = git(repo, ["rev-parse", "--short=7", to]).strip()
    return to, short


def load_from(repo: Path, host: str, rel: str, explicit: str | None) -> tuple[str | None, str | None]:
    """Return (from_sha or None for a full install, error or None)."""
    if explicit:
        try:
            return resolve(repo, explicit), None
        except DeployError as exc:
            return None, str(exc)
    try:
        text = read_remote(host, rel)
    except DeployError as exc:
        return None, str(exc)
    info = plan.parse_deployed(text)
    sha = info.get("sha")
    if not sha or not plan._SHA.fullmatch(sha):
        return None, None
    try:
        return resolve(repo, sha), None
    except DeployError:
        return None, "recorded sha %s is not in this clone; pass FROM_SHA" % sha


def changed_paths(repo: Path, frm: str | None, to: str) -> tuple[list[str], list[str]]:
    if not frm:
        names = git(repo, ["ls-tree", "-r", "--name-only", to]).splitlines()
        live = set(plan.live_repo_paths())
        paths = [n for n in names if n in live or n.startswith("ha/") or n.startswith("pi/systemd/")]
        return paths, []
    text = git(repo, ["diff", "--name-status", "--find-renames", frm, to])
    return plan.paths_from_name_status(text)


def make_job(kind: str, rows: list[dict], blobs: dict, stamp: str, short: str, sha: str, prev: str | None, deployed: str, extra: list[tuple[str, str]] | None = None) -> dict:
    files = []
    dests = []
    for row in rows:
        blob = blobs[row["repo"]]
        files.append({
            "dest": row["dest"],
            "b64": base64.b64encode(blob).decode(),
            "sha256": plan.sha256_hex(blob),
        })
        dests.append(row["dest"])
    for repo_path, dest in extra or []:
        blob = blobs[repo_path]
        files.append({
            "dest": dest,
            "b64": base64.b64encode(blob).decode(),
            "sha256": plan.sha256_hex(blob),
        })
    return {
        "kind": kind,
        "stamp": stamp,
        "short": short,
        "sha": sha,
        "prev": prev or "-",
        "files": files,
        "services": plan.services_for_files(kind, dests),
        "deployed": deployed,
    }


def tilde(path: str | None) -> str | None:
    if not path:
        return None
    for marker in ("/safety/", "/meccanoid-brain-v2/", "/meccanoid/", "/Library/"):
        at = path.find(marker)
        if at >= 0:
            return "~" + path[at:]
    return path


def match_remote(parsed_files: list[dict], dest: str) -> dict | None:
    for info in parsed_files:
        got = info.get("dest") or ""
        if got == dest or got.endswith("/" + dest):
            return info
    return None


def summarize_apply(rows: list[dict], parsed: dict, code: int, err: str) -> dict:
    files = []
    for row in rows:
        hit = match_remote(parsed["files"], row["dest"])
        files.append({
            "repo": row["repo"],
            "remote": "~/" + row["dest"],
            "sha256": (hit or {}).get("sha256"),
            "match": bool(hit and hit.get("match")),
            "changed": None if hit is None else bool(hit.get("changed")),
            "backup": tilde((hit or {}).get("backup")),
        })
    errors = list(parsed["errors"])
    if code != 0 and parsed["fail"] is None:
        errors.append((err or "remote command failed").strip()[:500])
    health = dict(parsed["health"])
    health.update(parsed["http"])
    ok = parsed["fail"] == 0 and not errors and all(item["match"] for item in files)
    return {
        "files": files,
        "services_restarted": parsed["restarted"],
        "health": health,
        "warnings": parsed["warnings"],
        "deployed": [tilde(p) or p for p in parsed["deployed"]],
        "errors": errors,
        "ok": ok,
    }


def dry_target(kind: str, rows: list[dict], blobs: dict, stamp: str, short: str, warnings: list[str]) -> dict:
    files = []
    for row in rows:
        digest = plan.sha256_hex(blobs[row["repo"]])
        files.append({
            "repo": row["repo"],
            "remote": "~/" + row["dest"],
            "sha256": digest,
            "match": None,
            "changed": None,
            "backup": "~/" + row["dest"] + ".bak-" + stamp + "-" + short,
        })
    ordered = [svc["name"] for svc in plan.services_for_files(kind, [row["dest"] for row in rows])]
    return {
        "files": files,
        "services_restarted": ordered,
        "health": {},
        "warnings": warnings,
        "ok": True,
        "dry_run": True,
        "note": "Identical bytes already on the device are left in place and that service is not restarted.",
    }


def run_ha(repo: Path, to: str, config_dir: str, python: str, stamp: str, short: str, sha: str, prev: str | None, dry: bool, windows: bool) -> dict:
    """Copy mac/settings.py into the HA config dir, then run settings_setup.py.

    settings_setup.py imports settings from MECCANOID_CONFIG_DIR. A stale copy
    there skipped creating new helpers (explore_steer). my-windows-pc writes
    C:\\Users\\YOUR_USER\\meccanoid\\ha-config\\settings.py and keeps a timestamped backup.
    The dashboard backup is written by settings_setup.py itself.
    """
    payload = plan.git_show_bytes(str(repo), to, "mac/settings.py")
    dest = Path(config_dir) / "settings.py"
    result = {
        "run": True,
        "settings": str(dest),
        "settings_sha256": plan.sha256_hex(payload),
        "dashboard_backup": "settings_setup.py writes robot-dashboard.bak-<stamp>-settings.json before it saves",
    }
    if dry:
        result.update(ok=True, dry_run=True, match=None, backup=str(dest) + ".bak-" + stamp + "-" + short)
        return result
    if not Path(config_dir).is_dir():
        result.update(ok=False, error="HA config dir not found: " + config_dir)
        return result
    try:
        info = plan.copy_ha_settings(config_dir, payload, stamp, short)
    except Exception as exc:
        result.update(ok=False, error=plan.redact(str(exc)))
        return result
    dest = Path(info["settings"])
    result["settings"] = info["settings"]
    result["match"] = True
    result["changed"] = info["changed"]
    result["backup"] = info["backup"]
    restart_ok = True
    if info["changed"] and not windows and dest.resolve() == (Path.home() / "meccanoid-brain-v2" / "settings.py").resolve():
        code, out, err = run_bash("local", (
            "uid=$(id -u)\n"
            "launchctl kickstart -k \"gui/${uid}/com.barnettlabs.meccanoid-brain-v2\"\n"
            "launchctl kickstart -k \"gui/${uid}/com.barnettlabs.meccanoid-sentry\"\n"
        ), timeout=60)
        result["services_restarted"] = [
            "com.barnettlabs.meccanoid-brain-v2",
            "com.barnettlabs.meccanoid-sentry",
        ] if code == 0 else []
        if code != 0:
            restart_ok = False
            result["warnings"] = [plan.redact(err or out)[:300]]
    if not Path(python).is_file():
        result.update(ok=False, error="HA python not found: " + python)
        return result
    stage = Path(tempfile.mkdtemp(prefix="mecc-ha-"))
    try:
        for repo_path, _remote in plan.HA_TOOL_FILES:
            blob = plan.git_show_bytes(str(repo), to, repo_path)
            (stage / Path(repo_path).name).write_bytes(blob)
        env = os.environ.copy()
        env["MECCANOID_CONFIG_DIR"] = config_dir
        proc = subprocess.run(
            [python, str(stage / "settings_setup.py")],
            cwd=stage, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180, check=False,
        )
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    text = plan.redact((proc.stdout + proc.stderr).decode("utf-8", "replace"))
    result["output"] = text[-2000:]
    if proc.returncode != 0:
        result.update(ok=False, error="settings_setup.py failed")
        return result
    deployed = Path(config_dir) / ".deployed"
    deployed.write_text(plan.format_deployed(sha, prev, stamp, short))
    result["deployed"] = str(deployed)
    result["ok"] = restart_ok
    if not restart_ok:
        result["error"] = "settings.py was updated but launchctl kickstart failed"
    return result


def rollback_local_settings(config_dir: str, dry: bool) -> dict:
    root = Path(config_dir)
    if not root.is_dir():
        return {"ok": True, "files": [], "note": "no ha config dir"}
    names = [p.name for p in root.glob("settings.py.bak-*")]
    chosen = plan.latest_bak_set(names)
    files = []
    for dest, bak in chosen:
        src = root / Path(bak).name
        target = root / dest
        if not dry:
            shutil.copy2(src, target)
        files.append({"remote": str(target), "backup": str(src), "match": True, "changed": not dry})
    if not dry and files:
        dep = root / ".deployed"
        if dep.is_file():
            info = plan.parse_deployed(dep.read_text())
            sha, prev = info.get("sha"), info.get("prev")
            if sha and prev:
                info["sha"], info["prev"] = prev, sha
            elif sha:
                info["prev"], info["sha"] = sha, "rolled-back"
            if sha:
                dep.write_text(plan.format_deployed(info.get("sha") or "-", info.get("prev"), info.get("stamp") or "-", info.get("short") or "-"))
    return {"ok": True, "files": files, "services_restarted": [], "warnings": []}


def emit(summary: dict) -> int:
    for target in summary.get("targets", {}).values():
        for warning in target.get("warnings") or []:
            print("WARNING: " + warning)
    print(json.dumps(summary, indent=2))
    return 0 if summary.get("ok") else 1


def parse_cli(argv: list[str]) -> tuple[bool, bool, str | None, str | None]:
    dry = False
    rollback = False
    pos = []
    for arg in argv:
        if arg in ("-h", "--help"):
            print(HELP)
            raise SystemExit(0)
        if arg in ("--dry-run", "-n"):
            dry = True
        elif arg == "rollback":
            rollback = True
        elif arg.startswith("-"):
            print("unknown argument: " + arg)
            raise SystemExit(2)
        else:
            pos.append(arg)
    if rollback and pos:
        print("rollback does not take shas")
        raise SystemExit(2)
    if len(pos) > 2:
        print(HELP)
        raise SystemExit(2)
    frm = pos[0] if pos else None
    to = pos[1] if len(pos) > 1 else None
    return dry, rollback, frm, to


def do_rollback(repo: Path, windows: bool, dry: bool) -> dict:
    summary = {
        "dry_run": dry,
        "ok": True,
        "rollback": plan.rollback_command(windows),
        "targets": {},
    }
    jobs = (
        ("pi", pi_host(), plan.PI_DEPLOYED, []),
        ("mac", mac_host(windows), plan.MAC_DEPLOYED, [dest for _repo, dest in plan.HA_TOOL_FILES]),
    )
    for name, host, _rel, extra in jobs:
        script = plan.render_rollback_script(name, extra, dry=dry)
        try:
            code, out, err = run_bash(host, script)
        except DeployError as exc:
            summary["targets"][name] = {"ok": False, "errors": [str(exc)], "files": [], "services_restarted": [], "warnings": []}
            summary["ok"] = False
            continue
        parsed = plan.parse_remote_log(out)
        ok = parsed["fail"] == 0
        summary["targets"][name] = {
            "ok": ok,
            "files": [
                {"remote": tilde(item["dest"]) or item["dest"], "backup": tilde(item.get("backup")), "match": True}
                for item in parsed["files"]
            ],
            "services_restarted": parsed["restarted"],
            "health": {**parsed["health"], **parsed["http"]},
            "warnings": parsed["warnings"],
            "errors": parsed["errors"] or ([] if ok else [err.strip()[:300]]),
        }
        if not ok:
            summary["ok"] = False
    ha = rollback_local_settings(ha_config_dir(windows), dry)
    summary["targets"]["ha"] = ha
    return summary


def do_deploy(repo: Path, windows: bool, dry: bool, frm: str | None, to_arg: str | None) -> dict:
    to, short = prepare_repo(repo, dry, to_arg)
    stamp = time.strftime("%Y%m%d-%H%M")
    hosts = {
        "pi": (pi_host(), plan.PI_DEPLOYED),
        "mac": (mac_host(windows), plan.MAC_DEPLOYED),
        "ha": ("local", None),
    }
    froms = {}
    errors = {}
    if frm:
        resolved, err = load_from(repo, "local", plan.PI_DEPLOYED, frm)
        for name in ("pi", "mac", "ha"):
            froms[name] = resolved
            errors[name] = err
    else:
        def _one(name):
            host, rel = hosts[name]
            if name == "ha":
                path = Path(ha_config_dir(windows)) / ".deployed"
                text = path.read_text() if path.is_file() else ""
                info = plan.parse_deployed(text)
                sha = info.get("sha")
                if not sha or not plan._SHA.fullmatch(sha):
                    return None, None
                try:
                    return resolve(repo, sha), None
                except DeployError:
                    return None, "recorded sha %s is not in this clone; pass FROM_SHA" % sha
            return load_from(repo, host, rel, None)
        with ThreadPoolExecutor(max_workers=3) as pool:
            futs = {name: pool.submit(_one, name) for name in ("pi", "mac", "ha")}
            for name, fut in futs.items():
                froms[name], errors[name] = fut.result()
    summary = {
        "to": to,
        "to_short": short,
        "dry_run": dry,
        "host": "win" if windows else "mac",
        "ok": True,
        "rollback": plan.rollback_command(windows),
        "targets": {},
    }
    plans = {}
    blobs = {}
    for name in ("pi", "mac", "ha"):
        if errors[name]:
            summary["targets"][name] = {"ok": False, "from": None, "errors": [errors[name]], "files": [], "services_restarted": [], "warnings": []}
            summary["ok"] = False
            plans[name] = None
            continue
        paths, deleted = changed_paths(repo, froms[name], to)
        planned = plan.plan_changes(paths, deleted)
        plans[name] = planned
        wanted = [row["repo"] for row in planned["pi"]["files"] + planned["mac"]["files"]]
        if name == "ha" or planned["ha"]["run"]:
            wanted.append("mac/settings.py")
            wanted.extend(repo_path for repo_path, _dest in plan.HA_TOOL_FILES)
        for path in wanted:
            if path not in blobs:
                blobs[path] = plan.git_show_bytes(str(repo), to, path)
    # Pi and Mac use their own diffs. HA runs if either side's plan says so.
    ha_run = any(plans[name] and plans[name]["ha"]["run"] for name in ("pi", "mac", "ha") if plans.get(name))
    if ha_run:
        for path in ["mac/settings.py", *[repo_path for repo_path, _dest in plan.HA_TOOL_FILES]]:
            if path not in blobs:
                blobs[path] = plan.git_show_bytes(str(repo), to, path)
    for name, deployed in (("pi", plan.PI_DEPLOYED), ("mac", plan.MAC_DEPLOYED)):
        if plans.get(name) is None:
            continue
        planned = plans[name][name]
        prev = froms[name]
        if not planned["files"] and not (name == "mac" and ha_run):
            if froms[name] == to:
                summary["targets"][name] = {"from": froms[name], "ok": True, "files": [], "services_restarted": [], "warnings": [], "note": "already at this sha"}
                continue
            # Advance .deployed when the range has no live files, so the next run is empty.
            if dry:
                summary["targets"][name] = {"from": froms[name], "ok": True, "dry_run": True, "files": [], "services_restarted": [], "warnings": plans[name]["warnings"]}
                continue
        rows = planned["files"]
        extra = plan.HA_TOOL_FILES if name == "mac" and ha_run else []
        if dry:
            shown = dry_target(name, rows, blobs, stamp, short, planned["warnings"] + plans[name]["warnings"])
            shown["from"] = froms[name]
            if extra:
                shown["ha_tools"] = ["~/" + dest for _repo, dest in extra]
            summary["targets"][name] = shown
            continue
        if not rows and not extra and froms[name] != to:
            job = make_job(name, [], blobs, stamp, short, to, prev, deployed)
        else:
            job = make_job(name, rows, blobs, stamp, short, to, prev, deployed, extra=extra if name == "mac" else None)
        try:
            code, out, err = run_bash(hosts[name][0], plan.render_apply_script(job))
        except DeployError as exc:
            summary["targets"][name] = {"from": froms[name], "ok": False, "errors": [str(exc)], "files": [], "services_restarted": [], "warnings": []}
            summary["ok"] = False
            continue
        parsed = plan.parse_remote_log(out)
        block = summarize_apply(rows, parsed, code, err)
        block["from"] = froms[name]
        planned_warnings = [w for w in planned["warnings"] if w != plan.ESTOP_WARNING]
        block["warnings"] = list(dict.fromkeys(planned_warnings + plans[name]["warnings"] + block["warnings"]))
        # A hash miss or restart failure must not look successful.
        if any(not item["match"] for item in block["files"]):
            block["ok"] = False
        summary["targets"][name] = block
        if not block["ok"]:
            summary["ok"] = False
    if ha_run and "ha" not in summary["targets"]:
        try:
            ha = run_ha(repo, to, ha_config_dir(windows), ha_python(windows), stamp, short, to, froms.get("ha"), dry, windows)
        except DeployError as exc:
            ha = {"run": True, "ok": False, "error": str(exc)}
        ha["from"] = froms.get("ha")
        summary["targets"]["ha"] = ha
        if not ha.get("ok"):
            summary["ok"] = False
    elif "ha" not in summary["targets"]:
        summary["targets"]["ha"] = {"run": False, "ok": True, "from": froms.get("ha")}
    return summary


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        dry, rollback, frm, to_arg = parse_cli(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    windows = is_windows()
    repo = repo_root()
    try:
        if rollback:
            summary = do_rollback(repo, windows, dry)
        else:
            summary = do_deploy(repo, windows, dry, frm, to_arg)
    except DeployError as exc:
        summary = {"ok": False, "error": str(exc), "rollback": plan.rollback_command(windows), "targets": {}}
    except Exception as exc:
        summary = {"ok": False, "error": plan.redact(str(exc)), "rollback": plan.rollback_command(windows), "targets": {}}
    return emit(summary)


if __name__ == "__main__":
    sys.exit(main())
