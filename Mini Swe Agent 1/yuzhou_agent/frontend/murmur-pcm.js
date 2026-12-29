/* The AudioContext resamples to mono, 16 kHz. Transfer 400 ms at a time. */
class MurmurPCM extends AudioWorkletProcessor {
  constructor() {
    super();
    this.pcm = new Int16Array(6400);
    this.used = 0;
    this.done = false;
    this.port.onmessage = () => {
      this.done = true;
      this.flush(true);
    };
  }
  flush(final) {
    const data = this.pcm.slice(0, this.used).buffer;
    this.port.postMessage({ data, final }, [data]);
    this.used = 0;
  }
  process(inputs) {
    if (this.done) return false;
    const samples = inputs[0][0];
    if (samples) {
      for (const x of samples) {
        this.pcm[this.used++] = Math.round(Math.min(1, Math.max(-1, x)) * 32767);
        if (this.used === this.pcm.length) this.flush(false);
      }
    }
    return true;
  }
}
registerProcessor("murmur-pcm", MurmurPCM);
