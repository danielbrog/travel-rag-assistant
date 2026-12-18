import { Injectable, computed, inject, signal } from '@angular/core';
import { Subscription } from 'rxjs';
import {
  AnswerApi,
  AnswerReply,
  AnswerRequest,
  MAX_HISTORY,
  MAX_HISTORY_ANSWER_CHARS,
  MAX_QUESTION_CHARS,
} from '../api/answer-api';
import { ErrorKind, classifyError } from './errors';

export interface Turn {
  id: number;
  question: string;
  status: 'pending' | 'done' | 'error';
  reply?: AnswerReply;
  error?: ErrorKind;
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

  // Sent back exactly as the last reply returned them; never shown (ADR 0016).
  private summary = '';
  private suggestion: string | null = null;
  private nextId = 1;
  private inFlight?: Subscription;

  setAccessCode(raw: string): boolean {
    const code = raw.trim();
    const ok = ACCESS_CODE.test(code);
    this.accessCode.set(ok ? code : null);
    this.codeRejected.set(!ok);
    return ok;
  }

  send(text: string): void {
    const question = text.trim().slice(0, MAX_QUESTION_CHARS);
    const code = this.accessCode();
    if (!question || !code || this.pending()) return;

    const request = this.request(question);
    const id = this.nextId++;
    this.turns.update((turns) => [...turns, { id, question, status: 'pending' }]);
    this.inFlight = this.api.ask(request, code).subscribe({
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
    if (last?.status !== 'error') return;
    this.turns.update((turns) => turns.slice(0, -1));
    this.send(last.question);
  }

  newChat(): void {
    this.inFlight?.unsubscribe();
    this.turns.set([]);
    this.draft.set('');
    this.summary = '';
    this.suggestion = null;
  }

  private request(question: string): AnswerRequest {
    const history = this.turns()
      .flatMap((t) =>
        t.status === 'done' && t.reply ? [{ question: t.question, answer: t.reply.answer }] : [],
      )
      .slice(-MAX_HISTORY)
      .map((x) => ({ ...x, answer: x.answer.slice(0, MAX_HISTORY_ANSWER_CHARS) }));
    const request: AnswerRequest = { question, history, summary: this.summary };
    // A clicked suggestion is the question itself: echoing it too would make the backend run a
    // duplicate "suggestion + question" search (ADR 0016).
    if (this.suggestion && this.suggestion.trim() !== question) {
      request.suggested_question = this.suggestion;
    }
    return request;
  }

  private fail(id: number, question: string, kind: ErrorKind): void {
    if (kind === 'access') {
      // Back to the code field, with the question kept for after (unless they've typed another).
      this.turns.update((turns) => turns.filter((t) => t.id !== id));
      this.accessCode.set(null);
      this.codeRejected.set(true);
      if (!this.draft().trim()) this.draft.set(question);
      return;
    }
    this.update(id, { status: 'error', error: kind });
  }

  private update(id: number, change: Partial<Turn>): void {
    this.turns.update((turns) => turns.map((t) => (t.id === id ? { ...t, ...change } : t)));
  }
}
