import { describe, expect, it, vi } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@/lib/api", () => ({ api: { previewNetboxImport: vi.fn() } }));

import NetboxImportButton from "@/components/NetboxImportButton";

describe("NetboxImportButton", () => {
  it("offers switch, firewall, server, and storage previews with switches selected by default", () => {
    const html = renderToStaticMarkup(createElement(NetboxImportButton));
    expect(html).toContain('id="netbox-import-kind"');
    expect(html).toContain("<option value=\"switch\" selected=\"\">Switches</option>");
    expect(html).toContain("<option value=\"firewall\">Firewalls</option>");
    expect(html).toContain("<option value=\"server\">Servers</option>");
    expect(html).toContain("<option value=\"storage\">Storage</option>");
    expect(html).toContain("<option value=\"router\">Routers</option>");
    expect(html).toContain("<option value=\"camera\">Cameras</option>");
    expect(html).toContain("<option value=\"nvr\">NVRs (recorders)</option>");
    expect(html).toContain("Import from NetBox");
  });
});
