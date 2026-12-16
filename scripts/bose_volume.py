"""Read volume from a Bose Smart soundbar configured on this Pi."""

import argparse
import asyncio
from contextlib import suppress
from getpass import getpass
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from pybose import BoseAuth, BoseDiscovery, BoseSpeaker
from pybose.BoseSpeaker import BoseRequestException


def save_config(path, config, auth):
    if not config.get("local"):
        config["tokens"] = {**auth.getCachedToken(), "azure_refresh_token": auth.get_azure_refresh_token()}
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(config, handle)
            handle.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def volume_level(volume):
    if volume.get("muted") is True:
        return 0
    level = volume.get("value")
    return level if type(level) is int and 0 <= level <= 100 else None


def speaker_for(config, auth):
    return BoseSpeaker(host=config["host"], device_id=config["device_id"], bose_auth=auth,
                       request_timeout=3, auto_reconnect=False)


async def follow_volume(speaker, auth, local, update):
    revision = 0

    def receive_volume(message):
        nonlocal revision
        if message.get("header", {}).get("resource") != "/audio/volume":
            return
        body = message.get("body")
        level = volume_level(body) if isinstance(body, dict) else None
        if level is not None:
            revision += 1
            update(level)

    receiver = speaker.attach_receiver(receive_volume)
    try:
        interval = 15
        try:
            await asyncio.wait_for(speaker.subscribe(["/audio/volume"]), timeout=4)
        except (BoseRequestException, asyncio.TimeoutError):
            interval = 0.5
        while local or auth.is_token_valid():
            if not speaker.is_connected():
                raise ConnectionError("Bose WebSocket disconnected")
            previous = revision
            volume = await asyncio.wait_for(speaker.get_audio_volume(), timeout=4)
            if previous == revision:
                update(volume_level(volume))
            await asyncio.sleep(interval)
    finally:
        speaker.detach_receiver(receiver)


async def monitor_volume(path, update):
    while True:
        speaker = None
        retry_delay = 0
        try:
            config = json.loads(path.read_text())
            local = config.get("local") is True
            auth = BoseAuth(use_empty_token=local)
            if not local:
                tokens = config["tokens"]
                auth.set_access_token(tokens["access_token"], tokens["refresh_token"], tokens["bose_person_id"])
                auth.set_azure_refresh_token(tokens["azure_refresh_token"])
                if not auth.is_token_valid():
                    await asyncio.to_thread(auth.do_token_refresh)
                    save_config(path, config, auth)
            speaker = speaker_for(config, auth)
            await asyncio.wait_for(speaker.connect(), timeout=8)
            await follow_volume(speaker, auth, local, update)
        except Exception as error:
            update(None)
            print(f"Bose volume unavailable ({type(error).__name__})", flush=True)
            retry_delay = 10
        finally:
            if speaker is not None:
                with suppress(Exception):
                    await asyncio.wait_for(speaker.disconnect(), timeout=3)
        if retry_delay:
            await asyncio.sleep(retry_delay)


async def pair(path, local=False):
    devices = await asyncio.to_thread(BoseDiscovery().discover_devices, timeout=5)
    if not devices:
        raise SystemExit("No Bose speakers found. Wake the soundbar and check that it is on the same network.")
    for index, device in enumerate(devices, 1):
        print(f"{index}. {device['IP']}")
    choice = input("Select the soundbar by IP (number, or q to quit): ").strip()
    if choice.lower() == "q":
        return
    if not choice.isdecimal() or not 1 <= int(choice) <= len(devices):
        raise SystemExit("Invalid selection.")
    device = devices[int(choice) - 1]
    config = {"host": device["IP"], "device_id": device["GUID"], "local": local}
    auth = BoseAuth(use_empty_token=local)
    if not local:
        email = input("Bose account email: ").strip()
        password = getpass("Bose account password: ")
        await asyncio.to_thread(auth.getControlToken, email, password)
    speaker = speaker_for(config, auth)
    try:
        await asyncio.wait_for(speaker.connect(), timeout=8)
        volume = await asyncio.wait_for(speaker.get_audio_volume(), timeout=4)
        level = volume_level(volume)
        if level is None:
            raise ValueError("No volume returned")
        save_config(path, config, auth)
        label = "BOSE MUTED" if volume.get("muted") is True else f"BOSE {level}%"
        print(f"Soundbar volume verified: {label}")
    finally:
        with suppress(Exception):
            await asyncio.wait_for(speaker.disconnect(), timeout=3)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--storage", required=True, type=Path)
    parser.add_argument("--local", action="store_true", help="Test local volume read without account sign-in")
    args = parser.parse_args()
    try:
        asyncio.run(pair(args.storage, local=args.local))
    except BoseRequestException as error:
        result = f"Bose setup failed: {error.method} {error.resource} returned HTTP {error.http_status}"
        if type(error.error_status) is int:
            result += f" (Bose error {error.error_status})"
        if args.local and error.http_status in (401, 403):
            result += ". This soundbar requires an authorized Bose account for this request."
        raise SystemExit(result) from None
    except Exception as error:
        guidance = ("Check that the soundbar is awake and on the same network. It may require Bose sign-in."
                    if args.local else "Check account sign-in and network access.")
        raise SystemExit(f"Bose setup failed ({type(error).__name__}). {guidance}") from None
