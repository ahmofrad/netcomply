import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import Markdown from "@/components/Markdown";

describe("Markdown renderer", () => {
  it("renders markdown tables safely without raw HTML", () => {
    const md = [
      "Found 2 policies.",
      "",
      "| Policy ID | Name | Action |",
      "|---|---|---|",
      "| 10 | <script>alert(1)</script> | accept |",
      "| 20 | `guest-out` | **deny** |",
    ].join("\n");
    const html = renderToStaticMarkup(createElement(Markdown, { text: md }));
    expect(html).toContain("<table");
    expect(html).toContain("<th>Policy ID</th>");
    expect(html).toContain("<td>10</td>");
    expect(html).toContain("&lt;script&gt;alert(1)&lt;/script&gt;");
    expect(html).toContain("<strong>deny</strong>");
    expect(html).toContain("guest-out");
  });

  it("renders bullet and ordered lists", () => {
    const html = renderToStaticMarkup(
      createElement(Markdown, { text: "1. First step\n2. Second step" })
    );
    expect(html).toContain("<ol");
    expect(html).toContain("<li>First step</li>");
  });
});
