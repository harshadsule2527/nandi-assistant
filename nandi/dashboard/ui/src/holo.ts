// The Nandi hologram: the approved v2 particle head (data/design/logo/index.html), ported as a
// module and driven by Nandi's live state instead of the demo tour. The drawing, the particle
// pools and every state's behaviour are the original's; what changed is only who sets the state.
//
//   rest    breathing slowly, keeping watch          listen  light flows in through the ears
//   wake    a burst as it hears its name             think   dust spirals into the tripundra
//   tool    a crescent circles the horns             speak   the bell swings, words ripple out
//   error   horizontal tears, like a broken signal   offline the light dims and greys
//
// Listening and speaking follow the real sound when the voice process reports it (setLevels:
// your voice as Nandi hears it, and Nandi's own voice as it plays). When it doesn't (voice not
// running, or an older voice process), they fall back to the original's steady rhythm.

export type HoloState = "rest" | "wake" | "listen" | "think" | "tool" | "speak" | "error";

const PATHS: Record<string, string> = {
  head: "M76 64 Q100 52 124 64 L120 98 Q116 114 117 128 Q117 147 100 148 Q83 147 83 128 Q84 114 80 98 Z",
  hornL: "M82 62 C66 58 52 44 57 20 C61 36 71 47 88 55",
  hornR: "M118 62 C134 58 148 44 143 20 C139 36 129 47 112 55",
  earL: "M80 72 C68 64 50 64 36 74 C48 84 66 84 81 80",
  earR: "M120 72 C132 64 150 64 164 74 C152 84 134 84 119 80",
  innerL: "M78 75 C68 71 56 71 46 75",
  innerR: "M122 75 C132 71 144 71 154 75",
  eyeL: "M85 89 Q90.5 84 96 89 Q90.5 92 85 89 Z",
  eyeR: "M104 89 Q109.5 84 115 89 Q109.5 92 104 89 Z",
  trip: "M91 66 H109 M89 71 H111 M91 76 H109",
  muzzle: "M87 121 Q100 125 113 121",
  garland: "M83 147 Q100 157 117 147",
  bell: "M95 155 Q95 165 90 170 H110 Q105 165 105 155 Q100 151 95 155 Z",
};
const STATE_IDS: HoloState[] = ["rest", "wake", "listen", "think", "tool", "speak", "error"];
const LANE: Record<string, number[]> = { listen: [1, .44, .66], think: [.35, .66, 1], tool: [.25, .94, .78], speak: [.70, .64, 1], error: [1, .30, .22] };
const PAL = [[1, .44, .66], [.35, .66, 1], [.25, .94, .78], [.70, .64, 1]];   // hear, think, act, speak as light
const frac = (v: number) => v - Math.floor(v);
const hash = (n: number) => frac(Math.sin(n * 127.1) * 43758.5453);

function sampleShape(count: number): [number, number, number][] {
  const S = 3, W = 600, c = document.createElement("canvas");
  c.width = c.height = W;
  const g = c.getContext("2d", { willReadFrequently: true })!;
  const P = (k: string) => new Path2D(PATHS[k]);
  g.setTransform(S, 0, 0, S, 0, 0);
  g.fillStyle = "#fff";
  for (const k of ["head", "hornL", "hornR", "earL", "earR", "bell"]) g.fill(P(k));
  const fill = g.getImageData(0, 0, W, W).data;
  g.clearRect(0, 0, 200, 200);
  g.strokeStyle = "#fff"; g.lineWidth = 1.5; g.lineCap = "round"; g.lineJoin = "round";
  for (const k of Object.keys(PATHS)) g.stroke(P(k));
  g.fill(P("eyeL")); g.fill(P("eyeR"));
  const dot = (x: number, y: number, rx: number, ry: number, rot: number) => { g.beginPath(); g.ellipse(x, y, rx, ry, rot, 0, Math.PI * 2); g.fill(); };
  dot(92.5, 134, 2.8, 1.7, 0.61); dot(107.5, 134, 2.8, 1.7, -0.61); dot(100, 173.5, 2.4, 2.4, 0); dot(100, 71, 2.6, 2.6, 0);
  const line = g.getImageData(0, 0, W, W).data;
  const pts: [number, number, number][] = [];
  for (let guard = 0; pts.length < count && guard < 3e6; guard++) {
    const x = Math.random() * 200, y = Math.random() * 200;
    const k = ((((y * S) | 0) * W + ((x * S) | 0)) * 4) + 3;
    if (line[k] > 128) pts.push([x, y, 1]);
    else if (fill[k] > 128 && Math.random() < 0.3) pts.push([x, y, 0]);
  }
  return pts;
}
function regionOf(x: number, y: number): number {
  if (y > 150) return 5;                                            // bell
  if (x > 86 && x < 114 && y > 62 && y < 80) return 4;              // forehead, the tripundra
  if (y > 83 && y < 93 && ((x > 84 && x < 97) || (x > 103 && x < 116))) return 6;  // eyes
  if (y > 60 && y < 88 && x < 82) return 1;                         // left ear
  if (y > 60 && y < 88 && x > 118) return 2;                        // right ear
  if (y < 62 && (x < 88 || x > 112)) return 3;                      // horns
  return 0;
}

const NB = 8200, NR = 900, NW = 520, NV = 520, NBASE = 460, NBEAM = 240;
const N = NB + NR + NW + NV + NBASE + NBEAM;
const VIEW = 135, YOFF = 35;   // frames horn tips to the projector ring

export class Hologram {
  private tx = new Float32Array(N); private ty = new Float32Array(N); private tz = new Float32Array(N);
  private ph1 = new Float32Array(N); private ph2 = new Float32Array(N); private fr1 = new Float32Array(N); private fr2 = new Float32Array(N);
  private rx = new Float32Array(N); private ry = new Float32Array(N); private rz = new Float32Array(N);
  private edge = new Uint8Array(N); private kind = new Uint8Array(N); private dust = new Uint8Array(N); private hue = new Float32Array(N);
  private out = new Float32Array(N * 7);
  private draw: () => void;
  private pxs = 1;
  private cy_ = 1; private sy_ = 0; private cp_ = 1; private sp_ = 0;
  private state: HoloState = "rest";
  private W: Record<HoloState, number> = { rest: 1, wake: 0, listen: 0, think: 0, tool: 0, speak: 0, error: 0 };
  private stateAge = 0; private wakeAge = 99;
  private t = 2; private last = performance.now(); private yaw = 0; private pitch = 0.14;
  private aim: [number, number] | null = null;
  private presence = 1;          // 1 lit, 0 dimmed (Nandi isn't running)
  private presenceTarget = 1;
  private micLive: number | null = null;     // measured levels, 0..1, or null when not reported
  private spkLive: number | null = null;
  private micS = 0;                         // the same, smoothed between the 10-a-second reports
  private spkS = 0;
  /** False: hold still (reduced motion); state changes still show, as a still pose. */
  animate = true;
  /** How large the head is drawn in its stage (1 = the logo study's framing). */
  private view = VIEW;
  private stillFrames = 0;
  private visible = true;

  constructor(private canvas: HTMLCanvasElement, private stage: HTMLElement) {
    const pts = sampleShape(NB);
    for (let i = 0; i < N; i++) {
      this.ph1[i] = Math.random() * 6.283; this.ph2[i] = Math.random() * 6.283;
      this.fr1[i] = 0.6 + Math.random() * 1.6; this.fr2[i] = 0.6 + Math.random() * 1.6;
      const a = Math.random() * 6.283, b = Math.acos(2 * Math.random() - 1);
      this.rx[i] = Math.sin(b) * Math.cos(a); this.ry[i] = Math.sin(b) * Math.sin(a); this.rz[i] = Math.cos(b);
    }
    for (let i = 0; i < NB; i++) {
      const [x, y, e] = pts[i % pts.length];
      const k = regionOf(x, y), nx = (x - 100) / 30, ny = (y - 105) / 48;
      const dome = 22 * Math.sqrt(Math.max(0, 1 - nx * nx - ny * ny * 0.8));
      this.tx[i] = x - 100; this.ty[i] = y - 100; this.edge[i] = e; this.kind[i] = k;
      this.tz[i] = (k === 1 || k === 2) ? -4 + (Math.random() - 0.5) * 5
        : k === 3 ? -8 + (Math.random() - 0.5) * 4
        : e ? dome * 0.95 + 1 : (Math.random() * 2 - 1) * dome * 0.85;
      this.dust[i] = !e && Math.random() < 0.16 ? 1 : 0;
      this.hue[i] = (x + y) / 420 + (Math.random() - 0.5) * 0.06;
    }
    this.draw = this.makeSurface();
    this.canvas.addEventListener("webglcontextlost", e => { e.preventDefault(); });
    this.canvas.addEventListener("webglcontextrestored", () => {
      try { this.draw = this.makeSurface(); this.stillFrames = 0; this.kick(); } catch { /* wait for next frame */ }
    });
    new ResizeObserver(() => this.resize()).observe(stage);
    stage.addEventListener("pointermove", e => { const r = stage.getBoundingClientRect(); this.aim = [(e.clientX - r.left) / r.width - 0.5, (e.clientY - r.top) / r.height - 0.5]; });
    stage.addEventListener("pointerleave", () => { this.aim = null; });
    document.addEventListener("visibilitychange", () => { this.visible = !document.hidden; if (this.visible) this.kick(); });
    this.resize();
    requestAnimationFrame(n => this.frame(n));
  }

  setState(id: HoloState): void {
    if (id === this.state) return;
    if (id === "wake" || (id === "listen" && this.state === "rest")) this.wakeAge = 0;
    this.state = id;
    this.stateAge = 0;
    this.stillFrames = 0;
    this.kick();
  }
  /** Measured levels (0..1) from the voice process, or null to use the drawn rhythm. */
  setLevels(mic: number | null, speaker: number | null): void { this.micLive = mic; this.spkLive = speaker; }
  setPresence(lit: boolean): void { this.presenceTarget = lit ? 1 : 0; this.stillFrames = 0; this.kick(); }
  setAnimate(on: boolean): void { this.animate = on; this.stillFrames = 0; this.kick(); }
  /** Draw the head larger (or smaller) in its stage; 1 is the logo study's framing. */
  setZoom(z: number): void {
    const v = VIEW / Math.max(0.5, Math.min(2, z));
    if (v === this.view) return;
    this.view = v; this.stillFrames = 0; this.kick();
  }

  // Browsers that throttle rAF (background tabs, some embedded panes) still get a frame per change.
  private kicked = false;
  private kick(): void {
    if (this.kicked) return;
    this.kicked = true;
    setTimeout(() => { this.kicked = false; this.frame(performance.now(), true); }, 30);
  }

  private resize(): void {
    const dpr = Math.min(2, devicePixelRatio || 1), w = this.stage.clientWidth, h = this.stage.clientHeight || w;
    const side = Math.max(1, Math.min(w, h));
    this.canvas.width = this.canvas.height = Math.round(side * dpr);
    this.canvas.style.width = this.canvas.style.height = `${side}px`;
    this.pxs = (dpr * side) / 560;
    this.stillFrames = 0;
    this.kick();
  }

  private makeSurface(): () => void {
    const out = this.out, canvas = this.canvas;
    const gl = canvas.getContext("webgl2", { alpha: false, antialias: false, premultipliedAlpha: false });
    if (gl) {
      const sh = (type: number, src: string) => {
        const s = gl.createShader(type)!; gl.shaderSource(s, src); gl.compileShader(s);
        if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s) || "shader");
        return s;
      };
      const prog = gl.createProgram()!;
      gl.attachShader(prog, sh(gl.VERTEX_SHADER, `#version 300 es
        in vec2 aPos; in float aSize; in vec4 aCol; uniform float uHalo; out vec4 vCol;
        void main() { gl_Position = vec4(aPos, 0.0, 1.0); gl_PointSize = aSize * mix(1.0, 7.0, uHalo); vCol = aCol; }`));
      gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, `#version 300 es
        precision highp float; in vec4 vCol; uniform float uHalo; out vec4 o;
        void main() { vec2 p = gl_PointCoord * 2.0 - 1.0; float d = dot(p, p); if (d > 1.0) discard;
          float a = uHalo > 0.5 ? exp(-d * 3.0) * 0.085 : exp(-d * 5.0);
          o = vec4(vCol.rgb * vCol.a * a, 1.0); }`));
      gl.linkProgram(prog);
      if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(prog) || "link");
      gl.useProgram(prog);
      const buf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buf); gl.bufferData(gl.ARRAY_BUFFER, out.byteLength, gl.DYNAMIC_DRAW);
      const attr = (name: string, size: number, off: number) => { const l = gl.getAttribLocation(prog, name); gl.enableVertexAttribArray(l); gl.vertexAttribPointer(l, size, gl.FLOAT, false, 28, off); };
      attr("aPos", 2, 0); attr("aSize", 1, 8); attr("aCol", 4, 12);
      const uHalo = gl.getUniformLocation(prog, "uHalo");
      gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE);
      return () => {
        if (gl.isContextLost()) return;
        gl.viewport(0, 0, canvas.width, canvas.height);
        gl.clearColor(0.016, 0.024, 0.051, 1); gl.clear(gl.COLOR_BUFFER_BIT);
        gl.bufferSubData(gl.ARRAY_BUFFER, 0, out);
        gl.uniform1f(uHalo, 1); gl.drawArrays(gl.POINTS, 0, N);
        gl.uniform1f(uHalo, 0); gl.drawArrays(gl.POINTS, 0, N);
      };
    }
    const c2 = canvas.getContext("2d");
    if (!c2) throw new Error("neither WebGL2 nor 2D canvas is available");
    return () => {
      const w = canvas.width, h = canvas.height;
      c2.globalCompositeOperation = "source-over"; c2.fillStyle = "#04060d"; c2.fillRect(0, 0, w, h);
      c2.globalCompositeOperation = "lighter";
      for (let j = 0; j < N; j++) {
        const o = j * 7, a = out[o + 6]; if (a < 0.02) continue;
        const s = Math.max(1, out[o + 2] * 0.7), px = ((out[o] + 1) / 2) * w, py = ((1 - out[o + 1]) / 2) * h;
        c2.fillStyle = `rgba(${(out[o + 3] * 255) | 0},${(out[o + 4] * 255) | 0},${(out[o + 5] * 255) | 0},${Math.min(1, a)})`;
        c2.fillRect(px - s / 2, py - s / 2, s, s);
      }
    };
  }

  private put(j: number, x: number, y: number, z: number, s: number, r: number, g: number, b: number, a: number): void {
    const { cy_, sy_, cp_, sp_, out } = this;
    const x1 = x * cy_ + z * sy_, z1 = -x * sy_ + z * cy_;
    const y1 = y * cp_ - z1 * sp_, z2 = y * sp_ + z1 * cp_;
    const f = 420 / (420 - z2), o = j * 7;
    // Dimmed (offline): the light greys and fades, so "not running" never reads as "resting".
    const p = this.presence, grey = (r + g + b) / 3;
    const view = this.view;
    out[o] = (x1 * f) / view; out[o + 1] = -(y1 * f - YOFF) / view; out[o + 2] = s * f * this.pxs * (VIEW / view);
    out[o + 3] = grey + (r - grey) * p; out[o + 4] = grey + (g - grey) * p; out[o + 5] = grey + (b - grey) * p;
    out[o + 6] = a * (0.28 + 0.72 * p);
  }

  private frame(now: number, manual = false): void {
    if (!manual) requestAnimationFrame(n => this.frame(n));
    const dt = Math.min(1, (now - this.last) / 1000);   // real elapsed time, so a slow or paused tab catches up
    if (dt <= 0 && !manual) return;
    this.last = now;
    // Held still: draw a few frames so a state change settles into its pose, then stop drawing.
    if (!this.animate) {
      if (this.stillFrames > 40) return;
      this.stillFrames++;
      // Animation frames may not come (a background tab, a throttled pane): finish settling on a timer.
      if (manual) this.kick();
    } else if (!this.visible) return;
    const step = this.animate ? dt : 0.12;
    if (this.animate) this.t += dt;
    this.stateAge += step; this.wakeAge += this.animate ? dt : 99;
    if (this.state === "wake" && this.stateAge > 1.8) { this.state = "listen"; this.stateAge = 0; }
    const k = 1 - Math.exp(-step * 4);
    for (const s of STATE_IDS) this.W[s] += ((s === this.state ? 1 : 0) - this.W[s]) * k;
    this.presence += (this.presenceTarget - this.presence) * (1 - Math.exp(-step * 3));
    const { W, t } = this;
    const wL = W.listen, wT = W.think, wO = W.tool, wS = W.speak, wE = W.error;

    const tyaw = this.aim ? this.aim[0] * 0.8 : 0.24 * Math.sin(t * 0.33), tpit = this.aim ? 0.14 + this.aim[1] * 0.35 : 0.14 + 0.04 * Math.sin(t * 0.21);
    this.yaw += (tyaw - this.yaw) * (1 - Math.exp(-step * 3)); this.pitch += (tpit - this.pitch) * (1 - Math.exp(-step * 3));
    this.cy_ = Math.cos(this.yaw); this.sy_ = Math.sin(this.yaw); this.cp_ = Math.cos(this.pitch); this.sp_ = Math.sin(this.pitch);

    const ease = 1 - Math.exp(-step * 18);
    if (this.micLive != null) this.micS += (this.micLive - this.micS) * ease;
    if (this.spkLive != null) this.spkS += (this.spkLive - this.spkS) * ease;
    const lev = this.micLive != null ? 0.35 + 0.65 * this.micS
      : 0.35 + 0.65 * Math.min(1, Math.max(0, 0.5 + 0.5 * Math.sin(t * 3.1) * Math.sin(t * 1.7 + 1) + 0.25 * Math.sin(t * 11)));
    const syl = this.spkLive != null ? this.spkS : Math.min(1, Math.abs(Math.sin(t * 7.5)) * (0.6 + 0.4 * Math.sin(t * 1.9)));
    const burst = !this.animate ? 0 : 38 * Math.exp(-3.5 * this.wakeAge) * (1 - Math.exp(-30 * this.wakeAge));
    const flash = !this.animate ? 0 : 1.3 * Math.exp(-2.5 * this.wakeAge);
    const sumW = wL + wT + wO + wS + wE;
    const tint = [0, 0, 0];
    for (const [id, c] of Object.entries(LANE)) for (let q = 0; q < 3; q++) tint[q] += (c[q] * W[id as HoloState]) / Math.max(sumW, 1e-4);
    const tAmt = Math.min(1, sumW) * (0.42 + 0.45 * wE);
    const breathe = 1 + 0.012 * Math.sin(t * 1.3) - 0.03 * wT;
    const ringR = frac(t * 0.8) * 150, glitchT = Math.floor(t * 9), stepOn = Math.floor(t * 5) % 3;
    const swing = wS * 0.28 * Math.sin(t * 6.5), cs = Math.cos(swing), sn = Math.sin(swing);
    const { tx, ty, tz, fr1, fr2, ph1, ph2, edge, kind, dust, hue, rx, ry, rz } = this;
    const col = [0, 0, 0];
    const pal = (h: number) => {
      h = frac(h) * 4; const i = Math.floor(h), f = h - i, s = f * f * (3 - 2 * f), A = PAL[i], B = PAL[(i + 1) % 4];
      col[0] = A[0] + (B[0] - A[0]) * s; col[1] = A[1] + (B[1] - A[1]) * s; col[2] = A[2] + (B[2] - A[2]) * s;
    };

    let j = 0;
    for (let i = 0; i < NB; i++, j++) {   // the head itself
      let x = tx[i] * breathe, y = ty[i] * breathe, z = tz[i];
      const jit = 0.5 + 1.1 * wT;
      x += jit * Math.sin(t * fr1[i] + ph1[i]); y += jit * Math.cos(t * fr2[i] + ph2[i]);
      let a = edge[i] ? 0.68 : 0.3;
      const size = edge[i] ? 2.3 : 1.6;
      const kd = kind[i];
      if (kd === 6) a *= 1.3;
      if (dust[i]) {   // light drifts off like smoke; while thinking it spirals into the forehead
        const q = frac(t * (0.12 + 0.25 * wT) * fr1[i] + ph2[i]), r = Math.hypot(x, y) || 1;
        const ox = x + (x / r) * q * 16, oy = y + (y / r) * q * 16 - q * 6;
        const fx = x * (1 - q), fy = (y + 29) * (1 - q), sp = (1 - q) * 1.6 * (i % 2 ? 1 : -1);
        const ix = fx * Math.cos(sp) - fy * Math.sin(sp), iy = fx * Math.sin(sp) + fy * Math.cos(sp) - 29;
        x = ox + (ix - ox) * wT; y = oy + (iy - oy) * wT; a *= (1 - q * (1 - wT)) * 0.9 * (1 + wT);
      }
      if (wL > 0.001) {   // ripples spreading from the ears
        for (const ex of [-60, 60]) {
          const dx = x - ex, dy = y + 26, d = Math.hypot(dx, dy) || 1;
          const wv = Math.sin(d * 0.2 - t * 7) * Math.exp(-d * 0.018) * lev * wL * 3;
          x += (dx / d) * wv; y += (dy / d) * wv;
        }
        if (kd === 1 || kd === 2) a *= 1 + wL * lev * 0.8;
      }
      if (wT > 0.001) {   // draws in a little and the tripundra glows
        const c = 1 - 0.06 * wT;
        x *= c; y = (y + 29) * c - 29;
        if (kd === 4) a *= 1 + wT * (1.6 + 0.9 * Math.sin(t * 4));
      }
      if (wO > 0.001 && kd === 4) {   // the three lines light up in turn while work runs
        const ln = Math.max(0, Math.min(2, Math.round((ty[i] + 34) / 5)));
        a *= 1 + wO * (ln === stepOn ? 1.8 : -0.3);
      }
      if (wS > 0.001) {
        if (kd === 5) { const dx = x, dy = y - 50; x = dx * cs - dy * sn; y = dx * sn + dy * cs + 50; a *= 1 + wS * syl * 1.2; }
        const dx = x, dy = y - 66, d = Math.hypot(dx, dy) || 1;
        const push = Math.exp(-((d - ringR) ** 2) / 90) * 4 * syl * wS;
        x += (dx / d) * push; y += (dy / d) * push; a *= 1 + wS * syl * 0.35;
      }
      if (burst > 0.01) { const r = 0.4 + 0.6 * hash(i * 0.731); x += rx[i] * burst * r; y += ry[i] * burst * r; z += rz[i] * burst * r; }
      if (wE > 0.001) {   // horizontal tears, like a broken signal
        const band = Math.floor((y + 100) / 9), h = hash(band * 13.1 + glitchT);
        if (h > 0.76) x += (hash(band * 7.7 + glitchT) - 0.5) * 24 * wE;
        if (hash(i * 0.37 + Math.floor(t * 20)) > 0.86) a *= 1 - 0.6 * wE;
      }
      pal(hue[i] + t * 0.03);
      const br = 1 + flash;
      this.put(j, x, y, z, size, (col[0] + (tint[0] - col[0]) * tAmt) * br, (col[1] + (tint[1] - col[1]) * tAmt) * br, (col[2] + (tint[2] - col[2]) * tAmt) * br, a);
    }
    for (let i = 0; i < NR; i++, j++) {   // a crescent orbiting the horns while a tool runs
      const th = (i / NR) * 6.283 + (hash(i) - 0.5) * 0.05, r = 96 + (hash(i * 3.3) - 0.5) * 4, ang = th + t * 1.6;
      const x = r * Math.cos(ang), y = 0, z = r * Math.sin(ang);
      const ct = Math.cos(0.38), st = Math.sin(0.38), y2 = y * ct - z * st, z2 = y * st + z * ct;
      const cz = Math.cos(-0.25), sz = Math.sin(-0.25), x3 = x * cz - y2 * sz, y3 = x * sz + y2 * cz;
      const crescent = Math.pow(0.5 + 0.5 * Math.cos(th), 2.5);
      this.put(j, x3, y3 - 34, z2, 2.3, LANE.tool[0], LANE.tool[1], LANE.tool[2], 1.4 * crescent * wO);
    }
    for (let i = 0; i < NW; i++, j++) {   // whispers flowing in to each ear while listening
      const side = i % 2 ? 1 : -1, q = frac(t * 0.42 * fr1[i] + ph1[i]), e = q * q * (3 - 2 * q);
      const sx = side * (150 + hash(i) * 22), sy = -62 + hash(i * 1.9) * 76, ex = side * 60, ey = -26;
      const x = sx + (ex - sx) * e, y = sy + (ey - sy) * e + Math.sin(Math.PI * q) * (hash(i * 5.1) - 0.5) * 30;
      this.put(j, x, y, (hash(i * 2.7) - 0.5) * 20, 2.1, LANE.listen[0], LANE.listen[1], LANE.listen[2], Math.sin(Math.PI * q) * wL * (0.6 + 0.8 * lev));
    }
    for (let i = 0; i < NV; i++, j++) {   // its voice: light thrown out from the bell while speaking
      const side = i % 2 ? 1 : -1, ang = (hash(i * 4.4) - 0.5) * 1.6, q = frac(t * 0.55 * fr2[i] + ph2[i]);
      const dx = side * Math.cos(ang), dy = Math.sin(ang);
      this.put(j, dx * (12 + q * 130), 66 + dy * (12 + q * 130), (hash(i * 6.1) - 0.5) * 30, 1.8, LANE.speak[0], LANE.speak[1], LANE.speak[2], (1 - q) * wS * (0.5 + 0.9 * syl));
    }
    for (let i = 0; i < NBASE; i++, j++) {   // the projector: a turning ring of light below
      const th = hash(i * 9.7) * 6.283 + t * 0.25, rr = i % 3 === 0 ? 34 : i % 3 === 1 ? 54 : 8 * hash(i * 2.2);
      const r = rr + (hash(i * 3.1) - 0.5) * 3;
      pal(0.25 + hash(i) * 0.25 + t * 0.03);
      this.put(j, r * Math.cos(th), 122, r * Math.sin(th), 1.6, col[0], col[1], col[2], 0.45 + 0.2 * Math.sin(t * 2 + i));
    }
    for (let i = 0; i < NBEAM; i++, j++) {   // and a faint beam rising from it
      const q = frac(t * 0.22 * fr1[i] + ph1[i]), x0 = (hash(i * 1.3) - 0.5) * 70, z0 = (hash(i * 8.3) - 0.5) * 30;
      this.put(j, x0 * (1 - q * 0.45), 122 - q * 64, z0 * (1 - q * 0.45), 1.4, 0.35, 0.66, 1, Math.sin(Math.PI * q) * 0.3);
    }
    this.draw();
  }
}
