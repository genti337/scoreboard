"""Read volume from a Bose Smart soundbar configured on this Pi."""

import argparse
import asyncio
from contextlib import suppress
from getpass import getpass
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from pybose import BoseAuth, BoseDiscovery, BoseSpeaker


def save_config(path, config, auth):
    config["tokens"] = {**auth.getCachedToken(), "azure_refresh_token": auth.get_azure_refresh_token()}
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(config, handle)
            handle.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def volume_label(volume):
    if volume.get("muted") is True:
        return "BOSE MUTED"
    level = volume.get("value")
    if type(level) is int and 0 <= level <= 100:
        return f"BOSE {level}%"
    return ""


def speaker_for(config, auth):
    return BoseSpeaker(host=config["host"], device_id=config["device_id"], bose_auth=auth,
                       request_timeout=3, auto_reconnect=False)


async def monitor_volume(path, update):
    while True:
        speaker = None
        retry_delay = 0
        try:
            config = json.loads(path.read_text())
            tokens = config["tokens"]
            auth = BoseAuth()
            auth.set_access_token(tokens["access_token"], tokens["refresh_token"], tokens["bose_person_id"])
            auth.set_azure_refresh_token(tokens["azure_refresh_token"])
            if not auth.is_token_valid():
                await asyncio.to_thread(auth.do_token_refresh)
                save_config(path, config, auth)
            speaker = speaker_for(config, auth)
            await asyncio.wait_for(speaker.connect(), timeout=8)
            while auth.is_token_valid():
                volume = await asyncio.wait_for(speaker.get_audio_volume(), timeout=4)
                update(volume_label(volume))
                await asyncio.sleep(3)
        except Exception as error:
            update("")
            print(f"Bose volume unavailable ({type(error).__name__})", flush=True)
            retry_delay = 10
        finally:
            if speaker is not None:
                with suppress(Exception):
                    await asyncio.wait_for(speaker.disconnect(), timeout=3)
        if retry_delay:
            await asyncio.sleep(retry_delay)


async def pair(path):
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
    config = {"host": device["IP"], "device_id": device["GUID"]}
    auth = BoseAuth()
    email = input("Bose account email: ").strip()
    password = getpass("Bose account password: ")
    await asyncio.to_thread(auth.getControlToken, email, password)
    speaker = speaker_for(config, auth)
    try:
        await asyncio.wait_for(speaker.connect(), timeout=8)
        label = volume_label(await asyncio.wait_for(speaker.get_audio_volume(), timeout=4))
        if not label:
            raise ValueError("No volume returned")
        save_config(path, config, auth)
        print(f"Soundbar volume verified: {label}")
    finally:
        await speaker.disconnect()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--storage", required=True, type=Path)
    try:
        asyncio.run(pair(parser.parse_args().storage))
    except Exception as error:
        raise SystemExit(f"Bose setup failed ({type(error).__name__}). Check account sign-in and network access.") from None
