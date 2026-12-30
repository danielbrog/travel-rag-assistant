import { Injectable, computed, inject, signal } from '@angular/core';
import {
  Observable,
  Subject,
  Subscription,
  ignoreElements,
  merge,
  race,
  switchMap,
  take,
  tap,
  timer,
} from 'rxjs';
import {
  AnswerApi,
  AnswerReply,
  AnswerRequest,
  MAX_HISTORY,
  MAX_HISTORY_ANSWER_CHARS,
  MAX_QUESTION_CHARS,
  WAKING_AFTER_MS,
  WARMDB_MAX_WAIT_MS,
} from '../api/answer-api';
import { ErrorKind, classifyError } from './errors';
import { inProvince } from './narrow-question';

export interface Turn {
  id: number;
  question: string;
  status: 'pending' | 'done' | 'error';
  reply?: AnswerReply;
  error?: ErrorKind;
  /** Set on a turn asked through a province chip: the province, and the broad turn it replaces. */
  narrows?: Narrows;
  /** The question has waited a while for the code check, so the guide is likely waking. */
  waking?: boolean;
}

export interface Narrows {
  province: string;
  from: number;
}

/** Printable ASCII only: anything else can't go in an HTTP header. */
const ACCESS_CODE = /^[\x20-\x7e]{1,200}$/;

/**
 * The conversation, held in memory only: a reload or "New chat" forgets it, and nothing is
 * stored or logged (ADR 0009). The access code is kept the same way.
 */
@Injectable({ providedIn: 'root' })
export class ChatService {
  private readonly api = inject(AnswerApi);

  readonly turns = signal<Turn[]>([]);
  readonly draft = signal('');
  readonly accessCode = signal<string | null>(null);
  readonly codeRejected = signal(false);
  readonly pending = computed(() => this.turns().some((t) => t.status === 'pending'));
  /** The code check (POST /api/warmdb) after Continue is still running. */
  readonly checking = signal(false);
  /** The code check found today's question limit reached, with no question waiting. */
  readonly limitReached = signal(false);
  /**
   * The code check rejected the code while the visitor was typing: the question box stays usable
   * and keeps the focus, so a late reply never moves the cursor (ADR 0017).
   */
  readonly keepBoxOpen = signal(false);

  // Sent back exactly as the last reply returned them; never shown (ADR 0016).
  private summary = '';
  private suggestion: string | null = null;
  private nextId = 1;
  private inFlight?: Subscription;
  private check?: Subscription;
  private readonly checked = new Subject<void>();
  /** The pending question is waiting for the code check, not yet sent. */
  private held?: { id: number; question: string };
  /** The box's text at Continue: only a change since then counts as typing. */
  private draftAtCheck = '';

  setAccessCode(raw: string): boolean {
    const code = raw.trim();
    const ok = ACCESS_CODE.test(code);
    this.accessCode.set(ok ? code : null);
    this.codeRejected.set(!ok);
    this.keepBoxOpen.set(false);
    if (ok) this.checkCode(code);
    return ok;
  }

  send(text: string, narrows?: Narrows): void {
    const question = text.trim().slice(0, MAX_QUESTION_CHARS);
    const code = this.accessCode();
    if (!question || !code || this.pending()) return;

    const request = this.request(question, narrows);
    const id = this.nextId++;
    const turn: Turn = { id, question, status: 'pending', ...(narrows && { narrows }) };
    this.turns.update((turns) => [...turns, turn]);
    this.limitReached.set(false);
    let ask: Observable<AnswerReply> = this.api.ask(request, code);
    if (this.checking()) {
      // Wait for the code check, at most 20 s, so the question goes to a guide already awake.
      this.held = { id, question };
      const waking = timer(WAKING_AFTER_MS).pipe(
        tap(() => this.update(id, { waking: true })),
        ignoreElements(),
      );
      ask = merge(waking, race(this.checked, timer(WARMDB_MAX_WAIT_MS))).pipe(
        take(1),
        // Once the question goes, it gets its own answer: a late reply from the check is dropped.
        tap(() => {
          this.held = undefined;
          this.check?.unsubscribe();
          this.checking.set(false);
          this.update(id, { waking: false });
        }),
        switchMap(() => this.api.ask(request, code)),
      );
    }
    this.inFlight = ask.subscribe({
      next: (reply) => {
        this.summary = reply.summary;
        this.suggestion = reply.suggested_question;
        this.update(id, { status: 'done', reply });
      },
      // A failed question keeps the summary and suggestion, so a retry sends the same context.
      error: (err: unknown) => this.fail(id, question, classifyError(err)),
    });
  }

  /** Asks the last question again, after an error the visitor can retry. */
  retry(): void {
    const last = this.turns().at(-1);
    // Without a code, send would drop the question after it was taken off the screen.
    if (last?.status !== 'error' || !this.accessCode()) return;
    this.turns.update((turns) => turns.slice(0, -1));
    this.send(last.question, last.narrows);
  }

  /**
   * A province chip: asks the latest broad question again for one province (ADR 0017). The broad
   * turn stays on screen but leaves the history; the filter applies to this question only.
   */
  narrow(province: string): void {
    const last = this.turns().at(-1);
    if (last?.status !== 'done' || last.narrows || !last.reply?.provinces.includes(province)) {
      return;
    }
    this.send(inProvince(last.question, province), { province, from: last.id });
  }

  newChat(): void {
    // A held question goes too; the code check keeps running.
    this.inFlight?.unsubscribe();
    this.held = undefined;
    this.keepBoxOpen.set(false);
    this.turns.set([]);
    this.draft.set('');
    this.summary = '';
    this.suggestion = null;
  }

  private request(question: string, narrows?: Narrows): AnswerRequest {
    // Broad turns replaced by a chip turn that answered from sources (not one that failed, or
    // found nothing in that province), plus the one this request replaces.
    const replaced = new Set(
      this.turns().flatMap((t) => (t.narrows && t.reply?.citations.length ? [t.narrows.from] : [])),
    );
    if (narrows) replaced.add(narrows.from);
    const history = this.turns()
      .flatMap((t) =>
        t.status === 'done' && t.reply && !replaced.has(t.id)
          ? [{ question: t.question, answer: t.reply.answer }]
          : [],
      )
      .slice(-MAX_HISTORY)
      .map((x) => ({ ...x, answer: x.answer.slice(0, MAX_HISTORY_ANSWER_CHARS) }));
    const request: AnswerRequest = { question, history, summary: this.summary };
    if (narrows) request.province = narrows.province;
    // A clicked suggestion is the question itself: echoing it too would make the backend run a
    // duplicate "suggestion + question" search (ADR 0016).
    if (this.suggestion && this.suggestion.trim() !== question) {
      request.suggested_question = this.suggestion;
    }
    return request;
  }

  /**
   * One check per Continue: a 200 lets a held question go; a 401 brings the code field back;
   * a full daily cap shows the limit; any other reply is ignored, and the question decides.
   */
  private checkCode(code: string): void {
    this.check?.unsubscribe();
    this.checking.set(true);
    this.draftAtCheck = this.draft();
    this.check = this.api.warm(code).subscribe({
      next: () => this.settle(),
      error: (err: unknown) => {
        const kind = classifyError(err);
        if (kind === 'access') this.rejectChecked();
        else if (kind === 'dailyLimit') this.limitChecked();
        else this.settle();
      },
    });
  }

  private settle(): void {
    this.checking.set(false);
    this.checked.next();
  }

  private rejectChecked(): void {
    this.checking.set(false);
    const draft = this.draft();
    this.keepBoxOpen.set(draft.trim() !== '' && draft !== this.draftAtCheck);
    this.accessCode.set(null);
    this.codeRejected.set(true);
    if (this.held) {
      // The held question goes back into the box, in place of anything typed since.
      const { id, question } = this.held;
      this.dropHeld();
      this.turns.update((turns) => turns.filter((t) => t.id !== id));
      this.draft.set(question);
    }
  }

  private limitChecked(): void {
    this.checking.set(false);
    if (this.held) {
      // Sending it now could only bring the same answer.
      const { id } = this.held;
      this.dropHeld();
      this.update(id, { status: 'error', error: 'dailyLimit' });
      return;
    }
    this.limitReached.set(true);
  }

  private dropHeld(): void {
    this.inFlight?.unsubscribe();
    this.held = undefined;
  }

  private fail(id: number, question: string, kind: ErrorKind): void {
    if (kind === 'access') {
      // Back to the code field, with the question kept for after (unless they've typed another).
      this.turns.update((turns) => turns.filter((t) => t.id !== id));
      this.accessCode.set(null);
      this.codeRejected.set(true);
      this.keepBoxOpen.set(false);
      if (!this.draft().trim()) this.draft.set(question);
      return;
    }
    this.update(id, { status: 'error', error: kind });
  }

  private update(id: number, change: Partial<Turn>): void {
    this.turns.update((turns) => turns.map((t) => (t.id === id ? { ...t, ...change } : t)));
  }
}
