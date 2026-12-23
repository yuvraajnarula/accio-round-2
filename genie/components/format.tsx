// Tiny formatting helpers: INR display and a lightweight, safe markdown-ish renderer
// (no dangerouslySetInnerHTML anywhere — model output is rendered as React nodes).
import type { ReactNode } from 'react';

export function formatINR(value: number | null | undefined): string {
  const n = Math.round(Number(value ?? 0));
  return `₹${n.toLocaleString('en-IN')}`;
}

function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const out: ReactNode[] = [];
  // Split on **bold** and `code` spans.
  const re = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  let last = 0;
  let match: RegExpExecArray | null;
  let i = 0;
  while ((match = re.exec(text)) !== null) {
    if (match.index > last) out.push(text.slice(last, match.index));
    const token = match[0];
    if (token.startsWith('**') && token.endsWith('**')) {
      out.push(<strong key={`${keyPrefix}-b${i}`}>{token.slice(2, -2)}</strong>);
    } else {
      out.push(<code key={`${keyPrefix}-c${i}`}>{token.slice(1, -1)}</code>);
    }
    last = match.index + token.length;
    i += 1;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

export function renderRichText(text: string): ReactNode {
  const lines = (text ?? '').replace(/\r\n/g, '\n').split('\n');
  const blocks: ReactNode[] = [];
  let bullets: string[] = [];
  let key = 0;

  const flushBullets = () => {
    if (bullets.length === 0) return;
    blocks.push(
      <ul className="md-ul" key={`ul-${key++}`}>
        {bullets.map((b, i) => (
          <li key={i}>{renderInline(b, `li-${key}-${i}`)}</li>
        ))}
      </ul>,
    );
    bullets = [];
  };

  for (const raw of lines) {
    const line = raw.trimEnd();
    const trimmed = line.trim();
    const bulletMatch = /^([-*•])\s+(.*)$/.exec(trimmed);
    if (bulletMatch) {
      bullets.push(bulletMatch[2]);
      continue;
    }
    flushBullets();
    if (!trimmed) {
      blocks.push(<div className="md-gap" key={`gap-${key++}`} />);
      continue;
    }
    const heading = /^#{1,4}\s+(.*)$/.exec(trimmed);
    if (heading) {
      blocks.push(
        <div className="md-heading" key={`h-${key++}`}>
          {renderInline(heading[1], `h-${key}`)}
        </div>,
      );
      continue;
    }
    if (trimmed.startsWith('|') && trimmed.endsWith('|')) {
      const cells = trimmed
        .slice(1, -1)
        .split('|')
        .map((c) => c.trim());
      if (cells.every((c) => /^:?-{2,}:?$/.test(c))) continue; // table separator row
      blocks.push(
        <div className="md-row" key={`tr-${key++}`}>
          {cells.map((c, i) => (
            <span key={i}>{renderInline(c, `td-${key}-${i}`)}</span>
          ))}
        </div>,
      );
      continue;
    }
    const numbered = /^(\d+)\.\s+(.*)$/.exec(trimmed);
    if (numbered) {
      blocks.push(
        <div className="md-li-num" key={`n-${key++}`}>
          <span className="md-num">{numbered[1]}.</span> {renderInline(numbered[2], `n-${key}`)}
        </div>,
      );
      continue;
    }
    blocks.push(
      <div className="md-p" key={`p-${key++}`}>
        {renderInline(line, `p-${key}`)}
      </div>,
    );
  }
  flushBullets();
  return <>{blocks}</>;
}
