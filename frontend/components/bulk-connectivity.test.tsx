import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  CONNECTIVITY_TEST_INTERVAL_MS,
  partitionConnectivityTargets,
  runBulkConnectivityTests,
  summarizeBulkTestRows,
  TERMINAL_TASK_STATES,
  type BulkTestRow,
  type TestableDevice,
} from "@/components/BulkConnectivityTest";
import { api, type TaskDetail } from "@/lib/api";

function device(id: string, enabled = true, profile: string | null = "profile"): TestableDevice {
  return { id, hostname: `SW-${id.toUpperCase()}`, enabled, credential_profile_id: profile };
}

function task(id: string, status = "READY"): TaskDetail {
  return {
    id,
    task_type: "OBSERVE",
    status,
    error_code: null,
    error_message: null,
    original_prompt: null,
    intent: null,
    targets: [],
    created_at: null,
    completed_at: null,
  };
}

describe("bulk connectivity test orchestration", () => {
  afterEach(async () => {
    const { bulkTestTiming } = await import("@/components/BulkConnectivityTest");
    bulkTestTiming.lastQueueStartedAt = 0;
    vi.restoreAllMocks();
  });

  it("includes enabled, credentialed devices regardless of search and explicitly skips the rest", () => {
    const result = partitionConnectivityTargets([
      device("one"),
      device("disabled", false),
      device("uncredentialed", true, null),
    ]);
    expect(result.eligible.map((row) => row.id)).toEqual(["one"]);
    expect(result.skipped.map((row) => row.id)).toEqual(["disabled", "uncredentialed"]);
  });

  it("queues each eligible device, skips invalid targets, and polls to terminal states", async () => {
    const rows: BulkTestRow[] = [];
    const testDevice = vi.fn(async (id: string) => task(`task-${id}`));
    const getTask = vi.fn(async (id: string) => task(id, id === "task-one" ? "SUCCESS" : "FAILED"));
    const refreshed = vi.fn();
    await runBulkConnectivityTests(
      [device("one"), device("two"), device("off", false), device("none", true, null)],
      (row) => rows.push(row),
      () => false,
      {
        client: { testDevice, getTask },
        queueIntervalMs: 1,
        pollIntervalMs: 1,
        sleep: async () => {},
        onTaskFinished: refreshed,
      },
    );
    expect(testDevice.mock.calls.map(([id]) => id)).toEqual(["one", "two"]);
    expect(getTask).toHaveBeenCalledTimes(2);
    expect(refreshed).toHaveBeenCalledTimes(2);
    expect(rows.at(-1)?.status).toBe("failed");
    const latest = new Map(rows.map((row) => [row.device.id, row]));
    expect(latest.get("one")?.status).toBe("success");
    expect(latest.get("off")?.message).toBe("Disabled device");
    expect(latest.get("none")?.message).toBe("No credential profile assigned");
  });

  it("keeps polling queued work after stopping and never claims it cancelled device work", async () => {
    let stop = false;
    const rows: BulkTestRow[] = [];
    const getTask = vi.fn(async (id: string) => task(id, "SUCCESS"));
    await runBulkConnectivityTests(
      [device("one"), device("two"), device("three")],
      (row) => rows.push(row),
      () => stop,
      {
        client: {
          testDevice: vi.fn(async (id: string) => {
            stop = true;
            return task(`task-${id}`);
          }),
          getTask,
        },
        sleep: async () => {},
      },
    );
    expect(rows.filter((row) => row.status === "cancelled").map((row) => row.device.id)).toEqual(["two", "three"]);
    expect(rows.filter((row) => row.device.id === "one").at(-1)?.status).toBe("success");
    expect(getTask).toHaveBeenCalledWith("task-one");
  });

  it("reports a failed queue request separately and continues with the remaining devices", async () => {
    const rows: BulkTestRow[] = [];
    const testDevice = vi.fn(async (id: string) => {
      if (id === "one") throw new Error("RATE_LIMITED");
      return task("task-two");
    });
    await runBulkConnectivityTests(
      [device("one"), device("two")],
      (row) => rows.push(row),
      () => false,
      {
        client: { testDevice, getTask: vi.fn(async () => task("task-two", "SUCCESS")) },
        queueIntervalMs: 1,
        pollIntervalMs: 1,
        sleep: async () => {},
      },
    );
    expect(rows.filter((row) => row.device.id === "one").at(-1)).toMatchObject({ status: "not_queued", message: "Test could not be started", detail: "RATE_LIMITED" });
    expect(rows.at(-1)?.status).toBe("success");
    expect(testDevice).toHaveBeenCalledTimes(2);
  });

  it("preserves poll errors as an honest unresolved outcome and refreshes successful results", async () => {
    const rows: BulkTestRow[] = [];
    const refreshed = vi.fn();
    await runBulkConnectivityTests(
      [device("one"), device("two")],
      (row) => rows.push(row),
      () => false,
      {
        client: {
          testDevice: vi.fn(async (id: string) => task(`task-${id}`)),
          getTask: vi.fn(async (id: string) => {
            if (id === "task-one") throw new Error("Network interrupted");
            return task(id, "SUCCESS");
          }),
        },
        queueIntervalMs: 1,
        pollIntervalMs: 1,
        sleep: async () => {},
        onTaskFinished: refreshed,
      },
    );
    expect(rows.find((row) => row.status === "poll_error")?.detail).toContain("The task may still be running");
    expect(refreshed).toHaveBeenCalledTimes(1);
  });

  it("does not poll tasks that never reached a terminal state twice", async () => {
    const getTask = vi.fn(async () => task("task-one", "SUCCESS"));
    await runBulkConnectivityTests(
      [device("one")],
      () => {},
      () => false,
      {
        client: { testDevice: vi.fn(async () => task("task-one")), getTask },
        pollIntervalMs: 1,
        sleep: async () => {},
      },
    );
    expect(getTask).toHaveBeenCalledTimes(1);
    expect(TERMINAL_TASK_STATES.has("EXECUTING")).toBe(false);
    expect(TERMINAL_TASK_STATES.has("SUCCESS")).toBe(true);
  });

  it("shows a returned success immediately without polling or waiting for the remaining queue", async () => {
    const rows: BulkTestRow[] = [];
    const getTask = vi.fn();
    const waiters: Array<() => void> = [];
    let stop = false;
    const run = runBulkConnectivityTests(
      [device("one"), device("two")],
      (row) => rows.push(row),
      () => stop,
      {
        client: {
          testDevice: vi.fn(async () => task("task-one", "SUCCESS")),
          getTask,
        },
        queueIntervalMs: 1000,
        sleep: () => new Promise((resolve) => waiters.push(resolve)),
      },
    );
    for (let attempt = 0; attempt < 10 && waiters.length === 0; attempt++) await Promise.resolve();
    expect(rows.at(-1)).toMatchObject({ status: "success", taskId: "task-one", message: "Connected and read device facts" });
    expect(rows.filter((row) => row.device.id === "two")).toHaveLength(0);
    expect(getTask).not.toHaveBeenCalled();
    stop = true;
    waiters.splice(0).forEach((resolve) => resolve());
    await run;
  });

  it("polls an unfinished task while later devices wait in the queue", async () => {
    vi.useFakeTimers();
    try {
      const rows: BulkTestRow[] = [];
      const getTask = vi.fn(async () => task("task-one", "SUCCESS"));
      const run = runBulkConnectivityTests(
        [device("one"), device("two")],
        (row) => rows.push(row),
        () => false,
        {
          client: {
            testDevice: vi.fn(async (id) => task(`task-${id}`, id === "one" ? "EXECUTING" : "SUCCESS")),
            getTask,
          },
          queueIntervalMs: 1000,
          pollIntervalMs: 3000,
        },
      );
      await vi.advanceTimersByTimeAsync(3000);
      expect(rows.filter((row) => row.device.id === "one").at(-1)?.status).toBe("success");
      expect(getTask).toHaveBeenCalledWith("task-one");
      expect(rows.filter((row) => row.device.id === "two").at(-1)?.status).toBe("success");
      await run;
    } finally {
      vi.useRealTimers();
    }
  });

  it("reports queue-wait countdowns and clears them before a device starts", async () => {
    vi.useFakeTimers();
    try {
      const waits: number[] = [];
      const run = runBulkConnectivityTests(
        [device("one"), device("two")],
        () => {},
        () => false,
        {
          client: { testDevice: vi.fn(async (id) => task(`task-${id}`, "SUCCESS")), getTask: vi.fn() },
          queueIntervalMs: 1000,
          onQueueWait: (ms) => waits.push(ms),
        },
      );
      for (let attempt = 0; attempt < 10 && waits.length < 3; attempt++) await Promise.resolve();
      expect(waits.at(-1)).toBeGreaterThan(0);
      await vi.advanceTimersByTimeAsync(1000);
      await run;
      expect(waits.at(-1)).toBe(0);
    } finally {
      vi.useRealTimers();
    }
  });

  it("has a queue interval below 30 requests per minute", () => {
    expect(60000 / CONNECTIVITY_TEST_INTERVAL_MS).toBeLessThan(30);
  });

  it("summarizes outcomes without hiding queue or polling failures", () => {
    const rows = [
      { device: device("success"), status: "success" },
      { device: device("failed"), status: "failed" },
      { device: device("limited"), status: "not_queued" },
      { device: device("poll"), status: "poll_error" },
      { device: device("partial"), status: "partial" },
      { device: device("skip"), status: "skipped" },
      { device: device("queued"), status: "queued" },
    ] satisfies BulkTestRow[];
    expect(summarizeBulkTestRows(rows)).toEqual({ succeeded: 1, failed: 4, started: 6, active: 1, finished: 6 });
  });
});

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: () => {}, push: () => {}, refresh: () => {} }),
  usePathname: () => "/devices",
  useSearchParams: () => new URLSearchParams(),
}));

describe("bulk connectivity test integration", () => {
  it("renders the button and confirmation controls on the Devices page", async () => {
    vi.spyOn(api, "me").mockResolvedValue({ id: "admin", username: "admin", permissions: ["device.test"] });
    const { default: DevicesPage } = await import("@/app/devices/page");
    const html = renderToStaticMarkup(createElement(DevicesPage));
    expect(html).toContain("Test all connectivity");
    expect(html).toContain("+ Add Device");
    expect(html).toContain("Manage your network inventory.");
  });
});
