"""Feed Apple TV playback metadata to the matrix process."""

import argparse
import asyncio
from functools import partial
import grp
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import unicodedata

import pyatv
from pyatv.const import FeatureName, FeatureState, OperatingSystem
from pyatv.exceptions import NotSupportedError
from pyatv.storage.file_storage import FileStorage


def panel_text(value):
    ascii_text = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode()
    return " ".join(ascii_text.split())[:160]


def playback_text(playing, app):
    state = playing.device_state.name
    app_name = panel_text(app.name) if app else ""
    if state in ("Idle", "Stopped"):
        return "Nothing playing", app_name, state.upper()
    title = panel_text(playing.title) or panel_text(playing.series_name)
    if title:
        return title, panel_text(playing.artist) or app_name, state.upper()
    if app_name:
        return app_name, "Title unavailable", state.upper()
    return "Title unavailable", "", state.upper()


def volume_text(atv):
    try:
        if atv.features.get_feature(FeatureName.Volume).state != FeatureState.Available:
            return ""
        level = atv.audio.volume
    except NotSupportedError:
        return ""
    return f"VOL {level:.0f}%" if 0 <= level <= 100 else ""


def publish(path, title, detail="", state="", *, reader_group=None):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({"title": title, "detail": detail, "state": state}))
    if reader_group is not None:
        os.chown(temporary, -1, reader_group)
        temporary.chmod(0o640)
    temporary.replace(path)


async def monitor(update, credentials, name, read_bose_volume=None):
    loop = asyncio.get_running_loop()
    storage = FileStorage(str(credentials), loop)
    await storage.load()
    while True:
        atv = None
        try:
            devices = await pyatv.scan(loop, timeout=4, storage=storage)
            matches = [device for device in devices if device.device_info.operating_system == OperatingSystem.TvOS
                       and any(service.credentials for service in device.services)
                       and (not name or device.name.casefold() == name.casefold())]
            if len(matches) != 1:
                update("Enter the Apple TV name" if len(matches) > 1 else "Waiting for paired Apple TV")
                await asyncio.sleep(5)
                continue
            atv = await asyncio.wait_for(pyatv.connect(matches[0], loop, storage=storage), timeout=10)
            while True:
                playing = await asyncio.wait_for(atv.metadata.playing(), timeout=6)
                try:
                    app = atv.metadata.app
                except NotSupportedError:
                    app = None
                title, detail, state = playback_text(playing, app)
                volume = read_bose_volume() if read_bose_volume is not None else volume_text(atv)
                update(title, detail, f"{state}  |  {volume}" if volume else state)
                await asyncio.sleep(3)
        except Exception as error:
            print(f"Apple TV connection unavailable ({type(error).__name__})", flush=True)
            update("Apple TV unavailable", "Retrying connection")
        finally:
            if atv is not None:
                await asyncio.gather(*atv.close(), return_exceptions=True)
        await asyncio.sleep(5)


async def run(args):
    loop = asyncio.get_running_loop()
    stopping = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stopping.set)
    with tempfile.TemporaryDirectory(prefix="scoreboard-atv-") as directory:
        status_directory = Path(directory)
        reader_group = None
        if sys.platform == "linux" and os.geteuid() == 0:
            # The matrix library drops to daemon:daemon after hardware setup.
            reader_group = grp.getgrnam("daemon").gr_gid
            os.chown(status_directory, -1, reader_group)
            status_directory.chmod(0o710)
        path = status_directory / "playing.json"
        update = partial(publish, path, reader_group=reader_group)
        update("Connecting to Apple TV")
        child = await asyncio.create_subprocess_exec(args.binary, "--apple-tv", str(path))
        exited = asyncio.create_task(child.wait())
        stopped = asyncio.create_task(stopping.wait())
        bose_config = args.storage.with_name("bose-volume.json")
        bose_configured = bose_config.is_file()
        volume = ""
        def set_bose_volume(value):
            nonlocal volume
            volume = value

        bose_task = None
        if bose_configured:
            try:
                from bose_volume import monitor_volume
                bose_task = asyncio.create_task(monitor_volume(bose_config, set_bose_volume))
            except ImportError:
                print("Install pybose in the controller environment to read Bose volume.", flush=True)
        read_bose_volume = (lambda: volume) if bose_configured else None
        playback = asyncio.create_task(monitor(update, args.storage, args.name, read_bose_volume))
        try:
            done, _ = await asyncio.wait({exited, stopped, playback}, return_when=asyncio.FIRST_COMPLETED)
            if playback in done:
                playback.result()
            return exited.result() if exited in done else 0
        finally:
            playback.cancel()
            stopped.cancel()
            cleanup = [playback, stopped]
            if bose_task is not None:
                bose_task.cancel()
                cleanup.append(bose_task)
            await asyncio.gather(*cleanup, return_exceptions=True)
            if child.returncode is None:
                try:
                    child.terminate()
                except ProcessLookupError:
                    pass
            await exited


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--storage", required=True, type=Path)
    parser.add_argument("--binary", required=True)
    parser.add_argument("--name", default="")
    raise SystemExit(asyncio.run(run(parser.parse_args())))
