/**
 * TalkAlive WebRTC ICE 3s Blackscreen Diagnostics & Weak-Network Monitor.
 * Pure, DOM-free ES module testable under Node (`node --test tests/test_ice_diagnostics.mjs`).
 */

export const ICE_DIAGNOSTIC_TIMEOUT_MS = 3000;
export const WEAK_NET_POLL_INTERVAL_MS = 2000;
export const WEAK_NET_CONSECUTIVE_SAMPLES = 3;
export const WEAK_NET_MIN_FPS = 12;
export const WEAK_NET_MAX_PACKET_LOSS_PCT = 8;

export const DIAG_WORKER_UNREACHABLE = 'WORKER_UNREACHABLE';
export const DIAG_NAT_NEEDS_TURN = 'NAT_NEEDS_TURN';
export const DIAG_TURN_BLOCKED_OR_AUTH_FAIL = 'TURN_BLOCKED_OR_AUTH_FAIL';
export const DIAG_AUTOPLAY_OR_DECODE_STALL = 'AUTOPLAY_OR_DECODE_STALL';

const ROOT_CAUSE_COPY = {
  [DIAG_WORKER_UNREACHABLE]: {
    titleZh: 'GPU 推流 Worker 无法连接',
    titleEn: 'GPU Worker Unreachable',
    summaryZh: 'WebRTC 信令未能抵达 LiveTalking GPU Worker 或协商中断。',
    summaryEn: 'WebRTC signaling could not reach the LiveTalking GPU Worker.',
    actionHintZh: '请检查 GPU Worker 是否已启动、LIVETALKING_URL 是否可达，或运行 talkalive doctor 排查。',
    actionHintEn: 'Verify the GPU Worker is running, check LIVETALKING_URL, or run `talkalive doctor`.',
    canResumePlayback: false,
  },
  [DIAG_NAT_NEEDS_TURN]: {
    titleZh: 'NAT 穿透受阻，需配置 TURN 中继',
    titleEn: 'NAT Traversal Blocked (TURN Required)',
    summaryZh: '3 秒内未建立媒体通道（常见于 AutoDL 容器、云主机或企业防火墙拦截 UDP）。',
    summaryEn: 'No media path established within 3s (common on AutoDL, cloud VMs, or symmetric NAT).',
    actionHintZh: '请为 Runtime 与 Worker 对称配置 Cloudflare Calls TURN 或自建 coturn（见 docs/turn-setup.md）。',
    actionHintEn: 'Configure symmetric TURN (Cloudflare Calls TURN or coturn) on Runtime & Worker (see docs/turn-setup.md).',
    canResumePlayback: false,
  },
  [DIAG_TURN_BLOCKED_OR_AUTH_FAIL]: {
    titleZh: 'TURN 中继连接受阻或认证失败',
    titleEn: 'TURN Relay Blocked or Auth Failed',
    summaryZh: '已配置 TURN 服务器，但 3 秒内仍未打通媒体流，可能是端口被拦或用户名/凭据无效。',
    summaryEn: 'TURN is configured, yet media failed to connect within 3s — port blocked or invalid TURN credentials.',
    actionHintZh: '请核对 TURN 用户名/凭据与端口放行（优先 turns:...:443?transport=tcp），并运行 talkalive doctor 验证。',
    actionHintEn: 'Verify TURN username/credential and firewall ports (prefer turns:...:443?transport=tcp), then run `talkalive doctor`.',
    canResumePlayback: false,
  },
  [DIAG_AUTOPLAY_OR_DECODE_STALL]: {
    titleZh: '画面播放受限或首帧解码停滞',
    titleEn: 'Playback Blocked or Video Decode Stalled',
    summaryZh: 'WebRTC 链路已连通，但浏览器拦截自动播放或尚未渲染出首帧画面。',
    summaryEn: 'WebRTC connected, but browser autoplay policy blocked playback or video decoding stalled.',
    actionHintZh: '点击下方「恢复播放」按钮解除浏览器播放限制，或暂时切回演练模式。',
    actionHintEn: 'Click "Resume Playback" below to unlock browser media playback, or switch to Rehearsal mode.',
    canResumePlayback: true,
  },
};

export function hasTurnConfigured(iceServers = []) {
  if (!Array.isArray(iceServers)) return false;
  for (const entry of iceServers) {
    if (!entry || typeof entry !== 'object') continue;
    const rawUrls = entry.urls;
    const list = Array.isArray(rawUrls) ? rawUrls : (typeof rawUrls === 'string' ? [rawUrls] : []);
    for (const u of list) {
      const low = String(u || '').trim().toLowerCase();
      if (low.startsWith('turn:') || low.startsWith('turns:')) {
        return true;
      }
    }
  }
  return false;
}

export function extractWebRTCStatsSummary(statsIterable) {
  const summary = {
    hasInboundVideo: false,
    framesDecoded: 0,
    framesPerSecond: null,
    packetsReceived: 0,
    packetsLost: 0,
    bytesReceived: 0,
    succeededPairs: 0,
    failedPairs: 0,
    inProgressPairs: 0,
    hasRemoteCandidates: false,
    hasRelayCandidate: false,
    localCandidateTypes: [],
    remoteCandidateTypes: [],
  };
  if (!statsIterable) return summary;

  const localTypes = new Set();
  const remoteTypes = new Set();
  const visit = (stat) => {
    if (!stat || typeof stat !== 'object') return;
    const type = stat.type;
    if (type === 'inbound-rtp' && (stat.kind === 'video' || stat.mediaType === 'video')) {
      summary.hasInboundVideo = true;
      if (Number.isFinite(Number(stat.framesDecoded))) {
        summary.framesDecoded = Math.max(summary.framesDecoded, Number(stat.framesDecoded));
      }
      if (stat.framesPerSecond !== undefined && stat.framesPerSecond !== null && Number.isFinite(Number(stat.framesPerSecond))) {
        summary.framesPerSecond = Number(stat.framesPerSecond);
      }
      if (Number.isFinite(Number(stat.packetsReceived))) {
        summary.packetsReceived += Math.max(0, Number(stat.packetsReceived));
      }
      if (Number.isFinite(Number(stat.packetsLost))) {
        summary.packetsLost += Math.max(0, Number(stat.packetsLost));
      }
      if (Number.isFinite(Number(stat.bytesReceived))) {
        summary.bytesReceived += Math.max(0, Number(stat.bytesReceived));
      }
      return;
    }
    if (type === 'candidate-pair') {
      if (stat.state === 'succeeded' || stat.nominated === true) {
        summary.succeededPairs += 1;
      } else if (stat.state === 'failed') {
        summary.failedPairs += 1;
      } else if (stat.state === 'in-progress' || stat.state === 'waiting') {
        summary.inProgressPairs += 1;
      }
      return;
    }
    if (type === 'local-candidate') {
      const ctype = String(stat.candidateType || '').toLowerCase();
      if (ctype) {
        localTypes.add(ctype);
        if (ctype === 'relay') summary.hasRelayCandidate = true;
      }
      return;
    }
    if (type === 'remote-candidate') {
      summary.hasRemoteCandidates = true;
      const ctype = String(stat.candidateType || '').toLowerCase();
      if (ctype) {
        remoteTypes.add(ctype);
        if (ctype === 'relay') summary.hasRelayCandidate = true;
      }
    }
  };

  if (typeof statsIterable.forEach === 'function') {
    statsIterable.forEach((value) => visit(value));
  } else if (typeof statsIterable[Symbol.iterator] === 'function') {
    for (const item of statsIterable) {
      visit(Array.isArray(item) && item.length === 2 ? item[1] : item);
    }
  }

  summary.localCandidateTypes = Array.from(localTypes);
  summary.remoteCandidateTypes = Array.from(remoteTypes);
  return summary;
}

export function classifyBlackscreenCause({
  stats = null,
  iceServers = [],
  pcState = {},
  videoState = {},
  offerError = null,
} = {}) {
  const s = stats || extractWebRTCStatsSummary([]);
  const conn = String(pcState.connectionState || '').toLowerCase();
  const ice = String(pcState.iceConnectionState || '').toLowerCase();
  const hasRemoteDesc = pcState.hasRemoteDescription !== false;
  const turnEnabled = hasTurnConfigured(iceServers);

  let code;
  if (offerError || !hasRemoteDesc) {
    code = DIAG_WORKER_UNREACHABLE;
  } else if (
    conn === 'connected'
    || ice === 'connected'
    || ice === 'completed'
    || s.succeededPairs > 0
    || s.bytesReceived > 0
    || Boolean(videoState.autoplayBlocked)
  ) {
    code = DIAG_AUTOPLAY_OR_DECODE_STALL;
  } else if (!s.hasRemoteCandidates && pcState.remoteSdpHasCandidates === false) {
    code = DIAG_WORKER_UNREACHABLE;
  } else if (turnEnabled) {
    code = DIAG_TURN_BLOCKED_OR_AUTH_FAIL;
  } else {
    code = DIAG_NAT_NEEDS_TURN;
  }

  const copy = ROOT_CAUSE_COPY[code];
  return {
    code,
    ...copy,
    metrics: {
      videoWidth: Number(videoState.videoWidth || 0),
      framesDecoded: s.framesDecoded,
      bytesReceived: s.bytesReceived,
      succeededPairs: s.succeededPairs,
      connectionState: conn || 'unknown',
      iceConnectionState: ice || 'unknown',
      turnConfigured: turnEnabled,
    },
  };
}

export function formatIceDiagnosticCopy(diag, lang = 'zh') {
  if (!diag) return null;
  const isEn = lang === 'en';
  return {
    code: diag.code,
    title: isEn ? diag.titleEn : diag.titleZh,
    summary: isEn ? diag.summaryEn : diag.summaryZh,
    actionHint: isEn ? diag.actionHintEn : diag.actionHintZh,
    canResumePlayback: Boolean(diag.canResumePlayback),
    resumeLabel: isEn
      ? (diag.canResumePlayback ? 'Resume Playback' : 'Retry Live')
      : (diag.canResumePlayback ? '点击恢复播放' : '重试连接'),
    fallbackLabel: isEn ? 'Switch to Rehearsal' : '切回演练模式',
  };
}

export function formatWeakNetworkText(state, lang = 'zh') {
  const isEn = lang === 'en';
  const parts = [];
  if (Number.isFinite(state?.fps)) {
    parts.push(`${Number(state.fps).toFixed(1)} fps`);
  }
  if (Number.isFinite(state?.lossPct) && state.lossPct > 0) {
    parts.push(isEn ? `${Number(state.lossPct).toFixed(1)}% loss` : `丢包 ${Number(state.lossPct).toFixed(1)}%`);
  }
  const detail = parts.length ? ` · ${parts.join(' · ')}` : '';
  return isEn ? `Weak network${detail}` : `弱网波动${detail}`;
}

export class WeakNetworkMonitor {
  constructor({
    minFps = WEAK_NET_MIN_FPS,
    maxPacketLossPct = WEAK_NET_MAX_PACKET_LOSS_PCT,
    consecutiveThreshold = WEAK_NET_CONSECUTIVE_SAMPLES,
  } = {}) {
    this.minFps = minFps;
    this.maxPacketLossPct = maxPacketLossPct;
    this.consecutiveThreshold = consecutiveThreshold;
    this.reset();
  }

  reset() {
    this._prev = null;
    this._prevTs = null;
    this.consecutiveBadSamples = 0;
    this.active = false;
  }

  pushStats(statsIterable, nowMs = Date.now()) {
    const curr = extractWebRTCStatsSummary(statsIterable);
    let lossPct = 0;
    let effectiveFps = curr.framesPerSecond;

    if (this._prev !== null) {
      const deltaLost = Math.max(0, curr.packetsLost - this._prev.packetsLost);
      const deltaRecv = Math.max(0, curr.packetsReceived - this._prev.packetsReceived);
      const totalDelta = deltaRecv + deltaLost;
      if (totalDelta > 0) {
        lossPct = (deltaLost / totalDelta) * 100;
      }
      if (effectiveFps === null && this._prevTs !== null && nowMs > this._prevTs) {
        const dtSec = (nowMs - this._prevTs) / 1000;
        const deltaFrames = Math.max(0, curr.framesDecoded - this._prev.framesDecoded);
        effectiveFps = deltaFrames / dtSec;
      }
    } else if ((curr.packetsReceived + curr.packetsLost) > 0) {
      lossPct = (curr.packetsLost / (curr.packetsReceived + curr.packetsLost)) * 100;
    }

    this._prev = curr;
    this._prevTs = nowMs;

    const lowFps = effectiveFps !== null && Number.isFinite(effectiveFps) && effectiveFps < this.minFps;
    const highLoss = lossPct > this.maxPacketLossPct;
    if (lowFps || highLoss) {
      this.consecutiveBadSamples += 1;
    } else {
      this.consecutiveBadSamples = 0;
    }
    this.active = this.consecutiveBadSamples >= this.consecutiveThreshold;

    return {
      active: this.active,
      fps: effectiveFps !== null && Number.isFinite(effectiveFps) ? Number(effectiveFps.toFixed(1)) : null,
      lossPct: Number(lossPct.toFixed(1)),
      consecutiveBadSamples: this.consecutiveBadSamples,
      lowFps,
      highLoss,
    };
  }
}

export class WebRTCDiagnosticsController {
  constructor({
    connectTimeoutMs = ICE_DIAGNOSTIC_TIMEOUT_MS,
    pollIntervalMs = WEAK_NET_POLL_INTERVAL_MS,
    consecutiveThreshold = WEAK_NET_CONSECUTIVE_SAMPLES,
    onBlackscreenDiagnostic = null,
    onWeakNetworkChange = null,
    now = () => Date.now(),
  } = {}) {
    this.connectTimeoutMs = Math.max(10, Number(connectTimeoutMs) || ICE_DIAGNOSTIC_TIMEOUT_MS);
    this.pollIntervalMs = Math.max(10, Number(pollIntervalMs) || WEAK_NET_POLL_INTERVAL_MS);
    this.onBlackscreenDiagnostic = typeof onBlackscreenDiagnostic === 'function' ? onBlackscreenDiagnostic : null;
    this.onWeakNetworkChange = typeof onWeakNetworkChange === 'function' ? onWeakNetworkChange : null;
    this._now = now;
    this._weakMonitor = new WeakNetworkMonitor({ consecutiveThreshold });
    this._connectTimer = null;
    this._pollTimer = null;
    this._generation = 0;
    this._lastWeakActive = false;
  }

  reportOfferFailure(error, { iceServers = [], videoEl = null } = {}) {
    this.stop();
    const diag = classifyBlackscreenCause({
      stats: extractWebRTCStatsSummary([]),
      iceServers,
      pcState: { hasRemoteDescription: false, connectionState: 'failed', iceConnectionState: 'failed' },
      videoState: {
        videoWidth: Number(videoEl?.videoWidth || 0),
        videoHeight: Number(videoEl?.videoHeight || 0),
        paused: Boolean(videoEl?.paused),
      },
      offerError: error || new Error('Offer failed'),
    });
    this.onBlackscreenDiagnostic?.(diag);
    return diag;
  }

  startConnectWatch({
    pc,
    videoEl,
    iceServers = [],
    hasRemoteDescription = () => true,
    remoteSdpHasCandidates = () => true,
    isAutoplayBlocked = () => false,
  }) {
    this.stop();
    if (!pc) return;
    const gen = ++this._generation;

    this._connectTimer = setTimeout(async () => {
      this._connectTimer = null;
      if (gen !== this._generation) return;
      let rawStats = null;
      try {
        if (typeof pc.getStats === 'function') {
          rawStats = await pc.getStats();
        }
      } catch {
        rawStats = null;
      }
      if (gen !== this._generation) return;

      const summary = extractWebRTCStatsSummary(rawStats);
      const videoWidth = Number(videoEl?.videoWidth || 0);
      const hasValidFrame = videoWidth > 0 && (summary.framesDecoded > 0 || !summary.hasInboundVideo);
      if (hasValidFrame) {
        this._startQualityPoller(pc, gen, rawStats);
        return;
      }

      const diag = classifyBlackscreenCause({
        stats: summary,
        iceServers,
        pcState: {
          hasRemoteDescription: Boolean(hasRemoteDescription()),
          remoteSdpHasCandidates: Boolean(remoteSdpHasCandidates()),
          connectionState: pc.connectionState || '',
          iceConnectionState: pc.iceConnectionState || '',
        },
        videoState: {
          videoWidth,
          videoHeight: Number(videoEl?.videoHeight || 0),
          paused: Boolean(videoEl?.paused),
          autoplayBlocked: Boolean(isAutoplayBlocked()),
        },
      });
      this.onBlackscreenDiagnostic?.(diag);
      // Continue light quality watch so once user clicks Resume Playback we still monitor weak network
      if (diag.code === DIAG_AUTOPLAY_OR_DECODE_STALL) {
        this._startQualityPoller(pc, gen, null);
      }
    }, this.connectTimeoutMs);
  }

  _startQualityPoller(pc, gen, initialStats = null) {
    if (this._pollTimer !== null || gen !== this._generation) return;
    this._weakMonitor.reset();
    if (initialStats) {
      this._weakMonitor.pushStats(initialStats, this._now());
    }
    this._pollTimer = setInterval(async () => {
      if (gen !== this._generation) {
        this._clearPollTimer();
        return;
      }
      if (pc.connectionState === 'closed' || pc.connectionState === 'failed') {
        this._clearPollTimer();
        return;
      }
      if (typeof pc.getStats !== 'function') return;
      try {
        const stats = await pc.getStats();
        if (gen !== this._generation) return;
        const result = this._weakMonitor.pushStats(stats, this._now());
        if (result.active || this._lastWeakActive) {
          this._lastWeakActive = result.active;
          this.onWeakNetworkChange?.(result);
        }
      } catch {
        // ignore transient getStats errors during teardown
      }
    }, this.pollIntervalMs);
  }

  _clearPollTimer() {
    if (this._pollTimer !== null) {
      clearInterval(this._pollTimer);
      this._pollTimer = null;
    }
  }

  stop() {
    this._generation += 1;
    if (this._connectTimer !== null) {
      clearTimeout(this._connectTimer);
      this._connectTimer = null;
    }
    this._clearPollTimer();
    this._weakMonitor.reset();
    if (this._lastWeakActive) {
      this._lastWeakActive = false;
      this.onWeakNetworkChange?.({
        active: false,
        fps: null,
        lossPct: 0,
        consecutiveBadSamples: 0,
      });
    }
  }
}
