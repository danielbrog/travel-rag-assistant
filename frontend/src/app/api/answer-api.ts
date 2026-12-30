import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable, map } from 'rxjs';

/** The POST /api/answer contract (ADR 0015, 0016). */
export interface Exchange {
  question: string;
  answer: string;
}

export interface AnswerRequest {
  question: string;
  history: Exchange[]; // up to the last 3, oldest first
  summary: string; // exactly as the last reply returned it
  province?: string; // only when the visitor narrows with a chip
  suggested_question?: string; // the last reply's suggestion, sent back once
}

export interface Citation {
  n: number;
  article: string;
  section: string | null;
  url: string;
  last_edited: string;
  kind: 'text' | 'listing';
  listing_name: string | null;
  quote: string;
}

export interface AnswerReply {
  answer: string; // [n] markers point at citations[n - 1]
  citations: Citation[];
  provinces: string[];
  truncated: boolean;
  summary: string; // send back with the next question; never shown
  suggested_question: string | null;
}

export const MAX_QUESTION_CHARS = 1000;
export const MAX_HISTORY = 3;
export const MAX_HISTORY_ANSWER_CHARS = 8000;
/** Just under API Gateway's 30-second limit, so the browser gives up first. */
export const ANSWER_TIMEOUT_MS = 28_000;
/** How long a question waits for the code check before it is sent anyway. */
export const WARMDB_MAX_WAIT_MS = 20_000;
/** After this long waiting for the code check, the question says the guide is waking. */
export const WAKING_AFTER_MS = 2_000;

@Injectable({ providedIn: 'root' })
export class AnswerApi {
  private readonly http = inject(HttpClient);

  ask(request: AnswerRequest, accessCode: string): Observable<AnswerReply> {
    return this.http
      .post<unknown>('/api/answer', request, {
        headers: { 'X-Access-Code': accessCode },
        timeout: ANSWER_TIMEOUT_MS,
      })
      .pipe(
        map((body) => {
          // A 200 that isn't our JSON (a proxy's HTML page, say) counts as the guide being down.
          if (!isReply(body)) {
            throw new HttpErrorResponse({ status: 200, statusText: 'Unexpected reply' });
          }
          return body;
        }),
      );
  }

  /**
   * Checks the access code and wakes the guide (POST /api/warmdb, ADR 0017). Emits once on a
   * 200, whatever its body; a failure carries the reply's status and code, as ask's does.
   */
  warm(accessCode: string): Observable<void> {
    return this.http
      .post('/api/warmdb', null, {
        headers: { 'X-Access-Code': accessCode },
        timeout: ANSWER_TIMEOUT_MS,
      })
      .pipe(map(() => undefined));
  }
}

function isReply(body: unknown): body is AnswerReply {
  const b = body as Partial<AnswerReply> | null;
  return (
    typeof b === 'object' &&
    b !== null &&
    typeof b.answer === 'string' &&
    Array.isArray(b.citations) &&
    Array.isArray(b.provinces) &&
    typeof b.truncated === 'boolean' &&
    typeof b.summary === 'string' &&
    (b.suggested_question === null || typeof b.suggested_question === 'string')
  );
}
