import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { AnswerReply } from '../api/answer-api';
import { ChatService } from './chat.service';

const reply = (answer: string, extra: Partial<AnswerReply> = {}): AnswerReply => ({
  answer,
  citations: [],
  provinces: [],
  truncated: false,
  summary: '',
  suggested_question: null,
  ...extra,
});

describe('ChatService', () => {
  let chat: ChatService;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    chat = TestBed.inject(ChatService);
    http = TestBed.inject(HttpTestingController);
    chat.setAccessCode('  open-sesame ');
  });

  afterEach(() => http.verify());

  function ask(question: string, answer: AnswerReply) {
    chat.send(question);
    const req = http.expectOne('/api/answer');
    req.flush(answer);
    return req.request;
  }

  it('posts the question with the access code and only known fields', () => {
    const request = ask('Best hikes near Banff?', reply('Johnston Canyon.'));
    expect(request.method).toBe('POST');
    expect(request.timeout).toBe(28_000);
    expect(request.headers.get('X-Access-Code')).toBe('open-sesame');
    expect(request.body).toEqual({ question: 'Best hikes near Banff?', history: [], summary: '' });
    expect(chat.turns()[0]).toMatchObject({ status: 'done', question: 'Best hikes near Banff?' });
  });

  it('rejects a code that cannot go in a header, without sending anything', () => {
    expect(chat.setAccessCode('café')).toBe(false);
    expect(chat.setAccessCode('   ')).toBe(false);
    expect(chat.accessCode()).toBeNull();
    expect(chat.codeRejected()).toBe(true);
    chat.send('Hello?');
    http.expectNone('/api/answer');
  });

  it('sends the last three exchanges, oldest first, and echoes summary and suggestion', () => {
    ask('q1', reply('a1'));
    ask('q2', reply('a2'));
    ask('q3', reply('a3'));
    ask('q4', reply('a4', { summary: 'Banff: hikes', suggested_question: 'Hikes in Banff?' }));
    const request = ask('yes', reply('a5', { summary: 'Banff: hikes, June' }));
    expect(request.body).toEqual({
      question: 'yes',
      history: [
        { question: 'q2', answer: 'a2' },
        { question: 'q3', answer: 'a3' },
        { question: 'q4', answer: 'a4' },
      ],
      summary: 'Banff: hikes',
      suggested_question: 'Hikes in Banff?',
    });
    // The next reply replaces both: no suggestion this time.
    expect(ask('next', reply('a6')).body).toMatchObject({ summary: 'Banff: hikes, June' });
  });

  it('leaves the suggestion out when the question is the suggestion itself', () => {
    ask('Skiing there?', reply('a1', { summary: 's1', suggested_question: 'Ski in Banff?' }));
    const request = ask('Ski in Banff?', reply('a2'));
    expect(request.body).toEqual({
      question: 'Ski in Banff?',
      history: [{ question: 'Skiing there?', answer: 'a1' }],
      summary: 's1',
    });
  });

  it('keeps the context after a failure, leaves the failed turn out, and retries it', () => {
    ask('q1', reply('a1', { summary: 's1' }));
    chat.send('q2');
    http.expectOne('/api/answer').flush({ message: 'busy' }, { status: 429, statusText: 'x' });
    expect(chat.turns()[1]).toMatchObject({ status: 'error', error: 'busy' });

    chat.retry();
    const req = http.expectOne('/api/answer');
    expect(req.request.body).toEqual({
      question: 'q2',
      history: [{ question: 'q1', answer: 'a1' }],
      summary: 's1',
    });
    req.flush(reply('a2'));
    expect(chat.turns().map((t) => t.status)).toEqual(['done', 'done']);
  });

  it('on a wrong code, asks for it again and puts the question back in the box', () => {
    chat.send('Where is Moraine Lake?');
    http
      .expectOne('/api/answer')
      .flush({ code: 'access_denied', message: 'x' }, { status: 401, statusText: 'x' });
    expect(chat.turns()).toEqual([]);
    expect(chat.accessCode()).toBeNull();
    expect(chat.codeRejected()).toBe(true);
    expect(chat.draft()).toBe('Where is Moraine Lake?');
  });

  it('sends one question at a time and ignores empty ones', () => {
    chat.send('   ');
    http.expectNone('/api/answer');
    chat.send('first');
    chat.send('second');
    http.expectOne('/api/answer').flush(reply('a'));
    expect(chat.turns().map((t) => t.question)).toEqual(['first']);
  });

  it('starts over on New chat, drops a late reply, and keeps the code', () => {
    ask('q1', reply('a1', { summary: 's1', suggested_question: 'sq' }));
    chat.send('q2');
    const late = http.expectOne('/api/answer');
    chat.newChat();
    expect(late.cancelled).toBe(true);
    expect(chat.turns()).toEqual([]);
    expect(chat.accessCode()).toBe('open-sesame');
    expect(ask('fresh', reply('a')).body).toEqual({ question: 'fresh', history: [], summary: '' });
  });

  it('cuts the question to 1,000 characters and each history answer to 8,000', () => {
    ask('q1', reply('a'.repeat(9_000)));
    const request = ask(`  ${'x'.repeat(1_200)}  `, reply('a2'));
    expect(request.body.question).toHaveLength(1_000);
    expect(request.body.history[0].answer).toHaveLength(8_000);
  });

  it('keeps a question typed during the request when the code is rejected', () => {
    chat.send('first');
    chat.draft.set('second, half typed');
    http
      .expectOne('/api/answer')
      .flush({ code: 'access_denied', message: 'x' }, { status: 401, statusText: 'x' });
    expect(chat.draft()).toBe('second, half typed');
  });

  const notReplies: [string, unknown][] = [
    ['an HTML page', '<html>oops</html>'],
    ['null', null],
    ['no citations', { ...reply('a'), citations: undefined }],
    ['no summary', { ...reply('a'), summary: undefined }],
    ['no truncated flag', { ...reply('a'), truncated: undefined }],
    ['a truncated flag that is not true or false', { ...reply('a'), truncated: 'yes' }],
    // The backend always sends the field, as null when there is no suggestion.
    ['no suggestion field', { ...reply('a'), suggested_question: undefined }],
    ['a suggestion that is not text', { ...reply('a'), suggested_question: 5 }],
  ];
  for (const [name, body] of notReplies) {
    it(`treats a 200 with ${name} as the guide being unavailable`, () => {
      chat.send('q');
      http.expectOne('/api/answer').flush(body as object);
      expect(chat.turns()[0]).toMatchObject({ status: 'error', error: 'unavailable' });
    });
  }
});
