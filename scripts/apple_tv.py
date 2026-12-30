"""Feed Apple TV playback metadata to the matrix process."""

import argparse
import asyncio
from functools import partial
import grp
import io
import json
import math
import os
from pathlib import Path
import signal
import sys
import tempfile
import unicodedata

import pyatv
if __package__:
    from .tv_sports import SportsFeed, poll_game
else:
    from tv_sports import SportsFeed, poll_game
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


def volume_level(atv):
    try:
        if atv.features.get_feature(FeatureName.Volume).state != FeatureState.Available:
            return None
        level = atv.audio.volume
    except NotSupportedError:
        return None
    return round(level) if 0 <= level <= 100 else None


def playback_progress(playing):
    if playing.device_state.name in ("Idle", "Stopped"):
        return None
    position, duration = playing.position, playing.total_time
    if (position is None or duration is None or not math.isfinite(position)
            or not math.isfinite(duration) or position < 0 or duration <= 0):
        return None
    return min(position / duration, 1.0)


def music_info(playing, app):
    if not app or playing.device_state.name in ("Idle", "Stopped"):
        return None
    if ((app.identifier or "").lower() not in ("com.apple.tvmusic", "com.apple.music")
            and (app.name or "").casefold() not in ("music", "apple music")):
        return None
    if not playing.title:
        return None
    info = {"artist": panel_text(playing.artist), "album": panel_text(playing.album)}
    if playback_progress(playing) is not None:
        info.update(position=int(playing.position), duration=int(playing.total_time))
    return info


def cover_pixels(data):
    from PIL import Image, ImageOps
    if not data or len(data) > 4 * 1024 * 1024:
        return ""
    if data[4:8] == b"ftyp":
        # Apple Music can switch from JPEG to HEIC between songs.
        from pillow_heif import open_heif
        cover = open_heif(data)
        if max(cover.size) > 4096:
            return ""
        image = cover.to_pillow()
    else:
        image = Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP"))
    with image:
        if max(image.size) > 4096:
            return ""
        return ImageOps.fit(image.convert("RGB"), (32, 32), Image.Resampling.LANCZOS).tobytes().hex()


class AlbumCover:
    def __init__(self):
        self.track = None
        self.task = None

    def clear(self):
        if self.task is not None:
            self.task.cancel()
        self.track = self.task = None

    @staticmethod
    async def fetch(metadata):
        while True:
            try:
                art = await asyncio.wait_for(metadata.artwork(width=96), timeout=5)
                if art:
                    pixels = await asyncio.to_thread(cover_pixels, art.bytes)
                    if pixels:
                        return pixels
            except Exception as error:
                print(f"Album artwork unavailable ({type(error).__name__})", flush=True)
            await asyncio.sleep(3)

    def current(self, metadata, playing):
        track = (playing.title, playing.artist, playing.album, playing.content_identifier)
        if track != self.track:
            self.clear()
            self.track = track
            self.task = asyncio.create_task(self.fetch(metadata))
        # Only consume the current track's result, even if a cancelled request
        # from a previous track finishes late.
        return self.task.result() if self.task.done() else ""


def publish(path, title, detail="", state="", volume=None, progress=None, *, reader_group=None, music=None, game=None, app="", remaining=-1):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({"title": title, "app": app, "remaining": remaining, "detail": detail, "state": state,
                                     "volume": volume, "progress": progress, "music": music, "game": game}))
    if reader_group is not None:
        os.chown(temporary, -1, reader_group)
        temporary.chmod(0o640)
    temporary.replace(path)


async def follow_game(update, selection):
    league, event = selection.split(":")
    update("Fetching game", "ESPN")
    await poll_game(league, event, lambda game: update("Sports", game=game))
    # Keep the final score on screen until the controller stops the display.
    await asyncio.Event().wait()


async def monitor(update, credentials, name, bose_configured=False):
    sports = SportsFeed()
    loop = asyncio.get_running_loop()
    storage = FileStorage(str(credentials), loop)
    await storage.load()
    while True:
        atv = None
        cover = AlbumCover()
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
                music = music_info(playing, app)
                if music is not None:
                    music["cover"] = cover.current(atv.metadata, playing)
                else:
                    cover.clear()
                broadcast = " ".join(filter(None, (title, panel_text(playing.series_name),
                                                     panel_text(playing.artist)))) if state in ("PLAYING", "PAUSED") and not music else ""
                game = sports.current(broadcast)
                if game:
                    music = None
                source = panel_text(app.name) if app and state not in ("IDLE", "STOPPED") else ""
                if source and detail == source:
                    detail = ""
                progress = playback_progress(playing)
                remaining = -1 if progress is None else max(0, math.ceil(playing.total_time - playing.position))
                update(title, detail, state, None if bose_configured else volume_level(atv),
                       progress, music, game, source, remaining)

                await asyncio.sleep(3)
        except Exception as error:
            print(f"Apple TV connection unavailable ({type(error).__name__})", flush=True)
            update("Apple TV unavailable", "Retrying connection")
        finally:
            cover.clear()
            sports.current("")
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
        write_status = partial(publish, path, reader_group=reader_group)
        playback_details = ("Connecting to Apple TV", "", "")
        playback_fraction = None
        current_app = ""
        seconds_left = -1
        track = matchup = None
        write_status(*playback_details)
        child = await asyncio.create_subprocess_exec(args.binary, "--apple-tv", str(path))
        exited = asyncio.create_task(child.wait())
        stopped = asyncio.create_task(stopping.wait())
        bose_config = args.storage.with_name("bose-volume.json")
        bose_configured = bose_config.is_file()
        bose_volume = None

        def set_bose_volume(value):
            nonlocal bose_volume
            if value != bose_volume:
                bose_volume = value
                write_status(*playback_details, volume=bose_volume, progress=playback_fraction, music=track, game=matchup, app=current_app, remaining=seconds_left)

        def update_playback(title, detail="", state="", volume=None, progress=None, music=None, game=None, app="", remaining=-1):
            nonlocal playback_details, playback_fraction, track, matchup, current_app
            nonlocal seconds_left
            seconds_left = remaining
            current_app = app
            track, matchup = music, game
            playback_details = (title, detail, state)
            playback_fraction = progress
            write_status(*playback_details, volume=bose_volume if bose_configured else volume, progress=progress, music=track, game=matchup, app=current_app, remaining=seconds_left)

        bose_task = None
        if bose_configured:
            try:
                from bose_volume import monitor_volume
                bose_task = asyncio.create_task(monitor_volume(bose_config, set_bose_volume))
            except ImportError:
                print("Install pybose in the controller environment to read Bose volume.", flush=True)
        source = (follow_game(update_playback, args.game) if args.game else
                  monitor(update_playback, args.storage, args.name, bose_configured))
        playback = asyncio.create_task(source)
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
    parser.add_argument("--game", default="")
    parser.add_argument("--name", default="")
    raise SystemExit(asyncio.run(run(parser.parse_args())))
