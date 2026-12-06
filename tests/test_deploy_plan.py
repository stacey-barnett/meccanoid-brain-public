"""Deploy mapping and LF payload tests. No live Pi, Mac, or Home Assistant."""
import base64
import hashlib
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import deploy_plan as plan

EXPLORE = ("meccanoid-explorer",)
SAFETY = ("motion-safety",)
BRAIN = "com.barnettlabs.meccanoid-brain-v2"
SENTRY = "com.barnettlabs.meccanoid-sentry"
DEPTH = "com.barnettlabs.meccanoid-depth"


def services(paths):
    planned = plan.plan_changes(paths)
    return planned["pi"]["services"], planned["mac"]["services"], planned["ha"]["run"]


class Mapping(unittest.TestCase):
    def test_explorer_files_restart_only_explorer(self):
        pi, mac, ha = services(["pi/explorer.py", "pi/follow_steer.py", "pi/trim_cal.py"])
        self.assertEqual(pi, ["meccanoid-explorer"])
        self.assertEqual(mac, [])
        self.assertFalse(ha)

    def test_safety_and_limits_restart_motion_safety_and_warn_estop(self):
        planned = plan.plan_changes(["pi/safety.py", "pi/limits.py"])
        self.assertEqual(planned["pi"]["services"], ["motion-safety"])
        self.assertIn(plan.ESTOP_WARNING, planned["pi"]["warnings"])

    def test_cam_server_is_its_own_unit(self):
        pi, _mac, _ha = services(["pi/vision/cam_server.py"])
        self.assertEqual(pi, ["meccanoid-cam", "meccanoid-cam-floor"])

    def test_manual_pi_files_are_copied_and_not_started(self):
        planned = plan.plan_changes(["pi/p2hw.py", "pi/p2test.py"])
        self.assertEqual(planned["pi"]["services"], [])
        self.assertTrue(any("p2hw.py" in note for note in planned["pi"]["warnings"]))

    def test_settings_restarts_brain_and_sentry_and_runs_ha(self):
        pi, mac, ha = services(["mac/settings.py"])
        self.assertEqual(pi, [])
        self.assertEqual(mac, [SENTRY, BRAIN])
        self.assertTrue(ha)

    def test_follow_vision_restarts_depth_only(self):
        _pi, mac, ha = services(["mac/follow.py", "mac/floor_hint.py", "mac/depth_steer.py"])
        self.assertEqual(mac, [DEPTH])
        self.assertFalse(ha)

    def test_patrol_restarts_sentry_room_map_restarts_brain(self):
        _pi, mac, _ha = services(["mac/patrol.py", "mac/room_map.py"])
        self.assertEqual(mac, [SENTRY, BRAIN])

    def test_greeting_modules_deploy_with_sentry_and_director(self):
        paths = ["social_core/__init__.py", "social_core/greetings.py"]
        self.assertEqual(services(paths), ([], [SENTRY, BRAIN], False))

    def test_interaction_director_targets_brain_sentry_and_explorer(self):
        self.assertEqual(services([
            "social_core/speech.py", "mac/interaction_director.py", "mac/sentry.py",
            "mac/gestures.py", "pi/explore_arms.py", "pi/explore_talk.py",
        ]), (["meccanoid-explorer"], [SENTRY, BRAIN], False))

    def test_intelligent_explore_modules_deploy_with_their_owners(self):
        self.assertEqual(services(["pi/explore_navigation.py", "mac/dell_motion.py"]),
                         (["meccanoid-explorer"], [DEPTH], False))

    def test_combined_cognitive_and_intelligent_explore_deploy_uses_existing_services(self):
        self.assertEqual(services([
            "mac/cognitive_core.py", "mac/cognitive_memory.py", "mac/cognitive_scene.py",
            "mac/cognitive_world.py", "mac/dell_motion.py", "pi/explore_talk.py", "pi/explorer.py",
        ]), (["meccanoid-explorer"], [DEPTH, SENTRY, BRAIN], False))

    def test_robot_assist_patch_is_manual_and_audio_metrics_follow_selector(self):
        base = "patches/extended_openai_conversation/meccanoid_assist_retry"
        self.assertEqual(services([base + ".patch", base + ".py"]), ([], [], False))
        self.assertEqual(services(["pi/voice/audio_metrics.py"]), (["meccanoid-audio-select"], [], False))

    def test_ha_change_runs_setup_without_copying_pi(self):
        planned = plan.plan_changes(["ha/voice_drive.yaml", "ha/settings_setup.py"])
        self.assertEqual(planned["pi"]["files"], [])
        self.assertTrue(planned["ha"]["run"])

    def test_secrets_and_env_are_never_selected(self):
        planned = plan.plan_changes(["pi/secrets.env", "mac/brain.env", "~/safety/secrets.env"])
        self.assertEqual(planned["pi"]["files"], [])
        self.assertEqual(planned["mac"]["files"], [])
        self.assertFalse(planned["ha"]["run"])

    def test_systemd_units_are_not_installed(self):
        planned = plan.plan_changes(["pi/systemd/motion-safety.service"])
        self.assertEqual(planned["pi"]["files"], [])
        self.assertTrue(any("daemon-reload" in w for w in planned["warnings"]))

    def test_deleted_live_file_is_left_in_place(self):
        planned = plan.plan_changes([], ["pi/explorer.py"])
        self.assertEqual(planned["pi"]["files"], [])
        self.assertTrue(any("left in place" in w for w in planned["warnings"]))

    def test_name_status_rename_keeps_new_path(self):
        changed, deleted = plan.paths_from_name_status("R100\tpi/old.py\tpi/safety.py\nD\tpi/p2test.py\nM\tmac/settings.py\n")
        self.assertEqual(changed, ["pi/safety.py", "mac/settings.py"])
        self.assertEqual(deleted, ["pi/p2test.py"])

    def test_table_covers_launchd_labels_from_the_docs(self):
        labels = set()
        for _repo, target, _dest, svcs, _kind in plan.TABLE:
            if target == "mac":
                labels.update(svcs)
        for label in (
            "com.barnettlabs.meccanoid-brain-v2",
            "com.barnettlabs.meccanoid-depth",
            "com.barnettlabs.meccanoid-sentry",
            "com.barnettlabs.meccanoid-hb",
            "com.barnettlabs.meccanoid-state-pub",
        ):
            self.assertIn(label, labels)


class LineEndings(unittest.TestCase):
    def test_crlf_working_tree_is_not_the_payload(self):
        blob = b"print('explore_steer')\n"
        work = b"print('explore_steer')\r\n"
        payload = plan.select_payload(blob, work)
        self.assertEqual(payload, blob)
        self.assertNotEqual(plan.sha256_hex(payload), plan.sha256_hex(work))
        self.assertNotIn(b"\r", payload)

    def test_git_show_ignores_crlf_worktree(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        subprocess.check_call(["git", "init"], cwd=tmp)
        subprocess.check_call(["git", "config", "user.email", "deploy-test@example.com"], cwd=tmp)
        subprocess.check_call(["git", "config", "user.name", "deploy-test"], cwd=tmp)
        subprocess.check_call(["git", "config", "core.autocrlf", "true"], cwd=tmp)
        path = tmp / "pi" / "safety.py"
        path.parent.mkdir()
        path.write_bytes(b"x = 1\n")
        subprocess.check_call(["git", "add", "pi/safety.py"], cwd=tmp)
        subprocess.check_call(["git", "commit", "-m", "lf"], cwd=tmp)
        sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp, text=True).strip()
        path.write_bytes(b"x = 1\r\n")
        blob = plan.git_show_bytes(str(tmp), sha, "pi/safety.py")
        self.assertEqual(blob, b"x = 1\n")
        self.assertNotEqual(plan.sha256_hex(blob), hashlib.sha256(path.read_bytes()).hexdigest())


class HaSettingsCopy(unittest.TestCase):
    def test_stale_config_settings_is_backed_up_then_replaced(self):
        cfg = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, cfg, True)
        stale = b"# stale, no explore_steer\r\nSPEC = {}\r\n"
        (cfg / "settings.py").write_bytes(stale)
        payload = b"# from git show\nSPEC = {'explore_steer': 1}\n"
        info = plan.copy_ha_settings(cfg, payload, "20261109-2130", "abc1234")
        self.assertTrue(info["changed"])
        self.assertEqual((cfg / "settings.py").read_bytes(), payload)
        self.assertNotIn(b"\r", (cfg / "settings.py").read_bytes())
        bak = cfg / "settings.py.bak-20261109-2130-abc1234"
        self.assertEqual(bak.read_bytes(), stale)
        self.assertEqual(plan.WIN_HA_CONFIG, r"C:\Users\YOUR_USER\meccanoid\ha-config")
        again = plan.copy_ha_settings(cfg, payload, "20261109-2131", "abc1235")
        self.assertFalse(again["changed"])
        self.assertEqual(len(list(cfg.glob("settings.py.bak-*"))), 1)

    def test_install_bytes_writes_lf(self):
        dest = pathlib.Path(tempfile.mkdtemp()) / "settings.py"
        self.addCleanup(shutil.rmtree, dest.parent, True)
        info = plan.install_bytes(dest, b"new\r\n", "20261109-2130", "abc1234")
        self.assertEqual(dest.read_bytes(), b"new\n")
        self.assertTrue(info["match"])


class RemoteScript(unittest.TestCase):
    _bash_uname = None

    @classmethod
    def _uname(cls):
        if cls._bash_uname is None:
            try:
                proc = subprocess.run(
                    ["bash", "--noprofile", "--norc", "-c", "uname -s"],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, text=True,
                )
                cls._bash_uname = (proc.stdout or "").strip()
            except FileNotFoundError:
                cls._bash_uname = ""
        return cls._bash_uname

    def _bash_path(self, path):
        """Translate a host path for the bash that will run the script.

        my-windows-pc's first bash is WSL (C:\\Windows\\System32\\bash.exe), which
        mounts the drive at /mnt/c and ignores a Windows-side HOME. Git Bash
        uses /c/Users/....
        """
        p = os.path.abspath(str(path))
        if len(p) >= 2 and p[1] == ":":
            drive, rest = p[0].lower(), p[2:].replace("\\", "/")
            if self._uname().startswith("Linux"):
                return "/mnt/" + drive + rest
            return "/" + drive + rest
        return p.replace("\\", "/")

    def _sq(self, value):
        return "'" + str(value).replace("'", "'\\''") + "'"

    def _write_stub(self, path: pathlib.Path, body: str):
        # LF shebangs so Git Bash on my-windows-pc does not see $'\r' command-not-found.
        path.write_text(body.replace("\r\n", "\n").replace("\r", "\n"), encoding="utf-8", newline="\n")
        os.chmod(path, 0o755)

    def _run(self, script, home: pathlib.Path):
        stub = home / "bin"
        stub.mkdir()
        self._write_stub(stub / "systemctl", textwrap.dedent("""\
            #!/bin/sh
            echo "systemctl $*" >> "$HOME/cmd.log"
            if [ "$1" = "--user" ] && [ "$2" = "is-active" ]; then echo active; exit 0; fi
            exit 0
        """))
        self._write_stub(stub / "launchctl", "#!/bin/sh\necho \"launchctl $*\" >> \"$HOME/cmd.log\"\nexit 0\n")
        self._write_stub(stub / "curl", "#!/bin/sh\necho 200\nexit 0\n")
        # Rollback/apply scripts call python3; my-windows-pc Git Bash often has only python.exe.
        py = self._bash_path(sys.executable)
        self._write_stub(stub / "python3", (
            "#!/bin/sh\n"
            "if [ -x /usr/bin/python3 ]; then exec /usr/bin/python3 \"$@\"; fi\n"
            "exec \"%s\" \"$@\"\n" % py
        ))
        # Some apply paths look for a user unit file by name; give them a stub.
        unit_dir = home / ".config" / "systemd" / "user"
        unit_dir.mkdir(parents=True)
        self._write_stub(unit_dir / "motion-safety.service", "[Unit]\nDescription=motion-safety stub\n[Service]\nExecStart=/bin/true\n")
        env = dict(os.environ)
        win_home = str(home)
        bash_home = self._bash_path(home)
        bash_stub = self._bash_path(stub)
        env["HOME"] = bash_home
        env["USERPROFILE"] = win_home
        drive, path = os.path.splitdrive(os.path.abspath(win_home))
        if drive:
            env["HOMEDRIVE"] = drive
            env["HOMEPATH"] = path
        env["PATH"] = str(stub) + os.pathsep + env.get("PATH", "")
        # Windows Python subprocess.run(["systemctl"]) looks for .cmd/.bat, not a shebang script.
        self._write_stub(stub / "systemctl.cmd", (
            "@echo off\r\n"
            "echo systemctl %*>>\"%USERPROFILE%\\cmd.log\"\r\n"
            "if /I \"%~1\"==\"--user\" if /I \"%~2\"==\"is-active\" (\r\n"
            "  echo active\r\n"
            "  exit /b 0\r\n"
            ")\r\n"
            "exit /b 0\r\n"
        ))
        # WSL bash.exe ignores Windows HOME/PATH; pin them inside the script.
        # --noprofile --norc keeps /etc/profile from resetting HOME to /home/<user>.
        script_lf = script.replace("\r\n", "\n").replace("\r", "\n")
        # sh-wrap stubs so WSL can run files on /mnt/c even when chmod bits are ignored.
        prefix = (
            "export HOME=" + self._sq(bash_home) + "\n"
            "export PATH=" + self._sq(bash_stub) + ':$PATH\n'
            "export USERPROFILE=" + self._sq(win_home) + "\n"
            'systemctl() { sh "$HOME/bin/systemctl" "$@"; }\n'
            'launchctl() { sh "$HOME/bin/launchctl" "$@"; }\n'
            'curl() { sh "$HOME/bin/curl" "$@"; }\n'
            'python3() { if [ -x /usr/bin/python3 ]; then /usr/bin/python3 "$@"; else sh "$HOME/bin/python3" "$@"; fi; }\n'
        )
        proc = subprocess.run(
            ["bash", "--noprofile", "--norc", "-s"],
            input=(prefix + script_lf).encode(),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, check=False,
        )
        log_path = home / "cmd.log"
        log = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
        return proc, log.replace("\r\n", "\n")

    def test_pi_apply_sends_lf_and_user_systemctl(self):
        home = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, home, True)
        live = home / "safety"
        live.mkdir()
        (live / "explorer.py").write_bytes(b"old\r\n")
        payload = b"print(1)\n"
        job = {
            "kind": "pi",
            "stamp": "20261109-2200",
            "short": "abc1234",
            "sha": "abc1234abc1234abc1234abc1234abc1234abcd",
            "prev": "bbbbbbb",
            "deployed": "safety/.deployed",
            "files": [{
                "dest": "safety/explorer.py",
                "b64": base64.b64encode(payload).decode(),
                "sha256": plan.sha256_hex(payload),
            }],
            "services": [{"name": "meccanoid-explorer", "kind": "kick", "dests": ["safety/explorer.py"]}],
        }
        script = plan.render_apply_script(job)
        self.assertNotIn("sudo", script)
        self.assertIn("systemctl --user restart", script)
        self.assertNotIn("\r", script)
        proc, log = self._run(script, home)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode() + proc.stdout.decode())
        self.assertEqual((live / "explorer.py").read_bytes(), payload)
        self.assertEqual((live / "explorer.py.bak-20261109-2200-abc1234").read_bytes(), b"old\r\n")
        self.assertIn("--user restart meccanoid-explorer", log)
        self.assertNotIn("sudo", log)
        self.assertIn("sha abc1234", (live / ".deployed").read_text())
        parsed = plan.parse_remote_log(proc.stdout.decode())
        self.assertEqual(parsed["fail"], 0)
        self.assertEqual(parsed["health"].get("meccanoid-explorer"), "active")

    def test_hash_mismatch_restores_backup_and_does_not_restart(self):
        home = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, home, True)
        live = home / "safety"
        live.mkdir()
        (live / "safety.py").write_bytes(b"keep\n")
        job = {
            "kind": "pi",
            "stamp": "20261109-2201",
            "short": "abc1234",
            "sha": "abc1234abc1234abc1234abc1234abc1234abcd",
            "prev": "-",
            "deployed": "safety/.deployed",
            "files": [{
                "dest": "safety/safety.py",
                "b64": base64.b64encode(b"new\n").decode(),
                "sha256": "0" * 64,
            }],
            "services": [{"name": "motion-safety", "kind": "kick", "dests": ["safety/safety.py"]}],
        }
        proc, log = self._run(plan.render_apply_script(job), home)
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual((live / "safety.py").read_bytes(), b"keep\n")
        self.assertTrue((live / "safety.py.bak-20261109-2201-abc1234").is_file())
        self.assertNotIn("restart", log)
        self.assertFalse((live / ".deployed").exists())

    def test_unchanged_bytes_do_not_restart(self):
        home = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, home, True)
        payload = b"same\n"
        live = home / "safety"
        live.mkdir()
        (live / "safety.py").write_bytes(payload)
        job = {
            "kind": "pi",
            "stamp": "20261109-2202",
            "short": "abc1234",
            "sha": "abc1234abc1234abc1234abc1234abc1234abcd",
            "prev": "bbbbbbb",
            "deployed": "safety/.deployed",
            "files": [{
                "dest": "safety/safety.py",
                "b64": base64.b64encode(payload).decode(),
                "sha256": plan.sha256_hex(payload),
            }],
            "services": [{"name": "motion-safety", "kind": "kick", "dests": ["safety/safety.py"]}],
        }
        proc, log = self._run(plan.render_apply_script(job), home)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())
        self.assertEqual(list(live.glob("safety.py.bak-*")), [])
        self.assertNotIn("restart", log)
        self.assertIn("UNCHANGED", proc.stdout.decode())

    def test_rollback_restores_latest_set_only(self):
        home = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, home, True)
        live = home / "safety"
        live.mkdir()
        (live / "explorer.py").write_bytes(b"new\n")
        (live / "safety.py").write_bytes(b"new-safety\n")
        (live / "explorer.py.bak-20261109-0900-bbbbbbb").write_bytes(b"older\n")
        (live / "explorer.py.bak-20261109-2200-abc1234").write_bytes(b"previous\n")
        (live / "safety.py.bak-20261109-2200-abc1234").write_bytes(b"previous-safety\n")
        (live / ".deployed").write_text("sha abc1234abc1234abc1234abc1234abc1234abcd\nprev bbbbbbb\nstamp 20261109-2200\nshort abc1234\n")
        # Confirm the pure picker, then the script.
        chosen = plan.latest_bak_set([
            "safety/explorer.py.bak-20261109-0900-bbbbbbb",
            "safety/explorer.py.bak-20261109-2200-abc1234",
            "safety/safety.py.bak-20261109-2200-abc1234",
        ])
        self.assertEqual(sorted(dest for dest, _bak in chosen), ["safety/explorer.py", "safety/safety.py"])
        script = plan.render_rollback_script("pi")
        self.assertIn('["systemctl", "--user", "restart", name]', script)
        self.assertNotIn("sudo", script)
        proc, log = self._run(script, home)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode() + proc.stdout.decode())
        self.assertEqual((live / "explorer.py").read_bytes(), b"previous\n")
        self.assertEqual((live / "safety.py").read_bytes(), b"previous-safety\n")
        self.assertTrue((live / "explorer.py.bak-20261109-2200-abc1234").is_file())
        self.assertIn("--user restart motion-safety", log)
        self.assertIn("--user restart meccanoid-explorer", log)
        text = (live / ".deployed").read_text()
        self.assertIn("sha bbbbbbb", text)
        self.assertIn(plan.ESTOP_WARNING, proc.stdout.decode())


class Records(unittest.TestCase):
    def test_deployed_file_round_trip(self):
        text = plan.format_deployed("a" * 40, "b" * 40, "20261109-2200", "abcdefg")
        self.assertEqual(plan.parse_deployed(text)["sha"], "a" * 40)
        self.assertEqual(plan.parse_deployed(text)["prev"], "b" * 40)
        self.assertEqual(plan.parse_deployed("sha rolled-back\nprev " + ("c" * 7) + "\n")["sha"], "rolled-back")
        self.assertIsNone(plan.parse_deployed("").get("sha"))

    def test_redact_hides_tokens_and_keeps_hashes(self):
        raw = "Authorization: Bearer abc.def-123\nHA_PUB_TOKEN=secretvalue\n" + ("ab" * 32)
        cleaned = plan.redact(raw)
        self.assertNotIn("abc.def-123", cleaned)
        self.assertNotIn("secretvalue", cleaned)
        self.assertIn("ab" * 32, cleaned)
        self.assertIn("[redacted]", cleaned)


if __name__ == "__main__":
    unittest.main()
