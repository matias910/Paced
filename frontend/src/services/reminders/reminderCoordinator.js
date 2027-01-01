import {
  claimReminderDelivery,
  fetchUpcomingReminders,
  observeReminders,
} from "../api/remindersApi.js";
import { isAbortError, isAuthenticationRequiredError } from "../api/errors.js";
import { getBrowserTimezone } from "../api/tasksApi.js";
import {
  canDisplayDesktopNotification,
  formatReminderTimingSummary,
  showDesktopNotification,
} from "../../utils/notificationPermission.js";

export const REMINDER_BROADCAST_CHANNEL = "paced-reminder-coordination";
export const NOMINAL_POLL_INTERVAL_MS = 15_000;
export const MAX_EVIDENCE_GAP_MS = 30_000;
export const GRACE_WINDOW_MS = 60_000;
export const OBSERVE_BATCH_SIZE = 50;
export const FOCUS_ELECTION_WAIT_MS = 120;
export const HEARTBEAT_INTERVAL_MS = 5_000;
export const MAX_TIMER_STEP_MS = 60_000;

function generateEphemeralUuid() {
  if (
    typeof crypto !== "undefined" &&
    typeof crypto.randomUUID === "function"
  ) {
    return crypto.randomUUID();
  }
  // Fallback RFC4122 v4 UUID for restricted environments
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

function defaultIsDocumentFocused(doc) {
  if (!doc) return false;
  return doc.visibilityState === "visible";
}

/**
 * Live document coordinator for open-session browser reminder delivery (M05).
 *
 * Security & protocol invariants:
 * - Ephemeral in-memory observer_id per live document; never persisted.
 * - Bound to exact (ownerId, authGeneration); any change aborts in-flight work
 *   and discards all tracked evidence and pending grants immediately.
 * - Monotonic performance.now() tracks elapsed time & detects sleep/suspension.
 * - BroadcastChannel carries ONLY non-secret coordination signals
 *   (`focus_probe`, `focus_present`, `revalidate`) — zero titles, IDs, or refs.
 * - Never claims without valid pre-trigger continuity AND a usable channel
 *   (`in_app` when focused, or `desktop` when background + Notification granted).
 * - Never auto-retries or replays `POST /reminder-delivery/claim/`.
 * - Re-verifies auth generation, grant expiry, continuity, and live channel
 *   immediately before display.
 */
export class ReminderCoordinator {
  constructor({
    ownerId,
    authGeneration,
    onInAppReminder,
    onSessionExpired,
    pollIntervalMs = NOMINAL_POLL_INTERVAL_MS,
    maxEvidenceGapMs = MAX_EVIDENCE_GAP_MS,
    focusElectionWaitMs = FOCUS_ELECTION_WAIT_MS,
    heartbeatIntervalMs = HEARTBEAT_INTERVAL_MS,
    claimTriggerBufferMs = 1050,
    api = {
      fetchUpcomingReminders,
      observeReminders,
      claimReminderDelivery,
    },
    getTimezone = getBrowserTimezone,
    nowMono = () =>
      typeof performance !== "undefined" ? performance.now() : Date.now(),
    win = typeof window !== "undefined" ? window : null,
    doc = typeof document !== "undefined" ? document : null,
    isFocused = () => defaultIsDocumentFocused(doc),
    canDesktop = () => canDisplayDesktopNotification(win),
    displayDesktop = (payload) => showDesktopNotification(payload, win),
    BroadcastChannelCtor = typeof window !== "undefined" &&
    "BroadcastChannel" in window
      ? window.BroadcastChannel
      : null,
  }) {
    this.ownerId = ownerId;
    this.authGeneration = authGeneration;
    this.onInAppReminder = onInAppReminder || (() => {});
    this.onSessionExpired = onSessionExpired || (() => {});
    this.pollIntervalMs = pollIntervalMs;
    this.maxEvidenceGapMs = maxEvidenceGapMs;
    this.focusElectionWaitMs = focusElectionWaitMs;
    this.heartbeatIntervalMs = heartbeatIntervalMs;
    this.claimTriggerBufferMs = claimTriggerBufferMs;
    this.api = api;
    this.getTimezone = getTimezone;
    this.nowMono = nowMono;
    this.win = win;
    this.doc = doc;
    this.isFocused = isFocused;
    this.canDesktop = canDesktop;
    this.displayDesktop = displayDesktop;
    this.BroadcastChannelCtor = BroadcastChannelCtor;

    this.observerId = generateEphemeralUuid();
    this.tabId = generateEphemeralUuid();
    this.activeTimezone = this.getTimezone();

    this.started = false;
    this.stopped = false;
    this.syncInFlight = false;
    this.abortController = null;

    // Monotonic continuity tracking
    this.lastSyncMonoMs = null;
    this.serverClockOffsetMs = null;
    this.lastHeartbeatMonoMs = null;

    // Tracked observations keyed by trigger_ref
    // value: { triggerRef, observationRef, triggerAtMs, expiresAtMs, activityKind, activityId, title, timing }
    this.observations = new Map();
    // Trigger refs for which claim was already attempted (never retry/replay)
    this.attemptedClaims = new Set();
    // Claim IDs already displayed in this document
    this.displayedClaimIds = new Set();

    this.pollTimer = null;
    this.triggerTimer = null;
    this.heartbeatTimer = null;
    this.channel = null;
    this.pendingFocusProbes = new Map();

    this._bindHandlers();
  }

  _bindHandlers() {
    this._handlePageHide = () => {
      this.clearEvidence("pagehide");
    };
    this._handlePageShow = (event) => {
      if (event?.persisted) {
        // BFCache restore: must start fresh with no inherited continuity
        this.clearEvidence("bfcache");
        void this.syncNow();
      }
    };
    this._handleFreeze = () => {
      this.clearEvidence("freeze");
    };
    this._handleOffline = () => {
      this.clearEvidence("offline");
    };
    this._handleOnline = () => {
      this.clearEvidence("online");
      void this.syncNow();
    };
    this._handleScheduleMutated = () => {
      this._broadcastRevalidate();
      void this.syncNow();
    };
    this._handleVisibilityOrFocus = () => {
      // Focus/visibility changes can alter usable channel; re-evaluate due timers
      this._scheduleNextTriggerTimer();
    };
  }

  start() {
    if (this.started || this.stopped) return;
    this.started = true;
    this.lastHeartbeatMonoMs = this.nowMono();

    if (this.BroadcastChannelCtor) {
      try {
        this.channel = new this.BroadcastChannelCtor(
          REMINDER_BROADCAST_CHANNEL,
        );
        this.channel.onmessage = (event) => this._onBroadcastMessage(event);
      } catch {
        this.channel = null;
      }
    }

    if (this.win && typeof this.win.addEventListener === "function") {
      this.win.addEventListener("pagehide", this._handlePageHide);
      this.win.addEventListener("pageshow", this._handlePageShow);
      this.win.addEventListener("offline", this._handleOffline);
      this.win.addEventListener("online", this._handleOnline);
      this.win.addEventListener("focus", this._handleVisibilityOrFocus);
      this.win.addEventListener("blur", this._handleVisibilityOrFocus);
      this.win.addEventListener(
        "paced:schedule-mutated",
        this._handleScheduleMutated,
      );
    }
    if (this.doc && typeof this.doc.addEventListener === "function") {
      this.doc.addEventListener("freeze", this._handleFreeze);
      this.doc.addEventListener(
        "visibilitychange",
        this._handleVisibilityOrFocus,
      );
    }

    this.pollTimer = setInterval(() => {
      void this.syncNow();
    }, this.pollIntervalMs);

    this.heartbeatTimer = setInterval(() => {
      this._checkMonotonicSuspension();
    }, this.heartbeatIntervalMs);

    void this.syncNow();
  }

  stop() {
    if (this.stopped) return;
    this.stopped = true;
    this.started = false;

    if (this.abortController) {
      this.abortController.abort();
      this.abortController = null;
    }
    if (this.pollTimer) {
      clearInterval(this.pollTimer);
      this.pollTimer = null;
    }
    if (this.triggerTimer) {
      clearTimeout(this.triggerTimer);
      this.triggerTimer = null;
    }
    if (this.heartbeatTimer) {
      clearInterval(this.heartbeatTimer);
      this.heartbeatTimer = null;
    }

    for (const resolver of this.pendingFocusProbes.values()) {
      resolver(false);
    }
    this.pendingFocusProbes.clear();

    if (this.channel) {
      try {
        this.channel.close();
      } catch {
        // Ignore close errors
      }
      this.channel = null;
    }

    if (this.win && typeof this.win.removeEventListener === "function") {
      this.win.removeEventListener("pagehide", this._handlePageHide);
      this.win.removeEventListener("pageshow", this._handlePageShow);
      this.win.removeEventListener("offline", this._handleOffline);
      this.win.removeEventListener("online", this._handleOnline);
      this.win.removeEventListener("focus", this._handleVisibilityOrFocus);
      this.win.removeEventListener("blur", this._handleVisibilityOrFocus);
      this.win.removeEventListener(
        "paced:schedule-mutated",
        this._handleScheduleMutated,
      );
    }
    if (this.doc && typeof this.doc.removeEventListener === "function") {
      this.doc.removeEventListener("freeze", this._handleFreeze);
      this.doc.removeEventListener(
        "visibilitychange",
        this._handleVisibilityOrFocus,
      );
    }

    this.observations.clear();
    this.attemptedClaims.clear();
    this.displayedClaimIds.clear();
    this.lastSyncMonoMs = null;
    this.serverClockOffsetMs = null;
  }

  /**
   * Clear all observation continuity evidence (e.g. freeze, BFCache, offline,
   * timezone change, or monotonic sync gap > 30s).
   * Rotates ephemeral observer_id so no stale server evidence can be reused.
   */
  clearEvidence() {
    this.observations.clear();
    this.lastSyncMonoMs = null;
    this.serverClockOffsetMs = null;
    this.observerId = generateEphemeralUuid();
    if (this.triggerTimer) {
      clearTimeout(this.triggerTimer);
      this.triggerTimer = null;
    }
  }

  _isCurrent(capturedGeneration, capturedObserverId) {
    if (this.stopped) return false;
    if (capturedGeneration !== this.authGeneration) return false;
    if (capturedObserverId && capturedObserverId !== this.observerId) {
      return false;
    }
    return true;
  }

  _estimateServerNowMs() {
    if (this.serverClockOffsetMs === null) return null;
    return this.nowMono() + this.serverClockOffsetMs;
  }

  _hasValidContinuity() {
    if (this.stopped) return false;
    if (this.lastSyncMonoMs === null || this.serverClockOffsetMs === null) {
      return false;
    }
    const elapsed = this.nowMono() - this.lastSyncMonoMs;
    return elapsed >= 0 && elapsed <= this.maxEvidenceGapMs;
  }

  _checkMonotonicSuspension() {
    if (this.stopped) return;
    const now = this.nowMono();
    if (this.lastHeartbeatMonoMs !== null) {
      const gap = now - this.lastHeartbeatMonoMs;
      // Detect OS sleep / tab freeze / severe throttling exceeding max gap
      if (gap > this.maxEvidenceGapMs) {
        this.clearEvidence("suspension");
      }
    }
    this.lastHeartbeatMonoMs = now;
  }

  _onBroadcastMessage(event) {
    if (this.stopped) return;
    const data = event?.data;
    if (!data || typeof data !== "object") return;
    if (data.senderId === this.tabId) return;

    if (data.type === "focus_probe" && typeof data.probeId === "string") {
      if (this.isFocused() && this._hasValidContinuity()) {
        this._postBroadcast({
          type: "focus_present",
          senderId: this.tabId,
          probeId: data.probeId,
        });
      }
      return;
    }

    if (data.type === "focus_present" && typeof data.probeId === "string") {
      const resolve = this.pendingFocusProbes.get(data.probeId);
      if (resolve) {
        this.pendingFocusProbes.delete(data.probeId);
        resolve(true);
      }
      return;
    }

    if (data.type === "revalidate") {
      // Non-secret invalidation signal: refresh from authoritative server
      void this.syncNow();
    }
  }

  _postBroadcast(message) {
    if (!this.channel) return;
    try {
      this.channel.postMessage(message);
    } catch {
      // Ignore BroadcastChannel errors
    }
  }

  _broadcastRevalidate() {
    this._postBroadcast({
      type: "revalidate",
      senderId: this.tabId,
    });
  }

  /**
   * Best-effort focus election: before a background tab claims desktop, ask
   * sibling tabs if any focused tab is alive and has valid continuity.
   */
  _probeFocusedSibling() {
    if (!this.channel || this.focusElectionWaitMs <= 0) {
      return Promise.resolve(false);
    }
    const probeId = generateEphemeralUuid();
    return new Promise((resolve) => {
      const timer = setTimeout(() => {
        this.pendingFocusProbes.delete(probeId);
        resolve(false);
      }, this.focusElectionWaitMs);

      this.pendingFocusProbes.set(probeId, (found) => {
        clearTimeout(timer);
        resolve(found);
      });

      this._postBroadcast({
        type: "focus_probe",
        senderId: this.tabId,
        probeId,
      });
    });
  }

  /**
   * Determine currently usable delivery channel for this document, or null
   * if neither focused in-app nor permitted background desktop is available.
   */
  getUsableChannel() {
    if (this.isFocused()) {
      return "in_app";
    }
    if (this.canDesktop()) {
      return "desktop";
    }
    return null;
  }

  async syncNow() {
    if (this.stopped || this.syncInFlight) return;

    this._checkMonotonicSuspension();

    // Detect timezone change -> clear evidence before discovering under new zone
    const currentTz = this.getTimezone();
    if (currentTz !== this.activeTimezone) {
      this.activeTimezone = currentTz;
      this.clearEvidence("timezone_changed");
    }

    // If previous sync gap exceeded max evidence gap, discard stale observations
    if (
      this.lastSyncMonoMs !== null &&
      this.nowMono() - this.lastSyncMonoMs > this.maxEvidenceGapMs
    ) {
      this.clearEvidence("sync_gap");
    }

    this.syncInFlight = true;
    const controller = new AbortController();
    this.abortController = controller;
    const capturedGen = this.authGeneration;
    const capturedObsId = this.observerId;

    try {
      const upcoming = await this.api.fetchUpcomingReminders({
        timezone: currentTz,
        limit: 100,
        signal: controller.signal,
      });

      if (!this._isCurrent(capturedGen, capturedObsId)) return;

      const serverNowMs = Date.parse(upcoming?.server_now);
      if (!Number.isFinite(serverNowMs)) return;

      const monoNow = this.nowMono();
      this.serverClockOffsetMs = serverNowMs - monoNow;
      this.lastSyncMonoMs = monoNow;

      const items = Array.isArray(upcoming?.items) ? upcoming.items : [];
      const isComplete = upcoming?.complete === true;
      const discoveredByRef = new Map();
      for (const item of items) {
        if (item && typeof item.trigger_ref === "string") {
          discoveredByRef.set(item.trigger_ref, item);
        }
      }

      // If discovery is complete, any tracked FUTURE observation that is no
      // longer in upcoming (and not yet due) was invalidated (rescheduled/deleted/completed).
      if (isComplete) {
        for (const [ref, tracked] of this.observations.entries()) {
          if (!discoveredByRef.has(ref) && tracked.triggerAtMs > serverNowMs) {
            this.observations.delete(ref);
          }
        }
      }

      // Drop observations whose grace window has passed or whose observation expired
      for (const [ref, tracked] of this.observations.entries()) {
        if (
          serverNowMs >= tracked.triggerAtMs + GRACE_WINDOW_MS ||
          serverNowMs >= tracked.expiresAtMs
        ) {
          this.observations.delete(ref);
        }
      }

      // Build observe/renew payload:
      // 1. All newly discovered or existing future triggers (strictly before trigger_at)
      // 2. Existing tracked observations currently in grace window (for contiguous renewal)
      const observeCandidates = [];
      const seenRefs = new Set();

      for (const [ref, item] of discoveredByRef.entries()) {
        if (this.attemptedClaims.has(ref)) continue;
        const trigMs = Date.parse(item.trigger_at);
        if (!Number.isFinite(trigMs)) continue;
        const existing = this.observations.get(ref);
        if (existing) {
          observeCandidates.push({
            trigger_ref: ref,
            observation_ref: existing.observationRef,
            meta: item,
          });
          seenRefs.add(ref);
        } else if (trigMs > serverNowMs) {
          // First observation MUST be strictly before trigger_at
          observeCandidates.push({
            trigger_ref: ref,
            observation_ref: null,
            meta: item,
          });
          seenRefs.add(ref);
        }
      }

      for (const [ref, tracked] of this.observations.entries()) {
        if (seenRefs.has(ref) || this.attemptedClaims.has(ref)) continue;
        if (
          serverNowMs < tracked.triggerAtMs + GRACE_WINDOW_MS &&
          serverNowMs < tracked.expiresAtMs
        ) {
          observeCandidates.push({
            trigger_ref: ref,
            observation_ref: tracked.observationRef,
            meta: null,
          });
          seenRefs.add(ref);
        }
      }

      // Observe/renew in bounded batches of OBSERVE_BATCH_SIZE (50)
      for (let i = 0; i < observeCandidates.length; i += OBSERVE_BATCH_SIZE) {
        if (!this._isCurrent(capturedGen, capturedObsId)) return;
        const slice = observeCandidates.slice(i, i + OBSERVE_BATCH_SIZE);
        const obsResp = await this.api.observeReminders({
          observerId: capturedObsId,
          timezone: currentTz,
          items: slice.map(({ trigger_ref, observation_ref }) => ({
            trigger_ref,
            observation_ref,
          })),
          signal: controller.signal,
        });

        if (!this._isCurrent(capturedGen, capturedObsId)) return;

        const obsServerNowMs = Date.parse(obsResp?.server_now);
        if (Number.isFinite(obsServerNowMs)) {
          const obsMono = this.nowMono();
          this.serverClockOffsetMs = obsServerNowMs - obsMono;
          this.lastSyncMonoMs = obsMono;
        }

        const results = Array.isArray(obsResp?.results) ? obsResp.results : [];
        const metaByRef = new Map(slice.map((s) => [s.trigger_ref, s.meta]));

        for (const res of results) {
          const ref = res?.trigger_ref;
          if (!ref) continue;
          if (
            res.status === "accepted" &&
            typeof res.observation_ref === "string"
          ) {
            const existing = this.observations.get(ref);
            const meta = metaByRef.get(ref);
            const triggerAtMs = Date.parse(res.trigger_at);
            const expiresAtMs = Date.parse(res.expires_at);
            if (Number.isFinite(triggerAtMs) && Number.isFinite(expiresAtMs)) {
              this.observations.set(ref, {
                triggerRef: ref,
                observationRef: res.observation_ref,
                triggerAtMs,
                expiresAtMs,
                activityKind:
                  meta?.activity_kind || existing?.activityKind || "task",
                activityId: meta?.activity_id || existing?.activityId || null,
                title: meta?.title || existing?.title || "",
                timing: meta?.timing || existing?.timing || null,
              });
            }
          } else {
            // Rejected (already claimed, activity ineligible, continuity broken, etc.)
            this.observations.delete(ref);
          }
        }
      }

      if (!this._isCurrent(capturedGen, capturedObsId)) return;

      this._scheduleNextTriggerTimer();
      await this._processDueObservations();
    } catch (error) {
      if (isAbortError(error) || this.stopped) return;
      if (isAuthenticationRequiredError(error)) {
        this.stop();
        this.onSessionExpired();
        return;
      }
      // Network/5xx error: do NOT assume eligibility. If sync gap exceeded, clear evidence.
      if (
        this.lastSyncMonoMs !== null &&
        this.nowMono() - this.lastSyncMonoMs > this.maxEvidenceGapMs
      ) {
        this.clearEvidence("sync_error_gap");
      }
    } finally {
      this.syncInFlight = false;
      if (this.abortController === controller) {
        this.abortController = null;
      }
    }
  }

  _scheduleNextTriggerTimer() {
    if (this.triggerTimer) {
      clearTimeout(this.triggerTimer);
      this.triggerTimer = null;
    }
    if (this.stopped || !this._hasValidContinuity()) return;

    const estNow = this._estimateServerNowMs();
    if (estNow === null) return;

    let earliestTriggerMs = null;
    for (const obs of this.observations.values()) {
      if (this.attemptedClaims.has(obs.triggerRef)) continue;
      if (estNow >= obs.triggerAtMs + GRACE_WINDOW_MS) continue;
      if (earliestTriggerMs === null || obs.triggerAtMs < earliestTriggerMs) {
        earliestTriggerMs = obs.triggerAtMs;
      }
    }

    if (earliestTriggerMs === null) return;

    const delayMs = Math.min(
      Math.max(
        0,
        Math.ceil(earliestTriggerMs - estNow) + this.claimTriggerBufferMs,
      ),
      MAX_TIMER_STEP_MS,
    );

    this.triggerTimer = setTimeout(() => {
      this.triggerTimer = null;
      void this._processDueObservations();
    }, delayMs);
  }

  async _processDueObservations() {
    if (this.stopped) return;
    this._checkMonotonicSuspension();

    if (!this._hasValidContinuity()) {
      return;
    }

    const estNow = this._estimateServerNowMs();
    if (estNow === null) return;

    const dueList = [];
    for (const obs of this.observations.values()) {
      if (this.attemptedClaims.has(obs.triggerRef)) continue;
      if (
        estNow >= obs.triggerAtMs + GRACE_WINDOW_MS ||
        estNow >= obs.expiresAtMs
      ) {
        this.observations.delete(obs.triggerRef);
        continue;
      }
      if (estNow >= obs.triggerAtMs) {
        dueList.push(obs);
      }
    }

    for (const obs of dueList) {
      await this._attemptClaim(obs);
    }

    this._scheduleNextTriggerTimer();
  }

  async _attemptClaim(obs) {
    const capturedGen = this.authGeneration;
    const capturedObsId = this.observerId;

    if (!this._isCurrent(capturedGen, capturedObsId)) return;
    if (!this._hasValidContinuity()) return;
    if (this.attemptedClaims.has(obs.triggerRef)) return;

    // Must have a usable channel BEFORE claiming (RT23)
    const initialChannel = this.getUsableChannel();
    if (!initialChannel) {
      return;
    }

    // Best-effort focus election: background desktop contender yields to focused sibling
    if (initialChannel === "desktop") {
      const focusedSiblingPresent = await this._probeFocusedSibling();
      if (!this._isCurrent(capturedGen, capturedObsId)) return;
      if (!this._hasValidContinuity()) return;
      if (focusedSiblingPresent) {
        return;
      }
    }

    // Re-check channel & continuity after election wait
    const channel = this.getUsableChannel();
    if (!channel) return;
    const estBeforeClaim = this._estimateServerNowMs();
    if (
      estBeforeClaim === null ||
      estBeforeClaim < obs.triggerAtMs ||
      estBeforeClaim >= obs.triggerAtMs + GRACE_WINDOW_MS ||
      estBeforeClaim >= obs.expiresAtMs
    ) {
      return;
    }

    // Mark attempted BEFORE sending so we never duplicate or auto-retry
    this.attemptedClaims.add(obs.triggerRef);

    try {
      const grant = await this.api.claimReminderDelivery({
        observerId: capturedObsId,
        observationRef: obs.observationRef,
        triggerRef: obs.triggerRef,
        timezone: this.activeTimezone,
        channel,
      });

      this.observations.delete(obs.triggerRef);

      // Pre-display verification (RT21, RT26, RT35)
      if (!this._isCurrent(capturedGen, capturedObsId)) return;
      if (!this._hasValidContinuity()) return;

      const claimId = grant?.claim_id;
      if (!claimId || this.displayedClaimIds.has(claimId)) return;

      const grantServerNowMs = Date.parse(grant?.server_now);
      const grantExpiresMs = Date.parse(grant?.grant_expires_at);
      if (Number.isFinite(grantServerNowMs)) {
        const monoNow = this.nowMono();
        this.serverClockOffsetMs = grantServerNowMs - monoNow;
        this.lastSyncMonoMs = monoNow;
      }

      const estNow = this._estimateServerNowMs();
      if (
        !Number.isFinite(grantExpiresMs) ||
        estNow === null ||
        estNow >= grantExpiresMs
      ) {
        // Grant expired in transit — suppress display (RT21)
        return;
      }

      // Channel compatibility re-check right before display (RT26)
      if (grant.channel === "in_app" && !this.isFocused()) {
        // Lost focus between claim and display — suppress rather than display twice or re-claim
        return;
      }
      if (grant.channel === "desktop" && !this.canDesktop()) {
        // Permission revoked between claim and display — suppress
        return;
      }

      this.displayedClaimIds.add(claimId);
      this._broadcastRevalidate();

      const title = grant?.display?.title || obs.title || "Task reminder";
      const timing = grant?.display?.timing || obs.timing || null;
      const body = formatReminderTimingSummary(timing);

      if (grant.channel === "in_app") {
        this.onInAppReminder({
          claimId,
          activityKind: grant.activity_kind,
          activityId: grant.activity_id,
          title,
          body,
          triggerAt: grant.trigger_at,
        });
      } else if (grant.channel === "desktop") {
        // Single immediate attempt; API failure is missed, never replayed (RT27)
        this.displayDesktop({
          title,
          body,
          tag: claimId,
        });
      }
    } catch (error) {
      this.observations.delete(obs.triggerRef);
      if (isAbortError(error) || this.stopped) return;
      if (isAuthenticationRequiredError(error)) {
        this.stop();
        this.onSessionExpired();
        return;
      }
      if (error?.status === 409 && error?.code === "REMINDER_ALREADY_CLAIMED") {
        this._broadcastRevalidate();
      }
      // All other errors (network, 5xx, 409): NEVER auto-retry claim (RT20)
    }
  }
}
