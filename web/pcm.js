// Capture the user's input without monitoring it back through their speakers.
// Batching keeps message traffic low. No lossy browser codec is involved.
class KymaInput extends AudioWorkletProcessor {
  constructor() {
    super();
    this.samples = new Float32Array(8192);
    this.used = 0;
    this.peak = 0;
    this.done = false;
    this.port.onmessage = ({ data }) => {
      if (data === "stop") {
        this.done = true;
        this.flush();
        this.port.postMessage({ done: true });
      }
    };
  }
  flush() {
    if (!this.used) return;
    const pcm = this.samples.slice(0, this.used);
    this.port.postMessage({ pcm, channels: this.channels, peak: this.peak }, [pcm.buffer]);
    this.used = 0;
    this.peak = 0;
  }
  process(inputs) {
    if (this.done) return false;
    const input = inputs[0];
    if (!input.length) return true;
    this.channels ||= Math.min(2, input.length);
    for (let i = 0; i < input[0].length; i++) {
      for (let channel = 0; channel < this.channels; channel++) {
        const sample = (input[channel] || input[0])[i];
        this.peak = Math.max(this.peak, Math.abs(sample));
        this.samples[this.used++] = sample;
      }
      if (this.used === this.samples.length) this.flush();
    }
    return true;
  }
}
registerProcessor("kyma-input", KymaInput);
