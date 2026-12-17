class FullDuplexPcmCapture extends AudioWorkletProcessor {
  constructor(options) {
    super();
    const {targetRate, frameSamples} = options?.processorOptions ?? {};
    if (frameSamples) {
      this.rate = targetRate ?? sampleRate;
      this.frame = new Int16Array(frameSamples);
      this.offset = this.phase = this.sum = this.count = 0;
    }
  }

  // Fixed-duration packets for clients that expect a lower sample rate.
  captureFrame(channel) {
    for (const sample of channel) {
      this.sum += sample;
      this.count++;
      this.phase += this.rate;
      if (this.phase < sampleRate) continue;
      this.phase -= sampleRate;
      this.frame[this.offset++] = Math.round(32767 * Math.max(-1, Math.min(1, this.sum / this.count)));
      this.sum = this.count = 0;
      if (this.offset === this.frame.length) {
        const pcm = this.frame;
        this.frame = new Int16Array(pcm.length);
        this.offset = 0;
        this.port.postMessage(pcm.buffer, [pcm.buffer]);
      }
    }
  }

  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (!channel || channel.length === 0) return true;
    if (this.frame) {
      this.captureFrame(channel);
      return true;
    }
    const pcm = new Int16Array(channel.length);
    for (let index = 0; index < channel.length; index += 1) {
      const sample = Math.max(-1, Math.min(1, channel[index]));
      pcm[index] = sample < 0 ? sample * 32768 : sample * 32767;
    }
    this.port.postMessage(pcm.buffer, [pcm.buffer]);
    return true;
  }
}

registerProcessor('fullduplex-pcm-capture', FullDuplexPcmCapture);
