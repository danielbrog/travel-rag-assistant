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

  describe('sources list', () => {
    const wiki = (page: string) => `https://en.wikivoyage.org/wiki/${page}`;
    const done = (citations: Citation[]): Turn => ({
      id: 1,
      question: 'q',
      status: 'done',
      reply: reply('See [1].', citations),
    });
    // What a sighted reader sees: each item's text without the hidden new-tab note.
    const items = (el: HTMLElement) =>
      Array.from(el.querySelectorAll('.sources li'), (li) => {
        const copy = li.cloneNode(true) as HTMLElement;
        copy.querySelectorAll('.visually-hidden').forEach((hidden) => hidden.remove());
        return copy.textContent ?? '';
      });

    it('is folded, counts the sources and numbers them in order', async () => {
      const el = await render(done([citation(1, wiki('A')), citation(2, wiki('B'))]));
      const details = el.querySelector('details.sources') as HTMLDetailsElement;
      expect(details.open).toBe(false);
      expect(details.querySelector('summary')?.textContent).toBe('Sources (2)');
      expect(details.querySelectorAll('ol > li')).toHaveLength(2);
      expect(items(el)[0]).toContain('Article 1 › Do');
      expect(items(el)[1]).toContain('Article 2 › Do');
    });

    it('leaves out a missing section, and shows listing names only for listings', async () => {
      const el = await render(
        done([
          { ...citation(1, wiki('A')), section: null },
          { ...citation(2, wiki('B')), kind: 'listing', listing_name: 'Bluenose II Restaurant' },
          { ...citation(3, wiki('C')), listing_name: 'Not a listing' },
          { ...citation(4, wiki('D')), kind: 'listing', listing_name: null },
        ]),
      );
      const [first, second, third, fourth] = items(el);
      expect(first).not.toContain('›');
      expect(second).toContain('Article 2 › Do · Bluenose II Restaurant');
      expect(third).not.toContain('Not a listing');
      expect(fourth).not.toContain('·');
    });

    it('shows the last-edited date in UTC, and skips a date it cannot read', async () => {
      // West of UTC, so midnight UTC on 3 Nov is still 2 Nov locally: this fails if the date
      // were shown in local time, even on a CI machine set to UTC.
      vi.stubEnv('TZ', 'America/Halifax');
      onTestFinished(() => {
        vi.unstubAllEnvs();
      });
      const el = await render(
        done([
          citation(1, wiki('A')),
          { ...citation(2, wiki('B')), last_edited: '2026-11-12T23:30:00-05:00' },
          { ...citation(3, wiki('C')), last_edited: 'nonsense' },
        ]),
      );
      const [first, second, third] = items(el);
      expect(first).toContain('Edited 3 Nov 2026');
      expect(second).toContain('Edited 13 Nov 2026');
      expect(third).toContain('Article 3');
      expect(third).not.toContain('Edited');
    });

    it('links the article to Wikivoyage, in a new tab', async () => {
      const el = await render(done([citation(1, wiki('Banff'))]));
      const a = el.querySelector('.sources a') as HTMLAnchorElement;
      expect(a.getAttribute('href')).toBe(wiki('Banff'));
      expect(a.getAttribute('target')).toBe('_blank');
      expect(a.getAttribute('rel')).toBe('noopener noreferrer');
      expect(a.textContent).toBe('Article 1 (opens in a new tab)');
    });

    it('shows the article as plain text when its URL is not Wikivoyage', async () => {
      const el = await render(done([citation(1, 'https://evil.example/')]));
      expect(el.querySelector('.sources a')).toBeNull();
      expect(items(el)[0]).toContain('Article 1');
    });

    it('shows every field as text, never as HTML', async () => {
      const evil = '<img src=x onerror="alert(1)">';
      const el = await render(
        done([
          {
            ...citation(1, wiki('A')),
            article: evil,
            section: evil,
            kind: 'listing',
            listing_name: evil,
          },
        ]),
      );
      expect(el.querySelector('.sources img')).toBeNull();
      expect(items(el)[0]).toContain(`${evil} › ${evil} · ${evil}`);
    });

    it('is not shown without sources, or while waiting or after an error', async () => {
      for (const turn of [
        done([]),
        { id: 1, question: 'q', status: 'pending' },
        { id: 1, question: 'q', status: 'error', error: 'busy' },
      ] as Turn[]) {
        expect((await render(turn)).querySelector('.sources')).toBeNull();
      }
    });
  });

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
