// Resample the browser rate to 16 kHz and post 20 ms of mono PCM16 at a time.
class Capture extends AudioWorkletProcessor {
  constructor() {
    super()
    this.buffer = new Int16Array(320)
    this.offset = this.phase = this.sum = this.count = 0
  }

  process(inputs) {
    const channel = inputs[0][0]
    if (!channel) return true
    for (const sample of channel) {
      this.sum += sample
      this.count++
      this.phase += 16000
      if (this.phase < sampleRate) continue
      this.phase -= sampleRate
      this.buffer[this.offset++] = Math.round(32767 * Math.max(-1, Math.min(1, this.sum / this.count)))
      this.sum = this.count = 0
      if (this.offset === this.buffer.length) {
        this.port.postMessage(this.buffer.buffer, [this.buffer.buffer])
        this.buffer = new Int16Array(320)
        this.offset = 0
      }
    }
    return true
  }
}
registerProcessor('capture', Capture)
