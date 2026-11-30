// モックの代わりの音(WebAudio)。減衰する倍音少しのサイン波。本物のピアノの音ではない。

export interface Voice {
  start: number;
  /** すぐ止める(まだ鳴っていなければ鳴らさない) */
  cancel(): void;
}

export class MockSynth {
  private ctx: AudioContext | null = null;
  private master: GainNode | null = null;
  private wave: PeriodicWave | null = null;

  static get supported(): boolean {
    return typeof window !== "undefined" && typeof window.AudioContext !== "undefined";
  }

  /** AudioContext を作る(ユーザーの操作の中で呼ぶと鳴らせるようになる) */
  ensure(): AudioContext | null {
    if (!MockSynth.supported) return null;
    if (!this.ctx) {
      const ctx = new AudioContext({ latencyHint: "interactive" });
      const comp = ctx.createDynamicsCompressor();
      comp.threshold.value = -12;
      comp.ratio.value = 4;
      const master = ctx.createGain();
      master.gain.value = 0.6;
      master.connect(comp).connect(ctx.destination);
      const amps = [0, 1, 0.42, 0.22, 0.12, 0.06, 0.03];
      const real = new Float32Array(amps.length);
      const imag = Float32Array.from(amps);
      this.wave = ctx.createPeriodicWave(real, imag);
      this.ctx = ctx;
      this.master = master;
    }
    if (this.ctx.state === "suspended") void this.ctx.resume();
    return this.ctx;
  }

  get sampleRate(): number {
    return this.ctx?.sampleRate ?? 48000;
  }

  /** いまの時刻(秒)。AudioContext がなければ画面の時計 */
  now(): number {
    return this.ctx ? this.ctx.currentTime : performance.now() / 1000;
  }

  latency(): number {
    if (!this.ctx) return 0;
    return (this.ctx.outputLatency || 0) + (this.ctx.baseLatency || 0);
  }

  /**
   * 1 音を鳴らす。start・release は AudioContext の時刻(秒)。
   * release が null なら自然に減衰して消える。
   * bend: ピッチベンドの折れ線 [AudioContext の時刻, セント](時刻の昇順)。点の間は直線、前後は端の値
   */
  voice(f0: number, vel: number, start: number, release: number | null, bend?: readonly (readonly [number, number])[]): Voice | null {
    const ctx = this.ensure();
    if (!ctx || !this.master || !this.wave) return null;
    const osc = ctx.createOscillator();
    osc.setPeriodicWave(this.wave);
    osc.frequency.value = f0;
    if (bend && bend.length) {
      // 鳴りはじめの値を置き、そのあとの折れ点へ直線で
      let c0 = bend[0][1];
      for (let i = 1; i < bend.length; i++) {
        const [ta, ca] = bend[i - 1];
        const [tb, cb] = bend[i];
        if (start >= tb) c0 = cb;
        else if (start > ta) c0 = ca + ((cb - ca) * (start - ta)) / (tb - ta);
      }
      osc.detune.setValueAtTime(c0, start);
      for (const [t, c] of bend) if (t > start) osc.detune.linearRampToValueAtTime(c, t);
    }
    const lp = ctx.createBiquadFilter();
    lp.type = "lowpass";
    lp.frequency.value = Math.min(18000, f0 * (2 + (vel / 127) * 10));
    const g = ctx.createGain();
    const amp = 0.28 * Math.pow(vel / 127, 1.6);
    // 低い音ほど長く響く
    const tau = Math.min(6, Math.max(0.35, 2.2 * Math.sqrt(261.6 / f0)));
    const t0 = Math.max(start, ctx.currentTime);
    g.gain.setValueAtTime(0, t0);
    g.gain.linearRampToValueAtTime(amp, t0 + 0.004);
    g.gain.setTargetAtTime(0, t0 + 0.004, tau);
    let end = t0 + tau * 7;
    if (release !== null && release < end) {
      const r = Math.max(release, t0 + 0.01);
      g.gain.setTargetAtTime(0, r, 0.06);
      end = r + 0.5;
    }
    osc.connect(lp).connect(g).connect(this.master);
    osc.start(t0);
    osc.stop(end);
    osc.onended = () => {
      osc.disconnect();
      g.disconnect();
    };
    let done = false;
    return {
      start: t0,
      cancel: () => {
        if (done) return;
        done = true;
        const now = ctx.currentTime;
        if (t0 > now + 0.005) {
          osc.stop(0);
          return;
        }
        const p = g.gain as AudioParam & { cancelAndHoldAtTime?: (t: number) => void };
        if (p.cancelAndHoldAtTime) p.cancelAndHoldAtTime(now);
        else {
          p.cancelScheduledValues(now);
          p.setValueAtTime(p.value, now);
        }
        p.setTargetAtTime(0, now, 0.015);
        osc.stop(now + 0.12);
      },
    };
  }
}
