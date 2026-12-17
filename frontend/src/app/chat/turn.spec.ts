import { TestBed } from '@angular/core/testing';
import { AnswerReply, Citation } from '../api/answer-api';
import { Turn } from './chat.service';
import { TurnView } from './turn';

const citation = (n: number, url: string): Citation => ({
  n,
  article: `Article ${n}`,
  section: 'Do',
  url,
  last_edited: '2026-11-03T00:00:00Z',
  kind: 'text',
  listing_name: null,
  quote: 'q',
});

const reply = (answer: string, citations: Citation[] = []): AnswerReply => ({
  answer,
  citations,
  provinces: [],
  truncated: false,
  summary: '',
  suggested_question: null,
});

async function render(turn: Turn, last = true): Promise<HTMLElement> {
  const fixture = TestBed.createComponent(TurnView);
  fixture.componentRef.setInput('turn', turn);
  fixture.componentRef.setInput('last', last);
  await fixture.whenStable();
  return fixture.nativeElement as HTMLElement;
}

describe('TurnView', () => {
  it('shows model and question text as text, never as HTML', async () => {
    const evil = '<img src=x onerror="alert(1)"><script>alert(2)</script>';
    const el = await render({ id: 1, question: evil, status: 'done', reply: reply(`Hi ${evil}`) });
    expect(el.querySelector('img, script')).toBeNull();
    expect(el.textContent).toContain('<script>alert(2)</script>');
  });

  it('links [n] to its Wikivoyage article, in a new tab', async () => {
    const url = 'https://en.wikivoyage.org/wiki/Banff_National_Park';
    const el = await render({
      id: 1,
      question: 'q',
      status: 'done',
      reply: reply('Johnston Canyon [1].', [citation(1, url)]),
    });
    const a = el.querySelector('a.cite') as HTMLAnchorElement;
    expect(a.getAttribute('href')).toBe(url);
    expect(a.getAttribute('rel')).toBe('noopener noreferrer');
    // The visible [1] stays in the link's name, then the article and the new-tab note.
    expect(a.textContent).toBe('[1] Source: Article 1 (opens in a new tab)');
    expect(a.hasAttribute('aria-label')).toBe(false);
  });

  for (const url of [
    'https://evil.example/',
    'https://en.wikivoyage.org.evil.example/wiki/Banff',
    'http://en.wikivoyage.org/wiki/Banff',
    'javascript:alert(1)//https://en.wikivoyage.org/',
  ]) {
    it(`leaves [n] as plain text for ${url}`, async () => {
      const el = await render({
        id: 1,
        question: 'q',
        status: 'done',
        reply: reply('See [1].', [citation(1, url)]),
      });
      expect(el.querySelector('a')).toBeNull();
      expect(el.textContent).toContain('See [1].');
    });
  }

  it('renders lists and bold text', async () => {
    const el = await render({
      id: 1,
      question: 'q',
      status: 'done',
      reply: reply('Try:\n- **Lake Agnes**\n- Johnston Canyon'),
    });
    expect(el.querySelectorAll('ul li')).toHaveLength(2);
    expect(el.querySelector('strong')?.textContent).toBe('Lake Agnes');
  });

  it('shows a status while the answer is on its way', async () => {
    const el = await render({ id: 1, question: 'q', status: 'pending' });
    expect(el.querySelector('[role=status]')?.textContent).toContain('Looking through the guide');
  });

  it('offers Try again on the last turn, but not for the daily limit or a rejected request', async () => {
    const busy = await render({ id: 1, question: 'q', status: 'error', error: 'busy' });
    expect(busy.textContent).toContain('used a lot recently');
    expect(busy.querySelector('button')?.textContent).toContain('Try again');

    const limit = await render({ id: 2, question: 'q', status: 'error', error: 'dailyLimit' });
    expect(limit.textContent).toContain('resets at midnight UTC');
    expect(limit.querySelector('button')).toBeNull();

    const rejected = await render({ id: 3, question: 'q', status: 'error', error: 'invalid' });
    expect(rejected.textContent).toContain('Try rewording it');
    expect(rejected.querySelector('button')).toBeNull();

    const older = await render({ id: 4, question: 'q', status: 'error', error: 'busy' }, false);
    expect(older.querySelector('button')).toBeNull();
  });

  it('announces a Try again click to the page', async () => {
    const fixture = TestBed.createComponent(TurnView);
    fixture.componentRef.setInput('turn', { id: 1, question: 'q', status: 'error', error: 'busy' });
    fixture.componentRef.setInput('last', true);
    let clicks = 0;
    fixture.componentInstance.retryClicked.subscribe(() => clicks++);
    await fixture.whenStable();
    (fixture.nativeElement as HTMLElement).querySelector('button')!.click();
    expect(clicks).toBe(1);
  });
});
