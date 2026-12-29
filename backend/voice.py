"""Voice input: passes the microphone's sound to Deepgram and sends the words back live."""

import asyncio
import json
from urllib.parse import urlencode, urlsplit

import websockets
from fastapi import WebSocket, WebSocketDisconnect
from websockets.asyncio.client import ClientConnection

from backend import settings

DEEPGRAM_URL = "wss://api.deepgram.com/v2/listen"
LISTEN = {"model": "flux-general-en-v1.5", "encoding": "linear16", "sample_rate": 16000}
CONNECT_SECONDS = 10
LAST_WORDS_SECONDS = 2  # how long Stop waits for the end of the last sentence
CONNECTION_LOST = "Lost the connection to Deepgram."


class VoiceError(Exception):
    """A problem to show the user."""


def from_this_computer(origin: str | None) -> bool:
    """Browsers let any website open a WebSocket to localhost, and this one spends the user's Deepgram credit."""
    return urlsplit(origin or "").hostname in ("localhost", "127.0.0.1")


async def transcribe(browser: WebSocket) -> None:
    """Send {"text", "final"} for each change to the current sentence, or {"error"}, until the browser stops."""
    if not from_this_computer(browser.headers.get("origin")):
        await browser.close()
        return
    await browser.accept()
    try:
        async with await connect() as deepgram:
            await pass_on(browser, deepgram)
    except VoiceError as error:
        await browser.send_json({"error": str(error)})
    except WebSocketDisconnect:
        return
    await browser.close()


async def connect() -> ClientConnection:
    key = settings.get("deepgram_key")
    if not key:
        raise VoiceError("Add a Deepgram API key in Settings first.")
    try:
        return await websockets.connect(
            f"{DEEPGRAM_URL}?{urlencode(LISTEN)}",
            additional_headers={"Authorization": f"Token {key}"},
            open_timeout=CONNECT_SECONDS,
            close_timeout=1,
        )
    except websockets.InvalidStatus as error:
        status = error.response.status_code
        if status in (401, 403):
            raise VoiceError("Deepgram refused the API key. Check it in Settings.")
        raise VoiceError(f"Deepgram answered with an error ({status}).")
    except (OSError, websockets.WebSocketException):  # a timeout is an OSError too
        raise VoiceError("Can't reach Deepgram.")


async def pass_on(browser: WebSocket, deepgram: ClientConnection) -> None:
    """Pass sound one way and words the other until the browser stops or either side is lost."""
    stopping = asyncio.Event()
    sound = asyncio.create_task(send_sound(browser, deepgram, stopping))
    words = asyncio.create_task(send_words(deepgram, browser, stopping))
    try:
        done, _ = await asyncio.wait({sound, words}, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()  # raises what went wrong
        await asyncio.wait({words}, timeout=LAST_WORDS_SECONDS)
    finally:
        sound.cancel()
        words.cancel()
        await asyncio.gather(sound, words, return_exceptions=True)


async def send_sound(browser: WebSocket, deepgram: ClientConnection, stopping: asyncio.Event) -> None:
    """Pass sound on until the browser sends any text, which means stop."""
    while True:
        message = await browser.receive()
        if message["type"] == "websocket.disconnect":
            raise WebSocketDisconnect(message["code"])
        try:
            if message.get("bytes"):
                await deepgram.send(message["bytes"])
            else:
                stopping.set()
                await deepgram.send(json.dumps({"type": "ForceEndTurn"}))
                return
        except websockets.ConnectionClosed:
            raise VoiceError(CONNECTION_LOST)


async def send_words(deepgram: ClientConnection, browser: WebSocket, stopping: asyncio.Event) -> None:
    """Pass each change to the sentence on; ends with the first finished sentence after Stop."""
    try:
        async for data in deepgram:
            message = json.loads(data)
            if message["type"] == "Error":
                raise VoiceError("Deepgram reported an error.")
            if message["type"] != "TurnInfo":
                continue
            final = message["event"] == "EndOfTurn"
            await browser.send_json({"text": message["transcript"], "final": final})
            if final and stopping.is_set():
                return
    except websockets.ConnectionClosed:
        pass
    raise VoiceError(CONNECTION_LOST)
