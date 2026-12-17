import { Inline, parseAnswer, parseInline } from './answer-parser';

const text = (parts: Inline[]) => parts.map((p) => p.text).join('');

describe('parseAnswer', () => {
  it('splits paragraphs on blank lines and joins wrapped lines', () => {
    const blocks = parseAnswer('First line\ncontinues.\n\nSecond paragraph.', 0);
    expect(blocks.map((b) => b.kind)).toEqual(['paragraph', 'paragraph']);
    expect(text(blocks[0].items[0])).toBe('First line continues.');
  });

  it('reads bullet and numbered lists, and a paragraph after them', () => {
    const blocks = parseAnswer(
      'Try:\n- Johnston Canyon\n* Lake Agnes\n1. First\n2) Second\nDone.',
      0,
    );
    expect(blocks.map((b) => [b.kind, b.ordered, b.items.length])).toEqual([
      ['paragraph', false, 1],
      ['list', false, 2],
      ['list', true, 2],
      ['paragraph', false, 1],
    ]);
    expect(text(blocks[1].items[1])).toBe('Lake Agnes');
  });

  it('keeps a list whole across blank lines between its items', () => {
    const blocks = parseAnswer('1. a\n\n2. b\n\n3. c\n\nAfter.', 0);
    expect(blocks.map((b) => [b.kind, b.items.length])).toEqual([
      ['list', 3],
      ['paragraph', 1],
    ]);
  });

  it('returns nothing for empty text', () => {
    expect(parseAnswer('', 0)).toEqual([]);
    expect(parseAnswer('\n\n', 0)).toEqual([]);
  });
});

describe('parseInline', () => {
  it('turns [n] into a cite only when that citation exists', () => {
    const parts = parseInline('Falls [1][3], see [0] and [4].', 3);
    expect(parts.filter((p) => p.kind === 'cite').map((p) => p.n)).toEqual([1, 3]);
    expect(text(parts)).toBe('Falls [1][3], see [0] and [4].');
  });

  it('marks bold text, including a cite inside it', () => {
    const parts = parseInline('Go to **Banff [2]** in June.', 2);
    expect(parts).toEqual([
      { kind: 'text', text: 'Go to ', bold: false, n: 0 },
      { kind: 'text', text: 'Banff ', bold: true, n: 0 },
      { kind: 'cite', text: '[2]', bold: false, n: 2 },
      { kind: 'text', text: ' in June.', bold: false, n: 0 },
    ]);
  });

  it('keeps tags, images and links as literal text', () => {
    const input = '<img src=x onerror=alert(1)> [site](http://evil.example) <script>x</script>';
    const parts = parseInline(input, 5);
    expect(parts).toHaveLength(1);
    expect(parts[0].text).toBe(input);
  });
});
