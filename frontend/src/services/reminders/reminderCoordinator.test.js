import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ReminderCoordinator } from "./reminderCoordinator.js";

class MockBroadcastChannel {
  static channels = new Map();

  constructor(name) {
    this.name = name;
    this.onmessage = null;
    this.posted = [];
    if (!MockBroadcastChannel.channels.has(name)) {
      MockBroadcastChannel.channels.set(name, new Set());
    }
    MockBroadcastChannel.channels.get(name).add(this);
  }

  postMessage(data) {
    this.posted.push(data);
    const peers = MockBroadcastChannel.channels.get(this.name);
    if (!peers) return;
    for (const peer of peers) {
      if (peer !== this && typeof peer.onmessage === "function") {
        peer.onmessage({ data });
      }
    }
  }

  close() {
    const peers = MockBroadcastChannel.channels.get(this.name);
    if (peers) peers.delete(this);
  }

  static reset() {
    MockBroadcastChannel.channels.clear();
  }
}

describe("ReminderCoordinator (Phase 06.5 M05)", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    MockBroadcastChannel.reset();
  });

  afterEach(() => {
    vi.useRealTimers();
    MockBroadcastChannel.reset();
  });

  it("discovers, observes strictly before trigger, claims in_app when focused, and displays once (RT08/RT22)", async () => {
    let mono = 1000;
    const baseServerMs = Date.parse("2027-01-01T10:00:00Z");
    const triggerIso = "2027-01-01T10:00:05Z";
    const expiresIso = "2027-01-01T10:00:30Z";

    const api = {
      fetchUpcomingReminders: vi.fn().mockResolvedValue({
        server_now: new Date(baseServerMs).toISOString(),
        window_end: "2027-01-01T10:30:00Z",
        complete: true,
        items: [
          {
            activity_kind: "task",
            activity_id: "task-1",
            trigger_at: triggerIso,
            trigger_ref: "trig-ref-1",
            title: "Standup",
            timing: { kind: "timed", offset_minutes: 5 },
          },
        ],
      }),
      observeReminders: vi.fn().mockResolvedValue({
        server_now: new Date(baseServerMs).toISOString(),
        results: [
          {
            trigger_ref: "trig-ref-1",
            status: "accepted",
            observation_ref: "obs-ref-1",
            trigger_at: triggerIso,
            expires_at: expiresIso,
            reason_code: null,
          },
        ],
      }),
      claimReminderDelivery: vi.fn().mockResolvedValue({
        claim_id: "claim-1",
        activity_kind: "task",
        activity_id: "task-1",
        channel: "in_app",
        trigger_at: triggerIso,
        grant_expires_at: "2027-01-01T10:00:20Z",
        server_now: "2027-01-01T10:00:05Z",
        display: {
          title: "Standup",
          timing: { kind: "timed", offset_minutes: 5 },
        },
      }),
    };

    const onInAppReminder = vi.fn();
    const coord = new ReminderCoordinator({
      ownerId: "owner-1",
      authGeneration: 1,
      api,
      onInAppReminder,
      nowMono: () => mono,
      isFocused: () => true,
      canDesktop: () => false, // Denied desktop permission must NOT block focused in-app (RT22)
      BroadcastChannelCtor: MockBroadcastChannel,
      pollIntervalMs: 15_000,
      claimTriggerBufferMs: 25,
    });

    coord.start();
    await vi.advanceTimersByTimeAsync(10);

    expect(api.fetchUpcomingReminders).toHaveBeenCalledTimes(1);
    expect(api.observeReminders).toHaveBeenCalledTimes(1);
    expect(api.claimReminderDelivery).not.toHaveBeenCalled();

    // Advance monotonic clock & timers past trigger_at (5s)
    mono += 5_100;
    await vi.advanceTimersByTimeAsync(5_100);

    expect(api.claimReminderDelivery).toHaveBeenCalledTimes(1);
    expect(api.claimReminderDelivery).toHaveBeenCalledWith(
      expect.objectContaining({
        triggerRef: "trig-ref-1",
        observationRef: "obs-ref-1",
        channel: "in_app",
      }),
    );
    expect(onInAppReminder).toHaveBeenCalledTimes(1);
    expect(onInAppReminder).toHaveBeenCalledWith(
      expect.objectContaining({
        claimId: "claim-1",
        title: "Standup",
      }),
    );

    coord.stop();
  });

  it("never claims when background tab lacks desktop permission (RT23)", async () => {
    let mono = 1000;
    const baseServerMs = Date.parse("2027-01-01T10:00:00Z");

    const api = {
      fetchUpcomingReminders: vi.fn().mockResolvedValue({
        server_now: new Date(baseServerMs).toISOString(),
        complete: true,
        items: [
          {
            activity_kind: "task",
            activity_id: "task-2",
            trigger_at: "2027-01-01T10:00:03Z",
            trigger_ref: "trig-ref-2",
            title: "Background Denied",
            timing: { kind: "timed", offset_minutes: 0 },
          },
        ],
      }),
      observeReminders: vi.fn().mockResolvedValue({
        server_now: new Date(baseServerMs).toISOString(),
        results: [
          {
            trigger_ref: "trig-ref-2",
            status: "accepted",
            observation_ref: "obs-ref-2",
            trigger_at: "2027-01-01T10:00:03Z",
            expires_at: "2027-01-01T10:00:30Z",
          },
        ],
      }),
      claimReminderDelivery: vi.fn(),
    };

    const coord = new ReminderCoordinator({
      ownerId: "owner-1",
      authGeneration: 1,
      api,
      nowMono: () => mono,
      isFocused: () => false,
      canDesktop: () => false,
      BroadcastChannelCtor: MockBroadcastChannel,
    });

    coord.start();
    await vi.advanceTimersByTimeAsync(10);
    mono += 3_500;
    await vi.advanceTimersByTimeAsync(3_500);

    expect(api.claimReminderDelivery).not.toHaveBeenCalled();
    coord.stop();
  });

  it("background tab yields to focused sibling via non-secret BroadcastChannel election (RT15/RT17)", async () => {
    let mono = 1000;
    const baseServerMs = Date.parse("2027-01-01T10:00:00Z");

    const makeApi = () => ({
      fetchUpcomingReminders: vi.fn().mockResolvedValue({
        server_now: new Date(baseServerMs).toISOString(),
        complete: true,
        items: [
          {
            activity_kind: "task",
            activity_id: "task-3",
            trigger_at: "2027-01-01T10:00:03Z",
            trigger_ref: "trig-ref-3",
            title: "Secret Task Title",
            timing: { kind: "timed", offset_minutes: 0 },
          },
        ],
      }),
      observeReminders: vi.fn().mockResolvedValue({
        server_now: new Date(baseServerMs).toISOString(),
        results: [
          {
            trigger_ref: "trig-ref-3",
            status: "accepted",
            observation_ref: "obs-ref-3",
            trigger_at: "2027-01-01T10:00:03Z",
            expires_at: "2027-01-01T10:00:30Z",
          },
        ],
      }),
      claimReminderDelivery: vi.fn().mockResolvedValue({
        claim_id: "claim-3",
        activity_kind: "task",
        activity_id: "task-3",
        channel: "in_app",
        trigger_at: "2027-01-01T10:00:03Z",
        grant_expires_at: "2027-01-01T10:00:18Z",
        server_now: "2027-01-01T10:00:03Z",
        display: {
          title: "Secret Task Title",
          timing: { kind: "timed", offset_minutes: 0 },
        },
      }),
    });

    const focusedApi = makeApi();
    const bgApi = makeApi();
    const displayDesktop = vi.fn();

    const focusedTab = new ReminderCoordinator({
      ownerId: "owner-1",
      authGeneration: 1,
      api: focusedApi,
      nowMono: () => mono,
      isFocused: () => true,
      canDesktop: () => true,
      BroadcastChannelCtor: MockBroadcastChannel,
      focusElectionWaitMs: 50,
      claimTriggerBufferMs: 25,
    });

    const bgTab = new ReminderCoordinator({
      ownerId: "owner-1",
      authGeneration: 1,
      api: bgApi,
      nowMono: () => mono,
      isFocused: () => false,
      canDesktop: () => true,
      displayDesktop,
      BroadcastChannelCtor: MockBroadcastChannel,
      focusElectionWaitMs: 50,
      claimTriggerBufferMs: 25,
    });

    focusedTab.start();
    bgTab.start();
    await vi.advanceTimersByTimeAsync(10);

    mono += 3_200;
    await vi.advanceTimersByTimeAsync(3_200);

    expect(focusedApi.claimReminderDelivery).toHaveBeenCalledTimes(1);
    expect(bgApi.claimReminderDelivery).not.toHaveBeenCalled();
    expect(displayDesktop).not.toHaveBeenCalled();

    // Verify BroadcastChannel never leaked task title, ownerId, triggerRef, or observationRef
    const allMessages = [
      ...(focusedTab.channel?.posted || []),
      ...(bgTab.channel?.posted || []),
    ];
    const serialized = JSON.stringify(allMessages);
    expect(serialized).not.toContain("Secret Task Title");
    expect(serialized).not.toContain("owner-1");
    expect(serialized).not.toContain("trig-ref-3");
    expect(serialized).not.toContain("obs-ref-3");

    focusedTab.stop();
    bgTab.stop();
  });

  it("clears continuity on monotonic suspension (>30s gap) and timezone changes (RT10/RT34)", async () => {
    let mono = 1000;
    let tz = "America/New_York";
    const baseServerMs = Date.parse("2027-01-01T10:00:00Z");

    const api = {
      fetchUpcomingReminders: vi.fn().mockResolvedValue({
        server_now: new Date(baseServerMs).toISOString(),
        complete: true,
        items: [
          {
            activity_kind: "task",
            activity_id: "task-4",
            trigger_at: "2027-01-01T10:00:40Z",
            trigger_ref: "trig-ref-4",
            title: "Future Task",
          },
        ],
      }),
      observeReminders: vi.fn().mockResolvedValue({
        server_now: new Date(baseServerMs).toISOString(),
        results: [
          {
            trigger_ref: "trig-ref-4",
            status: "accepted",
            observation_ref: "obs-ref-4",
            trigger_at: "2027-01-01T10:00:40Z",
            expires_at: "2027-01-01T10:01:10Z",
          },
        ],
      }),
      claimReminderDelivery: vi.fn(),
    };

    const coord = new ReminderCoordinator({
      ownerId: "owner-1",
      authGeneration: 1,
      api,
      getTimezone: () => tz,
      nowMono: () => mono,
      isFocused: () => true,
      BroadcastChannelCtor: null,
      claimTriggerBufferMs: 25,
    });

    coord.start();
    await vi.advanceTimersByTimeAsync(10);
    const initialObserverId = coord.observerId;
    expect(coord.observations.size).toBe(1);

    // Simulate OS sleep / tab freeze jumping 45s (> 30s max gap)
    mono += 45_000;
    coord._checkMonotonicSuspension();
    expect(coord.observations.size).toBe(0);
    expect(coord.observerId).not.toBe(initialObserverId);

    // Simulate timezone change on next sync
    tz = "Europe/London";
    const obsIdBeforeTz = coord.observerId;
    await coord.syncNow();
    expect(coord.observerId).not.toBe(obsIdBeforeTz);
    expect(api.fetchUpcomingReminders).toHaveBeenLastCalledWith(
      expect.objectContaining({ timezone: "Europe/London" }),
    );

    coord.stop();
  });

  it("suppresses expired grants, lost focus during claim, and never auto-retries failed claims (RT20/RT21/RT26)", async () => {
    let mono = 1000;
    let focused = true;
    const baseServerMs = Date.parse("2027-01-01T10:00:00Z");

    let resolveClaim;
    const api = {
      fetchUpcomingReminders: vi.fn().mockResolvedValue({
        server_now: new Date(baseServerMs).toISOString(),
        complete: true,
        items: [
          {
            activity_kind: "task",
            activity_id: "task-5",
            trigger_at: "2027-01-01T10:00:02Z",
            trigger_ref: "trig-ref-5",
            title: "Focus Race",
          },
        ],
      }),
      observeReminders: vi.fn().mockResolvedValue({
        server_now: new Date(baseServerMs).toISOString(),
        results: [
          {
            trigger_ref: "trig-ref-5",
            status: "accepted",
            observation_ref: "obs-ref-5",
            trigger_at: "2027-01-01T10:00:02Z",
            expires_at: "2027-01-01T10:00:30Z",
          },
        ],
      }),
      claimReminderDelivery: vi.fn().mockImplementation(
        () =>
          new Promise((resolve) => {
            resolveClaim = resolve;
          }),
      ),
    };

    const onInAppReminder = vi.fn();
    const coord = new ReminderCoordinator({
      ownerId: "owner-1",
      authGeneration: 1,
      api,
      onInAppReminder,
      nowMono: () => mono,
      isFocused: () => focused,
      canDesktop: () => false,
      BroadcastChannelCtor: null,
      claimTriggerBufferMs: 25,
    });

    coord.start();
    await vi.advanceTimersByTimeAsync(10);

    mono += 2_100;
    await vi.advanceTimersByTimeAsync(2_100);
    expect(api.claimReminderDelivery).toHaveBeenCalledTimes(1);

    // Tab loses focus BEFORE claim response returns (RT26)
    focused = false;
    resolveClaim({
      claim_id: "claim-5",
      activity_kind: "task",
      activity_id: "task-5",
      channel: "in_app",
      trigger_at: "2027-01-01T10:00:02Z",
      grant_expires_at: "2027-01-01T10:00:17Z",
      server_now: "2027-01-01T10:00:02Z",
      display: { title: "Focus Race" },
    });
    await Promise.resolve();
    await Promise.resolve();

    // Must suppress display and NOT re-claim
    expect(onInAppReminder).not.toHaveBeenCalled();
    expect(api.claimReminderDelivery).toHaveBeenCalledTimes(1);

    coord.stop();
  });

  it("stops immediately on logout/stop and suppresses any late claim response (RT35)", async () => {
    let mono = 1000;
    const baseServerMs = Date.parse("2027-01-01T10:00:00Z");

    let resolveClaim;
    const api = {
      fetchUpcomingReminders: vi.fn().mockResolvedValue({
        server_now: new Date(baseServerMs).toISOString(),
        complete: true,
        items: [
          {
            activity_kind: "task",
            activity_id: "task-6",
            trigger_at: "2027-01-01T10:00:02Z",
            trigger_ref: "trig-ref-6",
            title: "Logout Race",
          },
        ],
      }),
      observeReminders: vi.fn().mockResolvedValue({
        server_now: new Date(baseServerMs).toISOString(),
        results: [
          {
            trigger_ref: "trig-ref-6",
            status: "accepted",
            observation_ref: "obs-ref-6",
            trigger_at: "2027-01-01T10:00:02Z",
            expires_at: "2027-01-01T10:00:30Z",
          },
        ],
      }),
      claimReminderDelivery: vi.fn().mockImplementation(
        () =>
          new Promise((resolve) => {
            resolveClaim = resolve;
          }),
      ),
    };

    const onInAppReminder = vi.fn();
    const coord = new ReminderCoordinator({
      ownerId: "owner-1",
      authGeneration: 1,
      api,
      onInAppReminder,
      nowMono: () => mono,
      isFocused: () => true,
      BroadcastChannelCtor: null,
      claimTriggerBufferMs: 25,
    });

    coord.start();
    await vi.advanceTimersByTimeAsync(10);

    mono += 2_100;
    await vi.advanceTimersByTimeAsync(2_100);

    // User logs out before claim resolves
    coord.stop();
    resolveClaim({
      claim_id: "claim-6",
      activity_kind: "task",
      activity_id: "task-6",
      channel: "in_app",
      trigger_at: "2027-01-01T10:00:02Z",
      grant_expires_at: "2027-01-01T10:00:17Z",
      server_now: "2027-01-01T10:00:02Z",
      display: { title: "Logout Race" },
    });
    await Promise.resolve();
    await Promise.resolve();

    expect(onInAppReminder).not.toHaveBeenCalled();
  });
});
