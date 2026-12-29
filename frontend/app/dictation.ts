import { useEffect, useRef, useState } from "react";
import { errorText } from "./api";
import { Microphone } from "./microphone";

const SILENCE_MS = 30_000;
const NORMAL_CLOSE = 1000;

export function useDictation(write: (text: string) => void, notify: (text: string, kind?: "info" | "error") => void) {
  const [listening, setListening] = useState(false);
  const microphone = useRef<Microphone | null>(null);
  const socket = useRef<WebSocket | null>(null);
  const silence = useRef<ReturnType<typeof setTimeout>>(undefined);

  async function start(textBefore: string) {
    cancel();
    const mic = new Microphone();
    microphone.current = mic;
    setListening(true);
    try {
      await mic.open();
    } catch (error) {
      mic.close();
      if (microphone.current !== mic) return;
      cancel();
      notify(microphoneProblem(error), "error");
      return;
    }
    if (microphone.current === mic) socket.current = connect(mic, textBefore);
  }

  function connect(mic: Microphone, textBefore: string) {
    const ws = new WebSocket(`${location.origin.replace("http", "ws")}/voice`);
    let before = textBefore;
    let shown = textBefore;
    ws.onopen = () => {
      mic.listen((sound) => ws.send(sound), onUnplugged);
      waitForSilence();
    };
    ws.onmessage = (event) => {
      const message = JSON.parse(event.data);
      if (message.error) return notify(message.error, "error");
      const text = addWords(before, message.text);
      if (text !== shown && microphone.current === mic) waitForSilence();
      shown = text;
      write(text);
      if (message.final) before = text; // the next message starts a new sentence
    };
    ws.onclose = (event) => {
      if (socket.current !== ws) return;
      cancel();
      if (event.code !== NORMAL_CLOSE) notify("Voice input stopped: lost the connection to Forgeline's server.", "error");
    };
    return ws;
  }

  function onUnplugged() {
    stop();
    notify("Voice input stopped: the microphone was disconnected.", "error");
  }

  function waitForSilence() {
    clearTimeout(silence.current);
    silence.current = setTimeout(() => {
      stop();
      notify(`Microphone turned off after ${SILENCE_MS / 1000} seconds of silence.`);
    }, SILENCE_MS);
  }

  // The connection stays open a moment longer, for the last words.
  function stop() {
    if (socket.current?.readyState !== WebSocket.OPEN) return cancel();
    clearTimeout(silence.current);
    microphone.current?.close();
    microphone.current = null;
    socket.current.send("stop");
    setListening(false);
  }

  function cancel() {
    clearTimeout(silence.current);
    microphone.current?.close();
    microphone.current = null;
    if (socket.current) {
      socket.current.onmessage = null;
      socket.current.close();
      socket.current = null;
    }
    setListening(false);
  }

  useEffect(() => cancel, []);

  return { listening, start, stop, cancel };
}

function microphoneProblem(error: unknown) {
  const name = error instanceof DOMException ? error.name : "";
  if (name === "NotAllowedError") return "The microphone is blocked. Allow it for this page in your browser, then try again.";
  if (name === "NotFoundError") return "No microphone found. Connect one, then try again.";
  return `Couldn't use the microphone. ${errorText(error)}`;
}

function addWords(text: string, words: string) {
  if (!text || !words || /\s$/.test(text)) return text + words;
  return `${text} ${words}`;
}
