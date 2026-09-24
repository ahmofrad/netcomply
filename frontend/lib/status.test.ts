import { describe, expect, it } from "vitest";
import { statusBadge } from "./status";

describe("statusBadge", () => {
  it("maps success-family states to green", () => {
    expect(statusBadge("SUCCESS")).toBe("status green");
    expect(statusBadge("VERIFIED")).toBe("status green");
  });

  it("maps failure-family states to red", () => {
    expect(statusBadge("FAILED")).toBe("status red");
    expect(statusBadge("BLOCKED")).toBe("status red");
    expect(statusBadge("UNSUPPORTED")).toBe("status red");
  });

  it("maps in-flight states to blue", () => {
    expect(statusBadge("EXECUTING")).toBe("status blue");
    expect(statusBadge("AWAITING_APPROVAL")).not.toBe("status blue");
  });

  it("maps partial and stale to amber", () => {
    expect(statusBadge("PARTIAL")).toBe("status amber");
    expect(statusBadge("STALE")).toBe("status amber");
  });

  it("falls back to grey for unknown states", () => {
    expect(statusBadge("SOMETHING_NEW")).toBe("status grey");
    expect(statusBadge("")).toBe("status grey");
  });
});
