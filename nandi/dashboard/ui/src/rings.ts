// The dial around the hologram: the last 40 seconds of Nandi's real work, bent into four rings,
// one per lane in a turn's order from the outside in: hear (speech recognition), think (memory
// recall and the model), act (tools), speak (Nandi's voice). Now is at the top, like a clock's
// hand; the past trails behind it, so a request draws itself around Nandi as it happens.
// A background job's model call (research, diagnosis) is drawn dashed on the think ring.
// Approved as concept C on 2026-12-16 (data/design/redesign/c-instrument.html).

import { store } from "./store";
import { model } from "./model";
import { LANES, type Lane } from "./util";

export const RING_HEX: Record<Lane, string> = { hear: "#FF6FA8", think: "#5AA8FF", act: "#3FF0C8", speak: "#B3A4FF" };
export const WINDOW_SECS = 40;

export class Rings {
  private g: CanvasRenderingContext2D;
  private last = 0;
  /** False: redraw once a second (reduced motion, or a hidden tab) instead of every frame. */
  smooth = true;

  constructor(private canvas: HTMLCanvasElement, private box: HTMLElement) {
    this.g = canvas.getContext("2d")!;
    new ResizeObserver(() => this.size()).observe(box);
    this.size();
    const loop = (ms: number) => {
      requestAnimationFrame(loop);
      if (!this.smooth && ms - this.last < 1000) return;
      if (document.hidden) return;
      this.last = ms;
      this.draw();
    };
    requestAnimationFrame(loop);
  }

  private size(): void {
    const dpr = Math.min(2, devicePixelRatio || 1), w = this.box.clientWidth;
    this.canvas.width = this.canvas.height = Math.max(1, Math.round(w * dpr));
    this.draw();
  }

  draw(): void {
    const g = this.g, W = this.canvas.width, c = W / 2, R = W * 0.485;
    g.clearRect(0, 0, W, W);
    if (!W || !store.loaded) return;
    const t = store.now();
    g.save();
    g.translate(c, c);
    const ang = (tau: number) => -Math.PI / 2 - ((t - tau) / WINDOW_SECS) * Math.PI * 2;
    const font = `${Math.max(10, W * 0.016)}px Bahnschrift, "Segoe UI", sans-serif`;
    // A tick every second, longer every 5 s; every 10 s a label takes the tick's place, so the
    // rings can sit close to the edge and leave the hologram more room (2026-12-16).
    const labels = this.box.clientWidth >= 320;   // too small to read when docked
    for (let s = 0; s < WINDOW_SECS; s++) {
      const a = ang(t - s), long = s % 5 === 0, len = W * (long ? 0.018 : 0.009);
      if (labels && s % 10 === 0 && s) {
        g.fillStyle = "rgba(142,151,184,.8)";
        g.font = font; g.textAlign = "center"; g.textBaseline = "middle";
        g.fillText(`${s}s`, Math.cos(a) * (R - W * 0.013), Math.sin(a) * (R - W * 0.013));
        continue;
      }
      g.strokeStyle = `rgba(150,170,230,${long ? 0.34 : 0.13})`;
      g.lineWidth = Math.max(1, W / 900);
      g.beginPath();
      g.moveTo(Math.cos(a) * R, Math.sin(a) * R);
      g.lineTo(Math.cos(a) * (R - len), Math.sin(a) * (R - len));
      g.stroke();
    }
    const lo = t - WINDOW_SECS;
    const segs = model().segs.filter(s => s.end > lo && s.start < t);
    LANES.forEach((lane, i) => {
      // Outer ring 0.05 of the dial in from the edge, then 0.026 apart: the innermost ring's
      // inside is 0.70 of the dial across (was 0.64), the room the hologram gets.
      const r = R - W * (0.05 + i * 0.026), lw = W * 0.011;
      g.lineCap = "round";
      g.strokeStyle = "rgba(150,170,230,.07)"; g.lineWidth = lw; g.setLineDash([]);
      g.beginPath(); g.arc(0, 0, r, 0, Math.PI * 2); g.stroke();
      for (const s of segs) {
        if (s.lane !== lane) continue;
        const a0 = Math.max(s.start, lo), a1 = Math.min(isFinite(s.end) ? Math.max(s.end, s.start + 0.25) : t, t);
        if (a1 <= a0) continue;
        const live = !isFinite(s.end) || s.end > t - 0.3;
        const failed = !s.ok && isFinite(s.end);
        g.strokeStyle = failed ? "#FF5A3D" : RING_HEX[lane];
        g.globalAlpha = s.bg ? 0.45 : live ? 1 : 0.6;
        g.setLineDash(s.bg ? [lw * 0.6, lw * 1.4] : []);
        g.shadowColor = g.strokeStyle as string; g.shadowBlur = live && !s.bg ? W * 0.02 : 0;
        g.lineWidth = lw;
        g.beginPath(); g.arc(0, 0, r, ang(a1), ang(a0), true); g.stroke();
      }
      g.globalAlpha = 1; g.shadowBlur = 0; g.setLineDash([]);
    });
    // Now: the hand at the top.
    g.strokeStyle = "rgba(238,240,250,.85)"; g.lineWidth = Math.max(1, W / 520);
    g.beginPath(); g.moveTo(0, -R - W * 0.004); g.lineTo(0, -(R - W * 0.145)); g.stroke();
    g.fillStyle = "#EEF0FA"; g.beginPath(); g.arc(0, -R - W * 0.004, W * 0.005, 0, Math.PI * 2); g.fill();
    g.restore();
  }
}
