// Adapted from Return7-T/nano-live2d-studio (MIT, see LICENSE)
class AudioLipSyncAnalyzer {
  ctx = null;
  analyser = null;
  stream = null;
  micSource = null;
  // Local audio file playback state
  audioEl = null;
  fileSource = null;
  fileObjectUrl = null;
  fileName = null;
  filePlaying = false;
  onFileStateChange = null;
  timeData = null;
  freqData = null;
  smoothOpen = 0;
  smoothForm = 0.25;
  smoothFunnel = 0;
  smoothPucker = 0;
  smoothBars = new Array(12).fill(0);
  micRunning = false;
  setFileStateListener(cb) {
    this.onFileStateChange = cb;
  }
  ensureAudioContext() {
    if (!this.ctx) {
      this.ctx = new AudioContext();
    }
    if (this.ctx.state === "suspended") {
      void this.ctx.resume();
    }
    if (!this.analyser) {
      this.analyser = this.ctx.createAnalyser();
      this.analyser.fftSize = 512;
      this.analyser.smoothingTimeConstant = 0.52;
      this.timeData = new Uint8Array(new ArrayBuffer(this.analyser.frequencyBinCount));
      this.freqData = new Uint8Array(new ArrayBuffer(this.analyser.frequencyBinCount));
    }
    return { ctx: this.ctx, analyser: this.analyser };
  }
  async start() {
    this.stopMic();
    if (!navigator.mediaDevices?.getUserMedia) {
      throw new Error("\u5F53\u524D\u6D4F\u89C8\u5668\u4E0D\u652F\u6301\u9EA6\u514B\u98CE\u8BBF\u95EE");
    }
    this.stream = await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
    const { ctx, analyser } = this.ensureAudioContext();
    this.micSource = ctx.createMediaStreamSource(this.stream);
    this.micSource.connect(analyser);
    this.micRunning = true;
  }
  stopMic() {
    this.micRunning = false;
    if (this.micSource) {
      try {
        this.micSource.disconnect();
      } catch {
      }
      this.micSource = null;
    }
    if (this.stream) {
      this.stream.getTracks().forEach((t) => t.stop());
      this.stream = null;
    }
    if (!this.filePlaying) {
      this.resetSmoothing();
    }
  }
  stop() {
    this.stopMic();
    this.stopFile();
    if (this.ctx) {
      void this.ctx.close();
      this.ctx = null;
    }
    this.analyser = null;
    this.timeData = null;
    this.freqData = null;
    this.resetSmoothing();
  }
  resetSmoothing() {
    this.smoothOpen = 0;
    this.smoothForm = 0.25;
    this.smoothFunnel = 0;
    this.smoothPucker = 0;
    this.smoothBars.fill(0);
  }
  async loadAudioFile(file) {
    this.stopFile();
    const { ctx, analyser } = this.ensureAudioContext();
    if (this.fileObjectUrl) {
      URL.revokeObjectURL(this.fileObjectUrl);
      this.fileObjectUrl = null;
    }
    const url = URL.createObjectURL(file);
    this.fileObjectUrl = url;
    this.fileName = file.name;
    const el = new Audio();
    el.src = url;
    el.crossOrigin = "anonymous";
    el.preload = "auto";
    el.onended = () => {
      this.filePlaying = false;
      this.onFileStateChange?.(false, this.fileName);
    };
    el.onpause = () => {
      this.filePlaying = false;
      this.onFileStateChange?.(false, this.fileName);
    };
    el.onplay = () => {
      this.filePlaying = true;
      this.onFileStateChange?.(true, this.fileName);
    };
    this.audioEl = el;
    this.fileSource = ctx.createMediaElementSource(el);
    this.fileSource.connect(analyser);
    this.fileSource.connect(ctx.destination);
    await el.play();
    this.filePlaying = true;
    this.onFileStateChange?.(true, this.fileName);
  }
  async toggleFilePlayback() {
    if (!this.audioEl) return;
    if (this.ctx?.state === "suspended") {
      await this.ctx.resume();
    }
    if (this.audioEl.paused) {
      if (this.audioEl.ended) this.audioEl.currentTime = 0;
      await this.audioEl.play();
    } else {
      this.audioEl.pause();
    }
  }
  stopFile() {
    this.filePlaying = false;
    if (this.audioEl) {
      this.audioEl.pause();
      this.audioEl.src = "";
      this.audioEl = null;
    }
    if (this.fileSource) {
      try {
        this.fileSource.disconnect();
      } catch {
      }
      this.fileSource = null;
    }
    if (this.fileObjectUrl) {
      URL.revokeObjectURL(this.fileObjectUrl);
      this.fileObjectUrl = null;
    }
    this.fileName = null;
    this.onFileStateChange?.(false, null);
  }
  isRunning() {
    return this.micRunning || this.filePlaying;
  }
  isMicRunning() {
    return this.micRunning;
  }
  isFilePlaying() {
    return this.filePlaying;
  }
  getFileName() {
    return this.fileName;
  }
  sample() {
    if (!this.isRunning() || !this.analyser || !this.timeData || !this.freqData || !this.ctx) {
      return {
        open: 0,
        form: 0.25,
        funnel: 0,
        pucker: 0,
        vowel: "closed",
        level: 0,
        bars: this.smoothBars.map(() => 0)
      };
    }
    this.analyser.getByteTimeDomainData(this.timeData);
    let sumSq = 0;
    for (let i = 0; i < this.timeData.length; i++) {
      const v = (this.timeData[i] - 128) / 128;
      sumSq += v * v;
    }
    const rms = Math.sqrt(sumSq / this.timeData.length);
    const targetOpen = Math.max(0, Math.min(1, (rms - 0.014) * 7.2));
    this.smoothOpen += (targetOpen - this.smoothOpen) * 0.42;
    this.analyser.getByteFrequencyData(this.freqData);
    const binHz = this.ctx.sampleRate / this.analyser.fftSize;
    const bandEnergy = (loHz, hiHz) => {
      const i0 = Math.max(1, Math.floor(loHz / binHz));
      const i1 = Math.min(this.freqData.length - 1, Math.ceil(hiHz / binHz));
      let sum = 0;
      for (let i = i0; i <= i1; i++) sum += this.freqData[i];
      return sum / Math.max(1, i1 - i0 + 1);
    };
    const eLow = bandEnergy(180, 480);
    const eF1 = bandEnergy(480, 950);
    const eF2 = bandEnergy(950, 2400);
    const eF3 = bandEnergy(2400, 5200);
    const total = Math.max(1, eLow + eF1 + eF2 + eF3);
    const rLow = eLow / total;
    const rF1 = eF1 / total;
    const rF2 = eF2 / total;
    const rHigh = (eF2 + eF3) / total;
    let vowel = "closed";
    let targetForm = 0.25;
    let targetFunnel = 0;
    let targetPucker = 0;
    if (this.smoothOpen > 0.07) {
      if (rLow > 0.4 && rHigh < 0.3) {
        vowel = "U";
        targetForm = -0.18;
        targetFunnel = 0.36;
        targetPucker = 0.82;
      } else if (rF1 > 0.31 && rLow > 0.26 && rHigh < 0.36) {
        vowel = "O";
        targetForm = -0.05;
        targetFunnel = 0.88;
        targetPucker = 0.28;
      } else if (rHigh > 0.44 && rF1 < 0.28) {
        vowel = "I";
        targetForm = 0.86;
        targetFunnel = 0;
        targetPucker = 0;
      } else if (rF2 > 0.28 && rF1 >= 0.24) {
        vowel = "E";
        targetForm = 0.58;
        targetFunnel = 0.06;
        targetPucker = 0;
      } else {
        vowel = "A";
        targetForm = 0.22;
        targetFunnel = 0.08;
        targetPucker = 0;
      }
    }
    const alpha = 0.3;
    this.smoothForm += (targetForm - this.smoothForm) * alpha;
    this.smoothFunnel += (targetFunnel - this.smoothFunnel) * alpha;
    this.smoothPucker += (targetPucker - this.smoothPucker) * alpha;
    const barCount = 12;
    const maxBin = Math.min(this.freqData.length - 1, Math.ceil(4800 / binHz));
    for (let b = 0; b < barCount; b++) {
      const t0 = Math.pow(b / barCount, 1.35);
      const t1 = Math.pow((b + 1) / barCount, 1.35);
      const i0 = Math.max(1, Math.floor(t0 * maxBin));
      const i1 = Math.max(i0, Math.floor(t1 * maxBin));
      let acc = 0;
      for (let i = i0; i <= i1; i++) acc += this.freqData[i];
      const norm = Math.min(1, acc / Math.max(1, i1 - i0 + 1) / 210);
      this.smoothBars[b] += (norm - this.smoothBars[b]) * 0.45;
    }
    return {
      open: this.smoothOpen,
      form: this.smoothForm,
      funnel: this.smoothFunnel,
      pucker: this.smoothPucker,
      vowel,
      level: Math.min(1, rms * 5.8),
      bars: this.smoothBars
    };
  }
}
export {
  AudioLipSyncAnalyzer
};
