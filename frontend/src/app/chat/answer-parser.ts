/**
 * Turns an answer's light markdown into plain data: paragraphs, lists, bold text and [n] markers.
 * Templates render it with text interpolation only, so model output can never become HTML
 * (ADR 0017). Anything else (headings, links, tags) stays as literal text.
 */
export interface Inline {
  kind: 'text' | 'cite';
  text: string;
  bold: boolean;
  n: number; // the citation number, for a cite
}

export interface Block {
  kind: 'paragraph' | 'list';
  ordered: boolean;
  items: Inline[][]; // a paragraph has one item
}

const BULLET = /^\s*[-*•]\s+(.*)$/;
const NUMBERED = /^\s*\d{1,3}[.)]\s+(.*)$/;
const BOLD = /\*\*(.+?)\*\*/g;
const CITE = /\[(\d{1,3})\]/g;

export function parseAnswer(text: string, citationCount: number): Block[] {
  const blocks: Block[] = [];
  let paragraph: string[] = [];
  let list: Block | null = null;

  const endParagraph = () => {
    if (paragraph.length) {
      const items = [parseInline(paragraph.join(' '), citationCount)];
      blocks.push({ kind: 'paragraph', ordered: false, items });
      paragraph = [];
    }
  };
  const endList = () => {
    if (list) {
      blocks.push(list);
      list = null;
    }
  };

  for (const line of text.split(/\r?\n/)) {
    const bullet = BULLET.exec(line);
    const numbered = bullet ? null : NUMBERED.exec(line);
    const item = bullet ?? numbered;
    if (item) {
      endParagraph();
      const ordered = numbered !== null;
      if (list && list.ordered !== ordered) endList();
      list ??= { kind: 'list', ordered, items: [] };
      list.items.push(parseInline(item[1], citationCount));
    } else if (line.trim() === '') {
      // A blank line ends a paragraph but not a list: "1. a\n\n2. b" is one list.
      endParagraph();
    } else {
      endList();
      paragraph.push(line.trim());
    }
  }
  endParagraph();
  endList();
  return blocks;
}

export function parseInline(text: string, citationCount: number): Inline[] {
  const parts: Inline[] = [];
  let last = 0;
  for (const m of text.matchAll(BOLD)) {
    addCites(parts, text.slice(last, m.index), false, citationCount);
    addCites(parts, m[1], true, citationCount);
    last = m.index + m[0].length;
  }
  addCites(parts, text.slice(last), false, citationCount);
  return parts;
}

/** Only [n] with a matching citation becomes a link; [0] or [9] of 3 stays as text. */
function addCites(parts: Inline[], text: string, bold: boolean, citationCount: number): void {
  let last = 0;
  for (const m of text.matchAll(CITE)) {
    const n = Number(m[1]);
    if (n < 1 || n > citationCount) continue;
    addText(parts, text.slice(last, m.index), bold);
    parts.push({ kind: 'cite', text: `[${n}]`, bold: false, n });
    last = m.index + m[0].length;
  }
  addText(parts, text.slice(last), bold);
}

function addText(parts: Inline[], text: string, bold: boolean): void {
  if (!text) return;
  const prev = parts.at(-1);
  if (prev?.kind === 'text' && prev.bold === bold) {
    prev.text += text;
  } else {
    parts.push({ kind: 'text', text, bold, n: 0 });
  }
}
