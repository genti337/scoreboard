"""Feed Apple TV playback metadata to the matrix process."""

import argparse
import asyncio
import json
from pathlib import Path
import signal
import tempfile
import unicodedata

import pyatv
from pyatv.const import OperatingSystem
from pyatv.exceptions import NotSupportedError
from pyatv.storage.file_storage import FileStorage


def panel_text(value):
    ascii_text = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode()
    return " ".join(ascii_text.split())[:160]


def publish(path, title, detail="", state=""):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({"title": title, "detail": detail, "state": state}))
    temporary.replace(path)


async def monitor(path, credentials, name):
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
                publish(path, "Enter the Apple TV name" if len(matches) > 1 else "Waiting for paired Apple TV")
                await asyncio.sleep(5)
                continue
            atv = await asyncio.wait_for(pyatv.connect(matches[0], loop, storage=storage), timeout=10)
            while True:
                playing = await asyncio.wait_for(atv.metadata.playing(), timeout=6)
                state = playing.device_state.name
                try:
                    app = atv.metadata.app
                except NotSupportedError:
                    app = None
                idle = state in ("Idle", "Stopped")
                title = "Nothing playing" if idle else panel_text(playing.title or playing.series_name)
                detail = panel_text((None if idle else playing.artist) or (app.name if app else ""))
                publish(path, title or "Title unavailable", detail, state.upper())
                await asyncio.sleep(3)
        except Exception as error:
            print(f"Apple TV connection unavailable ({type(error).__name__})", flush=True)
            publish(path, "Apple TV unavailable", "Retrying connection")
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
        path = Path(directory) / "playing.json"
        publish(path, "Connecting to Apple TV")
        child = await asyncio.create_subprocess_exec(args.binary, "--apple-tv", str(path))
        exited = asyncio.create_task(child.wait())
        stopped = asyncio.create_task(stopping.wait())
        playback = asyncio.create_task(monitor(path, args.storage, args.name))
        try:
            done, _ = await asyncio.wait({exited, stopped, playback}, return_when=asyncio.FIRST_COMPLETED)
            if playback in done:
                playback.result()
            return exited.result() if exited in done else 0
        finally:
            playback.cancel()
            stopped.cancel()
            await asyncio.gather(playback, stopped, return_exceptions=True)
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
