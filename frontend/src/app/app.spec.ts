import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { App } from './app';
import { ChatService } from './chat/chat.service';

describe('App', () => {
  let fixture: ComponentFixture<App>;
  let page: HTMLElement;
  let http: HttpTestingController;

  beforeEach(async () => {
    TestBed.configureTestingModule({
      imports: [App],
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(App);
    page = fixture.nativeElement as HTMLElement;
    await fixture.whenStable();
  });

  afterEach(() => http.verify());

  const $ = <T extends Element>(selector: string) => page.querySelector(selector) as T;

  /** Enters a code; its check passes at once unless `pass` is false (then it stays open). */
  async function enterCode(code: string, pass = true) {
    $<HTMLInputElement>('#access-code').value = code;
    $<HTMLFormElement>('form.code').dispatchEvent(new Event('submit'));
    if (pass) http.expectOne('/api/warmdb').flush(null);
    await fixture.whenStable();
  }

  async function refuseCheck() {
    http
      .expectOne('/api/warmdb')
      .flush({ code: 'access_denied', message: 'x' }, { status: 401, statusText: 'x' });
    await fixture.whenStable();
  }

  async function type(text: string, key: Partial<KeyboardEventInit> = {}) {
    const box = $<HTMLTextAreaElement>('#question');
    box.value = text;
    box.dispatchEvent(new Event('input'));
    box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', ...key }));
    await fixture.whenStable();
  }

  it('starts with the title, and the question box locked until a code is entered', async () => {
    expect($('h1').textContent).toBe("Brog's Travel Guide");
    expect($<HTMLTextAreaElement>('#question').disabled).toBe(true);
    await enterCode('open-sesame');
    expect($<HTMLTextAreaElement>('#question').disabled).toBe(false);
    expect($('#access-code')).toBeNull();
    expect(document.activeElement?.id).toBe('question');
    expect(page.textContent).not.toContain('open-sesame');
  });

  it('on a wrong code, brings the code field back focused with the question kept', async () => {
    await enterCode('wrong');
    await type('Where is Moraine Lake?');
    http
      .expectOne('/api/answer')
      .flush({ code: 'access_denied', message: 'x' }, { status: 401, statusText: 'x' });
    await fixture.whenStable();
    expect(document.activeElement?.id).toBe('access-code');
    expect($('[role=alert]').textContent).toContain("didn't work");
    expect($<HTMLTextAreaElement>('#question').value).toBe('Where is Moraine Lake?');
    expect($('[role=log]')).toBeNull();
  });

  it('says it is checking the code, with the box usable, until the check passes', async () => {
    await enterCode('open-sesame', false);
    expect($('[role=status]').textContent).toContain('Checking code…');
    expect($<HTMLTextAreaElement>('#question').disabled).toBe(false);
    expect(document.activeElement?.id).toBe('question');
    http.expectOne('/api/warmdb').flush(null);
    await fixture.whenStable();
    expect($('[role=status]').textContent).toBe('');
  });

  it('on a wrong code found by the check, brings the code field back focused', async () => {
    await enterCode('wrong', false);
    await refuseCheck();
    expect(document.activeElement?.id).toBe('access-code');
    expect($('[role=alert]').textContent).toContain("didn't work");
    expect($<HTMLTextAreaElement>('#question').disabled).toBe(true);
    expect($('[role=status]').textContent).toBe('');
  });

  it('on a wrong code found while typing, leaves the cursor in the box', async () => {
    await enterCode('wrong', false);
    const box = $<HTMLTextAreaElement>('#question');
    box.value = 'Where is';
    box.dispatchEvent(new Event('input'));
    await refuseCheck();
    expect(box.disabled).toBe(false);
    expect(document.activeElement?.id).toBe('question');
    expect($('[role=alert]').textContent).toContain("didn't work");
    expect($<HTMLButtonElement>('form.ask button').disabled).toBe(true);
  });

  it('on a wrong code, puts a held question back in the box', async () => {
    await enterCode('wrong', false);
    await type('Where is Moraine Lake?');
    http.expectNone('/api/answer');
    expect($('[role=log]').textContent).toContain('Where is Moraine Lake?');
    await type('and', { shiftKey: true });
    await refuseCheck();
    expect($<HTMLTextAreaElement>('#question').value).toBe('Where is Moraine Lake?');
    expect(document.activeElement?.id).toBe('question');
    expect($('[role=log]')).toBeNull();
  });

  it('scrolls to a new turn, but not again when only its waking line changes', async () => {
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    try {
      await enterCode('open-sesame', false);
      await type('Where is Moraine Lake?');
      const calls = scroll.mock.calls.length;
      expect(calls).toBeGreaterThan(0);
      const chat = TestBed.inject(ChatService);
      chat.turns.update((turns) => turns.map((t) => ({ ...t, waking: true })));
      await fixture.whenStable();
      expect($('.waking').textContent).toBe('Waking up the guide…');
      expect(scroll.mock.calls.length).toBe(calls);
      http.expectOne('/api/warmdb').flush(null);
      http.expectOne('/api/answer').flush({
        answer: 'Near Lake Louise.',
        citations: [],
        provinces: [],
        truncated: false,
        summary: '',
        suggested_question: null,
      });
      await fixture.whenStable();
      expect(scroll.mock.calls.length).toBeGreaterThan(calls);
    } finally {
      delete (Element.prototype as Partial<Element>).scrollIntoView;
    }
  });

  it('shows the daily limit when the check finds it reached', async () => {
    await enterCode('open-sesame', false);
    http
      .expectOne('/api/warmdb')
      .flush({ code: 'daily_limit', message: 'x' }, { status: 429, statusText: 'x' });
    await fixture.whenStable();
    expect($('[role=alert]').textContent).toContain("Today's question limit");
    expect($<HTMLTextAreaElement>('#question').disabled).toBe(false);
  });

  it('asks on Enter, shows the answer, and starts over on New chat', async () => {
    await enterCode('open-sesame');
    await type('Best hikes', { shiftKey: true });
    http.expectNone('/api/answer');

    await type('Best hikes near Banff?');
    http.expectOne('/api/answer').flush({
      answer: 'Johnston Canyon.',
      citations: [],
      provinces: [],
      truncated: false,
      summary: '',
      suggested_question: null,
    });
    await fixture.whenStable();
    expect($('[role=log]').textContent).toContain('Johnston Canyon.');
    expect($<HTMLTextAreaElement>('#question').value).toBe('');
    expect($('.bar h1').textContent).toBe("Brog's Travel Guide");
    // Nothing about the chat or the code is kept in the browser.
    expect([localStorage.length, sessionStorage.length, document.cookie]).toEqual([0, 0, '']);

    $<HTMLButtonElement>('.bar button').click();
    await fixture.whenStable();
    expect($('[role=log]')).toBeNull();
    expect($('.intro h1').textContent).toBe("Brog's Travel Guide");
    expect(document.activeElement?.id).toBe('question');
  });

  it('asks a clicked suggestion at once, leaving a half-typed question in the box', async () => {
    await enterCode('open-sesame');
    await type('Skiing there?');
    http.expectOne('/api/answer').flush({
      answer: 'Did you mean skiing near Banff?',
      citations: [],
      provinces: [],
      truncated: false,
      summary: 's1',
      suggested_question: 'Where can I ski near Banff?',
    });
    await fixture.whenStable();
    const box = $<HTMLTextAreaElement>('#question');
    box.value = 'half typed';
    box.dispatchEvent(new Event('input'));

    $<HTMLButtonElement>('button.suggestion').click();
    const req = http.expectOne('/api/answer');
    expect(req.request.body).toEqual({
      question: 'Where can I ski near Banff?',
      history: [{ question: 'Skiing there?', answer: 'Did you mean skiing near Banff?' }],
      summary: 's1',
    });
    await fixture.whenStable();
    // The newer turn is now the last, so the old suggestion is gone.
    expect($('button.suggestion')).toBeNull();
    expect(box.value).toBe('half typed');
    req.flush({
      answer: 'Sunshine Village.',
      citations: [],
      provinces: [],
      truncated: false,
      summary: 's2',
      suggested_question: null,
    });
  });

  it('asks again for one province when a chip is clicked', async () => {
    await enterCode('open-sesame');
    await type('Where can I see Northern Lights?');
    http.expectOne('/api/answer').flush({
      answer: 'In several provinces.',
      citations: [],
      provinces: ['Yukon', 'Alberta'],
      truncated: false,
      summary: 's1',
      suggested_question: null,
    });
    await fixture.whenStable();

    $<HTMLButtonElement>('button.chip').click();
    const req = http.expectOne('/api/answer');
    expect(req.request.body).toEqual({
      question: 'Where can I see Northern Lights in Yukon?',
      history: [],
      summary: 's1',
      province: 'Yukon',
    });
    await fixture.whenStable();
    // The broad question stays on screen; its chips go once the new question is on its way.
    expect($('[role=log]').textContent).toContain('In several provinces.');
    expect($('button.chip')).toBeNull();
    req.flush({
      answer: 'Whitehorse.',
      citations: [],
      provinces: ['Yukon'],
      truncated: false,
      summary: 's2',
      suggested_question: null,
    });
  });

  it('says in the footer where questions go and that they are not stored', () => {
    const footer = $('footer').textContent ?? '';
    expect(footer).toContain("Anthropic's Claude API");
    expect(footer).toContain("aren't stored by this app");
    expect(footer).toContain('No analytics, no tracking cookies');
  });

  it('credits Wikivoyage with links to the site and the CC BY-SA licence', () => {
    const links = Array.from(page.querySelectorAll('footer a'));
    const hrefs = links.map((a) => a.getAttribute('href'));
    expect(hrefs).toContain('https://en.wikivoyage.org/');
    expect(hrefs).toContain('https://creativecommons.org/licenses/by-sa/4.0/');
    for (const a of links) {
      expect(a.getAttribute('rel')).toBe('noopener noreferrer');
      expect(a.textContent).toContain('(opens in a new tab)');
    }
  });
});
