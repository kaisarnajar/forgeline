const SAMPLES_PER_CHUNK = 1280; // 80 ms, the size Deepgram recommends

class MicrophoneProcessor extends AudioWorkletProcessor {
  chunk = new Int16Array(SAMPLES_PER_CHUNK);
  filled = 0;

  process([microphone]) {
    for (const sample of microphone[0] ?? []) {
      this.chunk[this.filled++] = Math.max(-1, Math.min(1, sample)) * 32767;
      if (this.filled === SAMPLES_PER_CHUNK) {
        this.port.postMessage(this.chunk);
        this.filled = 0;
      }
    }
    return true; // keep running
  }
}

registerProcessor("microphone", MicrophoneProcessor);
