"""Read-only Pulse/ALSA gain diagnostics for normal satellite playback."""

import asyncio
import json
import logging
import os
import re
import subprocess

log = logging.getLogger("audio_select")
PCM = re.compile(r"Playback (\d+) \[(\d+)%\] \[(-?[\d.]+)dB\] \[(on|off)\]")
AUDIO_APPS = {"mpv", "linux_voice_assistant"}
COMMAND_ENV = {**os.environ, "LC_ALL": "C"}


def _read(*args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=1.0, check=True, env=COMMAND_ENV)
        return result.stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _pulse(kind):
    try:
        rows = json.loads(_read("pactl", "--format=json", "list", kind))
        return rows if isinstance(rows, list) else []
    except ValueError:
        return []


def _gain(volume):
    return [
        [value.get("value_percent"), value.get("db")]
        for value in (volume or {}).values()
    ]


def metrics(sinks, inputs, alsa):
    """Limit the report to device class and gain. Omit Pulse properties and device IDs."""
    by_index = {str(row["index"]): row for row in sinks}
    streams = []
    active = set()
    for stream in inputs:
        props = stream.get("properties", {})
        if props.get("application.name", "").lower() not in AUDIO_APPS:
            continue
        if stream.get("corked") is True:
            continue
        index = str(stream.get("sink"))
        active.add(index)
        streams.append({"device": _device(by_index.get(index, {})),
                        "gain": _gain(stream.get("volume")), "muted": stream.get("mute")})
    output = [
        {"device": _device(row), "gain": _gain(row.get("volume")),
         "base": row.get("base_volume", {}).get("db"), "muted": row.get("mute")}
        for index, row in by_index.items()
        if _device(row) in ("jabra", "bluetooth") or index in active
    ]
    match = PCM.search(alsa)
    mixer = None if match is None else {
        "step": int(match[1]), "percent": int(match[2]), "db": float(match[3]), "enabled": match[4] == "on",
    }
    return {"sinks": output, "playback": streams, "jabra_pcm": mixer}


def _device(sink):
    name = sink.get("name", "").lower()
    if "jabra" in name:
        return "jabra"
    if name.startswith("bluez_output"):
        return "bluetooth"
    return "other" if name else "unknown"


def sample():
    return metrics(_pulse("sinks"), _pulse("sink-inputs"), _read("amixer", "-c", "USB", "sget", "PCM"))


async def observe():
    """Capture startup and gain/playback transitions without polling audio when idle."""
    while True:
        child = None
        try:
            child = await asyncio.create_subprocess_exec(
                "pactl", "subscribe", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                env=COMMAND_ENV,
            )
            last = await asyncio.to_thread(sample)
            log.info("audio gain baseline %s", last)
            loop = asyncio.get_running_loop()
            next_read = 0.0
            while line := await child.stdout.readline():
                if b" on sink " not in line and b" on sink-input " not in line:
                    continue
                await asyncio.sleep(max(0.0, next_read - loop.time()))
                next_read = loop.time() + 0.3
                current = await asyncio.to_thread(sample)
                if current != last:
                    log.info("audio gain transition %s", current)
                    last = current
        except (OSError, ValueError, KeyError, AttributeError) as error:
            log.info("audio gain diagnostic unavailable (%s)", type(error).__name__)
        finally:
            if child is not None and child.returncode is None:
                try:
                    child.terminate()
                except ProcessLookupError:
                    pass
                await child.wait()
        await asyncio.sleep(5)
