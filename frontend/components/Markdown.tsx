import React from "react";

/**
 * Minimal, safe markdown renderer for assistant summaries.
 * Supports: headings, tables, **bold**, *italic*, `code`, bullet/ordered lists, paragraphs.
 * Everything is escaped first — no raw HTML can ever render.
 */

function parseRow(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  return trimmed.split("|").map((cell) => cell.trim());
}

function isSeparatorLine(line: string): boolean {
  const trimmed = line.trim();
  if (!trimmed.includes("|") && !trimmed.includes("-")) return false;
  const cells = parseRow(trimmed);
  return cells.length > 0 && cells.every((c) => /^:?-{3,}:?$/.test(c));
}

export default function Markdown({ text }: { text: string }) {
  const blocks = text.split(/\n\s*\n/).filter((b) => b.trim());
  return (
    <>
      {blocks.map((block, i) => {
        const lines = block.split("\n").filter((l) => l.trim() !== "");
        if (lines.length === 0) return null;

        if (lines.length >= 2 && lines[0].includes("|") && isSeparatorLine(lines[1])) {
          const headers = parseRow(lines[0]);
          const bodyRows = lines.slice(2).filter((l) => l.includes("|")).map(parseRow);
          return (
            <div key={i} className="table-wrap my-2">
              <table className="table">
                <thead>
                  <tr>
                    {headers.map((h, hi) => (
                      <th key={hi}>{inline(h)}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {bodyRows.map((row, ri) => (
                    <tr key={ri}>
                      {headers.map((_, ci) => (
                        <td key={ci}>{inline(row[ci] ?? "")}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        }

        const isBulletList = lines.every((l) => l.trim().startsWith("- ") || l.trim().startsWith("* "));
        if (isBulletList) {
          return (
            <ul key={i} className="md-list">
              {lines.map((l, j) => (
                <li key={j}>{inline(l.trim().replace(/^[-*]\s+/, ""))}</li>
              ))}
            </ul>
          );
        }

        const isOrderedList = lines.every((l) => /^\d+\.\s+/.test(l.trim()));
        if (isOrderedList) {
          return (
            <ol key={i} className="md-list">
              {lines.map((l, j) => (
                <li key={j}>{inline(l.trim().replace(/^\d+\.\s+/, ""))}</li>
              ))}
            </ol>
          );
        }

        if (lines.length === 1 && /^#{1,4}\s+/.test(lines[0].trim())) {
          const headingText = lines[0].trim().replace(/^#{1,4}\s+/, "");
          return (
            <p key={i} className="my-1">
              <strong>{inline(headingText)}</strong>
            </p>
          );
        }

        return (
          <p key={i} className="my-1">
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
        <code key={key++} className="mono code-inline">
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
