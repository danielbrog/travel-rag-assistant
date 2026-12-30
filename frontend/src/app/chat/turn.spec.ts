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

  describe('cut-short note', () => {
    const answered = (truncated: boolean): Turn => ({
      id: 1,
      question: 'q',
      status: 'done',
      reply: { ...reply('A long answer'), truncated },
    });

    it('says when an answer was cut short, on older turns too, as a quiet note', async () => {
      for (const last of [true, false]) {
        const note = (await render(answered(true), last)).querySelector('.note');
        expect(note?.textContent).toBe(
          'This answer was cut short. Ask about one part for more detail.',
        );
        expect(note?.closest('[role=alert], .warning')).toBeNull();
      }
    });

    it('is not shown for a complete answer', async () => {
      expect((await render(answered(false))).querySelector('.note')).toBeNull();
    });
  });

  describe('province chips', () => {
    const spanning = (provinces: string[], extra: Partial<Turn> = {}): Turn => ({
      id: 7,
      question: 'Northern Lights?',
      status: 'done',
      reply: { ...reply('Several places.'), provinces },
      ...extra,
    });
    const chips = (el: HTMLElement) =>
      Array.from(el.querySelectorAll('button.chip'), (b) => b.textContent);

    it('offers each province once, under a lead-in that labels the group', async () => {
      const el = await render(spanning(['Yukon', 'Alberta', 'Yukon']));
      expect(chips(el)).toEqual(['Yukon', 'Alberta']);
      const group = el.querySelector('[role=group]')!;
      const label = el.querySelector(`#${group.getAttribute('aria-labelledby')}`);
      expect(label?.textContent?.trim()).toBe('For a more accurate answer, focus on one province:');
    });

    it('hands the clicked province to the page, and shows names as text only', async () => {
      const evil = '<img src=x onerror="alert(1)">';
      const fixture = TestBed.createComponent(TurnView);
      fixture.componentRef.setInput('turn', spanning(['Yukon', evil]));
      fixture.componentRef.setInput('last', true);
      const clicked: string[] = [];
      fixture.componentInstance.provinceClicked.subscribe((p) => clicked.push(p));
      await fixture.whenStable();
      const el = fixture.nativeElement as HTMLElement;
      expect(el.querySelector('.chips img')).toBeNull();
      expect(chips(el)).toEqual(['Yukon', evil]);
      (el.querySelector('button.chip') as HTMLButtonElement).click();
      expect(clicked).toEqual(['Yukon']);
    });

    it('is not shown for one province, an older or narrowed turn, or beside a suggestion', async () => {
      const none = async (turn: Turn, last = true) =>
        expect((await render(turn, last)).querySelector('.narrow')).toBeNull();
      await none(spanning(['Yukon']));
      await none(spanning(['Yukon', 'Yukon']));
      await none(spanning(['Yukon', 'Alberta']), false);
      await none(spanning(['Yukon', 'Alberta'], { narrows: { province: 'Yukon', from: 6 } }));
      await none({
        ...spanning([]),
        reply: {
          ...reply('Did you mean Banff?'),
          provinces: ['Yukon', 'Alberta'],
          suggested_question: 'Banff?',
        },
      });
    });
  });

  describe('suggestion button', () => {
    const suggesting = (suggested_question: string | null): Turn => ({
      id: 1,
      question: 'Skiing there?',
      status: 'done',
      reply: { ...reply('Did you mean Banff?'), suggested_question },
    });

    it('shows the suggested question as text, and hands it to the page on click', async () => {
      const evil = 'Ski <img src=x onerror="alert(1)"> in Banff?';
      const fixture = TestBed.createComponent(TurnView);
      fixture.componentRef.setInput('turn', suggesting(evil));
      fixture.componentRef.setInput('last', true);
      const clicked: string[] = [];
      fixture.componentInstance.suggestionClicked.subscribe((text) => clicked.push(text));
      await fixture.whenStable();

      const button = (fixture.nativeElement as HTMLElement).querySelector(
        'button.suggestion',
      ) as HTMLButtonElement;
      expect(button.textContent).toBe(evil);
      expect(button.querySelector('img')).toBeNull();
      button.click();
      expect(clicked).toEqual([evil]);
    });

    it('is not shown without a suggestion, or on an older turn', async () => {
      expect((await render(suggesting(null))).querySelector('.suggestion')).toBeNull();
      expect((await render(suggesting('   '))).querySelector('.suggestion')).toBeNull();
      expect((await render(suggesting('Banff?'), false)).querySelector('.suggestion')).toBeNull();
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
    expect(el.querySelector('.waking')?.textContent).toBe('');
  });

  it('adds a waking line under the status, keeping it, while the guide wakes', async () => {
    const el = await render({ id: 1, question: 'q', status: 'pending', waking: true });
    expect(el.querySelector('[role=status]')?.textContent).toContain('Looking through the guide');
    expect(el.querySelector('.waking')?.textContent).toBe('Waking up the guide…');
    expect(el.querySelector('.waking')?.getAttribute('role')).toBe('status');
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
