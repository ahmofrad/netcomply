import React from "react";

/**
 * Minimal, safe markdown renderer for assistant summaries.
 * Supports: **bold**, *italic*, `code`, - bullet lists, paragraphs.
 * Everything is escaped first — no raw HTML can ever render.
 */
export default function Markdown({ text }: { text: string }) {
  const blocks = text.split(/\n\s*\n/).filter((b) => b.trim());
  return (
    <>
      {blocks.map((block, i) => {
        const lines = block.split("\n");
        const isList = lines.every((l) => l.trim().startsWith("- ") || l.trim() === "");
        if (isList && lines.length > 0 && lines[0].trim() !== "") {
          return (
            <ul key={i} style={{ margin: "4px 0", paddingLeft: 20 }}>
              {lines.map((l, j) => (
                <li key={j}>{inline(l.trim().replace(/^-\s+/, ""))}</li>
              ))}
            </ul>
          );
        }
        return (
          <p key={i} style={{ margin: "4px 0" }}>
            {lines.map((l, j) => (
              <React.Fragment key={j}>
                {j > 0 && <br />}
                {inline(l)}
              </React.Fragment>
            ))}
          </p>
        );
      })}
    </>
  );
}

function inline(text: string): React.ReactNode {
  // Escape happens implicitly: we return React text nodes, never HTML.
  const parts: React.ReactNode[] = [];
  const pattern = /(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`)/g;
  let last = 0;
  let match: RegExpExecArray | null;
  let key = 0;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) parts.push(text.slice(last, match.index));
    const token = match[0];
    if (token.startsWith("**")) {
      parts.push(<strong key={key++}>{token.slice(2, -2)}</strong>);
    } else if (token.startsWith("`")) {
      parts.push(
        <code key={key++} className="mono" style={{ background: "#eef2f7", padding: "1px 5px", borderRadius: 4 }}>
          {token.slice(1, -1)}
        </code>
      );
    } else {
      parts.push(<em key={key++}>{token.slice(1, -1)}</em>);
    }
    last = match.index + token.length;
  }
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}
