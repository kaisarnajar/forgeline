const SAMPLE_RATE = 16000; // must match backend/voice.py

export class Microphone {
  private closed = false;
  private stream: MediaStream | null = null;
  private audio: AudioContext | null = null;

  // Asks the user for permission the first time.
  async open() {
    this.stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 } });
    this.audio = new AudioContext({ sampleRate: SAMPLE_RATE });
    await this.audio.audioWorklet.addModule("/microphone-worklet.js");
    if (this.closed) this.release(); // turned off while the browser was asking
  }

  listen(onSound: (sound: Int16Array<ArrayBuffer>) => void, onUnplugged: () => void) {
    if (this.closed || !this.audio || !this.stream) return;
    const converter = new AudioWorkletNode(this.audio, "microphone", { numberOfOutputs: 0 });
    converter.port.onmessage = (event) => {
      if (!this.closed) onSound(event.data);
    };
    this.stream.getTracks().forEach((track) => (track.onended = onUnplugged)); // our own stop() doesn't fire it
    this.audio.createMediaStreamSource(this.stream).connect(converter);
  }

  close() {
    if (this.closed) return;
    this.closed = true;
    this.release();
  }

  private release() {
    this.stream?.getTracks().forEach((track) => track.stop());
    if (this.audio && this.audio.state !== "closed") this.audio.close();
  }
}
