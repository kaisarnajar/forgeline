import { useEffect, useRef, useState } from "react";
import { errorText } from "./api";
import { Microphone } from "./microphone";

export function useDictation(write: (text: string) => void, onError: (text: string) => void) {
  const [listening, setListening] = useState(false);
  const microphone = useRef<Microphone | null>(null);
  const socket = useRef<WebSocket | null>(null);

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
      onError(`Couldn't use the microphone. ${errorText(error)}`);
      return;
    }
    if (microphone.current === mic) socket.current = connect(mic, textBefore);
  }

  function connect(mic: Microphone, textBefore: string) {
    const ws = new WebSocket(`${location.origin.replace("http", "ws")}/voice`);
    let before = textBefore;
    ws.onopen = () => mic.listen((sound) => ws.send(sound));
    ws.onmessage = (event) => {
      const message = JSON.parse(event.data);
      if (message.error) return onError(message.error);
      const text = addWords(before, message.text);
      write(text);
      if (message.final) before = text; // the next message starts a new sentence
    };
    ws.onclose = () => {
      if (socket.current === ws) cancel();
    };
    return ws;
  }

  // The connection stays open a moment longer, for the last words.
  function stop() {
    if (socket.current?.readyState !== WebSocket.OPEN) return cancel();
    microphone.current?.close();
    socket.current.send("stop");
    setListening(false);
  }

  function cancel() {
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

function addWords(text: string, words: string) {
  if (!text || !words || /\s$/.test(text)) return text + words;
  return `${text} ${words}`;
}
