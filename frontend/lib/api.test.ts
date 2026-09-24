import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "./api";

describe("api client", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("returns parsed JSON on success", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ items: [], page: { limit: 50, offset: 0, total: 0 } }), { status: 200 }))
    );
    const res = await api.listDevices();
    expect(res.page.total).toBe(0);
  });

  it("throws structured API errors with code and message", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(
            JSON.stringify({
              error: {
                code: "DEVICE_ALREADY_EXISTS",
                message: "A device with this hostname already exists.",
                details: {},
                request_id: "req_1",
              },
            }),
            { status: 409 }
          )
      )
    );
    await expect(api.listDevices()).rejects.toThrow("DEVICE_ALREADY_EXISTS");
  });
});
