/**
 * TalkAlive WebGL2 Real-Time Chroma Key Compositor.
 *
 * Red lines honored:
 * 1. Uploads <video> directly as WebGL2 textures (no track-processor API).
 * 2. Never hides source <video> with display:none — callers keep opacity:0; position:absolute; pointer-events:none.
 * 3. Checks video.readyState >= 2 before texImage2D to avoid blank frames / WebGL warnings.
 * 4. Dual-texture crossfade (u_texA / u_texB / u_fadeAlpha) for zero-flash mock clip transitions.
 * 5. Handles webglcontextlost/restored and graceful fallback to native <video> if WebGL2 unavailable.
 * 6. Bottom-anchored + head-safe drawing when compositing into landscape (16:9) frames.
 */

const VERTEX_SHADER_SRC = `#version 300 es
in vec2 a_pos;
in vec2 a_uv;
out vec2 v_uv;
void main() {
  gl_Position = vec4(a_pos, 0.0, 1.0);
  v_uv = a_uv;
}
`;

// YCbCr chroma keying with warm-skin protection + spill suppression + dual-texture crossfade.
const FRAGMENT_SHADER_SRC = `#version 300 es
precision mediump float;

uniform sampler2D u_texA;
uniform sampler2D u_texB;
uniform float u_fadeAlpha;
uniform int u_hasTexB;

uniform vec3 u_keyColor;
uniform float u_similarity;
uniform float u_smoothness;
uniform float u_spill;
uniform int u_enabled;

// Draw transform for cover / head-safe bottom-anchored fit:
// v_uv is canvas [0,1]x[0,1] (origin top-left). Mapped to video UV.
uniform vec2 u_uvScale;
uniform vec2 u_uvOffset;

in vec2 v_uv;
out vec4 outColor;

vec2 rgbToCbCr(vec3 c) {
  float cb = 0.5 - 0.168736 * c.r - 0.331264 * c.g + 0.5 * c.b;
  float cr = 0.5 + 0.5 * c.r - 0.418688 * c.g - 0.081312 * c.b;
  return vec2(cb, cr);
}

void main() {
  vec2 sampleUv = v_uv * u_uvScale + u_uvOffset;
  if (sampleUv.x < 0.0 || sampleUv.x > 1.0 || sampleUv.y < 0.0 || sampleUv.y > 1.0) {
    outColor = vec4(0.0);
    return;
  }

  vec4 colA = texture(u_texA, sampleUv);
  vec4 col = colA;
  if (u_hasTexB == 1 && u_fadeAlpha > 0.001) {
    vec4 colB = texture(u_texB, sampleUv);
    col = mix(colA, colB, clamp(u_fadeAlpha, 0.0, 1.0));
  }

  if (u_enabled == 0) {
    outColor = vec4(col.rgb, 1.0);
    return;
  }

  vec2 chromaKey = rgbToCbCr(u_keyColor);
  vec2 chromaPx = rgbToCbCr(col.rgb);
  float dist = distance(chromaPx, chromaKey);

  // Measure chroma screen excess relative to the other two channels
  float keyIsGreen = step(max(u_keyColor.r, u_keyColor.b), u_keyColor.g);
  float keyIsBlue = step(max(u_keyColor.r, u_keyColor.g), u_keyColor.b) * (1.0 - keyIsGreen);
  float maxRB = max(col.r, col.b);
  float minRB = min(col.r, col.b);
  float maxRG = max(col.r, col.g);
  float minRG = min(col.r, col.g);
  float green_excess = max(0.0, col.g - maxRB);
  float blue_excess = max(0.0, col.b - maxRG);
  float key_excess = keyIsGreen * green_excess + keyIsBlue * blue_excess;

  // Subtle brightness gate to reduce keying neutral dark hair/shadows
  float luma = dot(col.rgb, vec3(0.299, 0.587, 0.114));

  // Warm skin tone mask in CbCr (protects face & hands from alpha erosion & spill desaturation)
  float skinDist = distance(chromaPx, vec2(0.42, 0.62));
  float skinProtect = 1.0 - smoothstep(0.08, 0.18, skinDist);

  float sim = max(0.001, u_similarity);
  float sm = max(0.001, u_smoothness);
  float baseAlpha = smoothstep(sim, sim + sm, dist);
  float alpha = mix(baseAlpha, max(baseAlpha, 0.92), skinProtect * 0.65);

  // Smoothly reduce alpha on dark/fringe pixels carrying strong green/blue screen bounce
  if (keyIsGreen > 0.5 || keyIsBlue > 0.5) {
    float excessAlphaDrop = smoothstep(0.06, 0.18, key_excess) * (1.0 - skinProtect * 0.85);
    alpha *= (1.0 - excessAlphaDrop * 0.90);
  }

  // Dark protection ONLY protects neutral dark pixels without green/blue spill (e.g. black suit/shadows)
  float neutralDarkMask = 1.0 - smoothstep(0.015, 0.06, key_excess);
  if (luma < 0.08) {
    float darkProtect = smoothstep(0.0, 0.08, 0.08 - luma) * 0.45 * neutralDarkMask;
    alpha = max(alpha, darkProtect + alpha * (1.0 - 0.45 * neutralDarkMask));
  }

  // Targeted spill suppression with subtle warm compensation (prevents gray/purple hair fringes)
  vec3 rgb = col.rgb;
  float edgeBand = 1.0 - smoothstep(sim, sim + sm * 2.5 + 0.12, dist);
  float excessBand = smoothstep(0.008, 0.075, key_excess);
  float excessSpillStrength = smoothstep(0.0, 0.72, u_spill);
  float amt = clamp(max(edgeBand * u_spill, excessBand * excessSpillStrength) * (1.0 - skinProtect * 0.72), 0.0, 1.0);
  if (keyIsGreen > 0.5) {
    float cap_g = maxRB * 0.92 + minRB * 0.08;
    float removed = max(0.0, rgb.g - cap_g);
    rgb.g -= removed * amt;
    rgb.r += removed * amt * 0.14;
    rgb.b += removed * amt * 0.06;
  } else if (keyIsBlue > 0.5) {
    float cap_b = maxRG * 0.92 + minRG * 0.08;
    float removed = max(0.0, rgb.b - cap_b);
    rgb.b -= removed * amt;
    rgb.r += removed * amt * 0.12;
    rgb.g += removed * amt * 0.08;
  } else {
    float gray = dot(rgb, vec3(0.299, 0.587, 0.114));
    rgb = mix(rgb, vec3(gray), edgeBand * u_spill * 0.6 * (1.0 - skinProtect * 0.7));
  }

  // Premultiplied-friendly output (canvas configured premultipliedAlpha: false)
  outColor = vec4(clamp(rgb, 0.0, 1.0), clamp(alpha, 0.0, 1.0));
}
`;

export function hexToRgbNorm(hex) {
  const clean = String(hex || '#00FF00').trim().replace(/^#/, '');
  if (!/^[0-9a-fA-F]{6}$/.test(clean)) return [0, 1, 0];
  return [
    parseInt(clean.slice(0, 2), 16) / 255,
    parseInt(clean.slice(2, 4), 16) / 255,
    parseInt(clean.slice(4, 6), 16) / 255,
  ];
}

export function rgbToHex(r, g, b) {
  const toH = (v) => Math.max(0, Math.min(255, Math.round(v))).toString(16).padStart(2, '0');
  return `#${toH(r)}${toH(g)}${toH(b)}`.toUpperCase();
}

function compileShader(gl, type, src) {
  const sh = gl.createShader(type);
  if (!sh) return null;
  gl.shaderSource(sh, src);
  gl.compileShader(sh);
  if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
    console.warn('[ChromaKey] Shader compile error:', gl.getShaderInfoLog(sh));
    gl.deleteShader(sh);
    return null;
  }
  return sh;
}

function createVideoTexture(gl) {
  const tex = gl.createTexture();
  gl.bindTexture(gl.TEXTURE_2D, tex);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
  return tex;
}

/**
 * Compute UV scale/offset mapping canvas UV [0,1]x[0,1] (top-left origin) into video UV.
 * - Portrait (canvasAspect <= 1): cover with subtle top-bias (head safe).
 * - Landscape (canvasAspect > 1): head-safe & bottom-anchored (no floating, no head crop).
 */
export function computeFitUvTransform(videoW, videoH, canvasW, canvasH) {
  if (!videoW || !videoH || !canvasW || !canvasH) {
    return { scaleX: 1, scaleY: 1, offsetX: 0, offsetY: 0 };
  }
  const vAspect = videoW / videoH;
  const cAspect = canvasW / canvasH;

  if (cAspect > 1.05 && vAspect < cAspect) {
    // Landscape container with portrait/narrower video:
    // Contain vertically with small top safe margin (head-safe) and anchor feet/torso at bottom edge.
    const topSafe = 0.04;
    const usableH = 1.0 - topSafe;
    const drawH = usableH;
    const drawW = (drawH * vAspect) / cAspect;
    const scaleX = 1.0 / drawW;
    const scaleY = 1.0 / drawH;
    const offsetX = -(1.0 - drawW) * 0.5 * scaleX;
    const offsetY = -topSafe * scaleY;
    return { scaleX, scaleY, offsetX, offsetY };
  }

  // Portrait (9:16) or matched aspect: cover crop with slight head-safe vertical bias (0.15)
  if (vAspect > cAspect) {
    const scaleX = cAspect / vAspect;
    const offsetX = (1.0 - scaleX) * 0.5;
    return { scaleX, scaleY: 1.0, offsetX, offsetY: 0.0 };
  }
  const scaleY = vAspect / cAspect;
  const offsetY = (1.0 - scaleY) * 0.15;
  return { scaleX: 1.0, scaleY, offsetX: 0.0, offsetY };
}

export class ChromaKeyCompositor {
  constructor(canvasEl, {
    onFirstFrame = null,
    onFallback = null,
  } = {}) {
    this.canvasEl = canvasEl;
    this.onFirstFrame = typeof onFirstFrame === 'function' ? onFirstFrame : null;
    this.onFallback = typeof onFallback === 'function' ? onFallback : null;

    this.gl = null;
    this.program = null;
    this.texA = null;
    this.texB = null;
    this.vao = null;
    this.uniforms = {};
    this.supported = false;
    this.contextLost = false;
    this.hasDrawnFirstFrame = false;

    this.params = {
      enabled: false,
      key_color: '#00FF00',
      similarity: 0.14,
      smoothness: 0.08,
      spill: 0.65,
    };

    this._onContextLost = (e) => {
      e.preventDefault();
      this.contextLost = true;
      this.onFallback?.('webgl_context_lost');
    };
    this._onContextRestored = () => {
      this.contextLost = false;
      this.hasDrawnFirstFrame = false;
      this._initGL();
    };

    this._sampleCanvas = null;
    this._sampleCtx = null;

    if (canvasEl) {
      canvasEl.addEventListener('webglcontextlost', this._onContextLost);
      canvasEl.addEventListener('webglcontextrestored', this._onContextRestored);
      this._initGL();
    }
  }

  _initGL() {
    if (!this.canvasEl) return false;
    let gl = null;
    try {
      gl = this.canvasEl.getContext('webgl2', {
        alpha: true,
        premultipliedAlpha: false,
        antialias: true,
        preserveDrawingBuffer: false,
      });
    } catch {
      gl = null;
    }
    if (!gl) {
      this.supported = false;
      return false;
    }
    const vs = compileShader(gl, gl.VERTEX_SHADER, VERTEX_SHADER_SRC);
    const fs = compileShader(gl, gl.FRAGMENT_SHADER, FRAGMENT_SHADER_SRC);
    if (!vs || !fs) {
      this.supported = false;
      return false;
    }
    const prog = gl.createProgram();
    gl.attachShader(prog, vs);
    gl.attachShader(prog, fs);
    gl.linkProgram(prog);
    gl.deleteShader(vs);
    gl.deleteShader(fs);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
      console.warn('[ChromaKey] Program link error:', gl.getProgramInfoLog(prog));
      gl.deleteProgram(prog);
      this.supported = false;
      return false;
    }

    const vao = gl.createVertexArray();
    gl.bindVertexArray(vao);

    // Fullscreen quad: position (clip space) + uv (origin top-left matching <video>)
    const quadData = new Float32Array([
      -1, -1, 0, 1,
       1, -1, 1, 1,
      -1,  1, 0, 0,
       1,  1, 1, 0,
    ]);
    const vbo = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
    gl.bufferData(gl.ARRAY_BUFFER, quadData, gl.STATIC_DRAW);

    const locPos = gl.getAttribLocation(prog, 'a_pos');
    const locUv = gl.getAttribLocation(prog, 'a_uv');
    gl.enableVertexAttribArray(locPos);
    gl.vertexAttribPointer(locPos, 2, gl.FLOAT, false, 16, 0);
    gl.enableVertexAttribArray(locUv);
    gl.vertexAttribPointer(locUv, 2, gl.FLOAT, false, 16, 8);
    gl.bindVertexArray(null);

    this.gl = gl;
    this.program = prog;
    this.vao = vao;
    this.texA = createVideoTexture(gl);
    this.texB = createVideoTexture(gl);
    this.uniforms = {
      u_texA: gl.getUniformLocation(prog, 'u_texA'),
      u_texB: gl.getUniformLocation(prog, 'u_texB'),
      u_fadeAlpha: gl.getUniformLocation(prog, 'u_fadeAlpha'),
      u_hasTexB: gl.getUniformLocation(prog, 'u_hasTexB'),
      u_keyColor: gl.getUniformLocation(prog, 'u_keyColor'),
      u_similarity: gl.getUniformLocation(prog, 'u_similarity'),
      u_smoothness: gl.getUniformLocation(prog, 'u_smoothness'),
      u_spill: gl.getUniformLocation(prog, 'u_spill'),
      u_enabled: gl.getUniformLocation(prog, 'u_enabled'),
      u_uvScale: gl.getUniformLocation(prog, 'u_uvScale'),
      u_uvOffset: gl.getUniformLocation(prog, 'u_uvOffset'),
    };
    this.supported = true;
    return true;
  }

  setParams(next = {}) {
    if (typeof next.enabled === 'boolean') this.params.enabled = next.enabled;
    if (typeof next.key_color === 'string' && /^#[0-9a-fA-F]{6}$/.test(next.key_color.trim())) {
      this.params.key_color = next.key_color.trim().toUpperCase();
    }
    if (typeof next.similarity === 'number' && Number.isFinite(next.similarity)) {
      this.params.similarity = Math.max(0, Math.min(1, next.similarity));
    }
    if (typeof next.smoothness === 'number' && Number.isFinite(next.smoothness)) {
      this.params.smoothness = Math.max(0, Math.min(1, next.smoothness));
    }
    if (typeof next.spill === 'number' && Number.isFinite(next.spill)) {
      this.params.spill = Math.max(0, Math.min(1, next.spill));
    }
  }

  syncCanvasSize() {
    if (!this.canvasEl) return;
    const rect = this.canvasEl.getBoundingClientRect?.();
    if (!rect || rect.width <= 0 || rect.height <= 0) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const targetW = Math.max(2, Math.round(rect.width * dpr));
    const targetH = Math.max(2, Math.round(rect.height * dpr));
    if (this.canvasEl.width !== targetW || this.canvasEl.height !== targetH) {
      this.canvasEl.width = targetW;
      this.canvasEl.height = targetH;
    }
  }

  _sourceDimensions(el) {
    if (!el) return null;
    if (el.tagName === 'VIDEO') {
      // Red line #3: strictly guard video.readyState >= 2 before texImage2D
      if (el.readyState >= 2 && el.videoWidth > 0 && el.videoHeight > 0) {
        return { w: el.videoWidth, h: el.videoHeight };
      }
      return null;
    }
    if (el.complete && el.naturalWidth > 0 && el.naturalHeight > 0) {
      return { w: el.naturalWidth, h: el.naturalHeight };
    }
    if (el.width > 0 && el.height > 0 && (el.tagName === 'CANVAS' || el.tagName === 'IMAGEBITMAP')) {
      return { w: el.width, h: el.height };
    }
    return null;
  }

  renderFrame(videoA, videoB = null, fadeAlpha = 0) {
    if (!this.supported || this.contextLost || !this.gl || !this.program) {
      return false;
    }
    const dimA = this._sourceDimensions(videoA);
    if (!dimA) return false;

    this.syncCanvasSize();
    const gl = this.gl;
    const w = this.canvasEl.width;
    const h = this.canvasEl.height;
    gl.viewport(0, 0, w, h);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);

    gl.useProgram(this.program);
    gl.bindVertexArray(this.vao);

    try {
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, this.texA);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, videoA);
      gl.uniform1i(this.uniforms.u_texA, 0);

      const dimB = videoB && videoB !== videoA && fadeAlpha > 0.001 ? this._sourceDimensions(videoB) : null;
      if (dimB) {
        gl.activeTexture(gl.TEXTURE1);
        gl.bindTexture(gl.TEXTURE_2D, this.texB);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, videoB);
        gl.uniform1i(this.uniforms.u_texB, 1);
        gl.uniform1i(this.uniforms.u_hasTexB, 1);
        gl.uniform1f(this.uniforms.u_fadeAlpha, Math.max(0, Math.min(1, fadeAlpha)));
      } else {
        gl.uniform1i(this.uniforms.u_hasTexB, 0);
        gl.uniform1f(this.uniforms.u_fadeAlpha, 0);
      }
    } catch {
      // Cross-origin tainted video or transient decoder issue
      return false;
    }

    const fit = computeFitUvTransform(dimA.w, dimA.h, w, h);
    const [r, g, b] = hexToRgbNorm(this.params.key_color);
    gl.uniform3f(this.uniforms.u_keyColor, r, g, b);
    gl.uniform1f(this.uniforms.u_similarity, this.params.similarity);
    gl.uniform1f(this.uniforms.u_smoothness, this.params.smoothness);
    gl.uniform1f(this.uniforms.u_spill, this.params.spill);
    gl.uniform1i(this.uniforms.u_enabled, this.params.enabled ? 1 : 0);
    gl.uniform2f(this.uniforms.u_uvScale, fit.scaleX, fit.scaleY);
    gl.uniform2f(this.uniforms.u_uvOffset, fit.offsetX, fit.offsetY);

    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    gl.bindVertexArray(null);

    if (!this.hasDrawnFirstFrame) {
      this.hasDrawnFirstFrame = true;
      this.onFirstFrame?.();
    }
    return true;
  }

  _ensureSampleCtx(w, h) {
    if (!this._sampleCanvas) {
      this._sampleCanvas = document.createElement('canvas');
      this._sampleCtx = this._sampleCanvas.getContext('2d', { willReadFrequently: true });
    }
    if (this._sampleCanvas.width !== w || this._sampleCanvas.height !== h) {
      this._sampleCanvas.width = w;
      this._sampleCanvas.height = h;
    }
    return this._sampleCtx;
  }

  /**
   * Auto-sample 5x5 patches from top-left and top-right corners of the source <video> or image.
   */
  autoSampleColor(videoEl) {
    const dim = this._sourceDimensions(videoEl);
    if (!dim) return null;
    try {
      const sw = 160;
      const sh = Math.max(90, Math.round((dim.h / dim.w) * sw));
      const ctx = this._ensureSampleCtx(sw, sh);
      if (!ctx) return null;
      ctx.drawImage(videoEl, 0, 0, sw, sh);
      let rSum = 0; let gSum = 0; let bSum = 0; let count = 0;
      const samplePatch = (sx, sy) => {
        const data = ctx.getImageData(sx, sy, 5, 5).data;
        for (let i = 0; i < data.length; i += 4) {
          rSum += data[i];
          gSum += data[i + 1];
          bSum += data[i + 2];
          count += 1;
        }
      };
      samplePatch(4, 4);
      samplePatch(Math.max(4, sw - 9), 4);
      if (count === 0) return null;
      return rgbToHex(rSum / count, gSum / count, bSum / count);
    } catch {
      return null;
    }
  }

  /**
   * Eyedropper color pick at canvas client coordinates (mapped back to source <video> or image).
   */
  pickColorAtClientPoint(videoEl, clientX, clientY) {
    const dim = this._sourceDimensions(videoEl);
    if (!dim || !this.canvasEl) {
      return null;
    }
    const rect = this.canvasEl.getBoundingClientRect();
    if (!rect || rect.width <= 0 || rect.height <= 0) return null;
    const u = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
    const v = Math.max(0, Math.min(1, (clientY - rect.top) / rect.height));
    const fit = computeFitUvTransform(dim.w, dim.h, rect.width, rect.height);
    const su = u * fit.scaleX + fit.offsetX;
    const sv = v * fit.scaleY + fit.offsetY;
    if (su < 0 || su > 1 || sv < 0 || sv > 1) return null;

    try {
      const sw = 180;
      const sh = Math.max(100, Math.round((dim.h / dim.w) * sw));
      const ctx = this._ensureSampleCtx(sw, sh);
      if (!ctx) return null;
      ctx.drawImage(videoEl, 0, 0, sw, sh);
      const px = Math.max(0, Math.min(sw - 1, Math.floor(su * sw)));
      const py = Math.max(0, Math.min(sh - 1, Math.floor(sv * sh)));
      const d = ctx.getImageData(px, py, 1, 1).data;
      return rgbToHex(d[0], d[1], d[2]);
    } catch {
      return null;
    }
  }

  dispose() {
    if (this.canvasEl) {
      this.canvasEl.removeEventListener('webglcontextlost', this._onContextLost);
      this.canvasEl.removeEventListener('webglcontextrestored', this._onContextRestored);
    }
    if (this.gl) {
      if (this.texA) this.gl.deleteTexture(this.texA);
      if (this.texB) this.gl.deleteTexture(this.texB);
      if (this.program) this.gl.deleteProgram(this.program);
      if (this.vao) this.gl.deleteVertexArray(this.vao);
    }
    this.gl = null;
    this.program = null;
    this.supported = false;
  }
}
