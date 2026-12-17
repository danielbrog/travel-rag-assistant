import { HttpErrorResponse } from '@angular/common/http';

/** What went wrong, in the visitor's terms. The server's own message is never shown. */
export type ErrorKind =
  'access' | 'dailyLimit' | 'busy' | 'unavailable' | 'invalid' | 'timeout' | 'offline';

export const ERROR_MESSAGES: Record<ErrorKind, string> = {
  access: "That access code didn't work. Check it and try again.",
  dailyLimit: "Today's question limit has been reached. It resets at midnight UTC.",
  busy: 'The guide has been used a lot recently. Try again soon.',
  unavailable: "The guide isn't available right now. Try again in a moment.",
  invalid: "That question couldn't be sent. Try rewording it.",
  timeout: 'The answer took too long. Try again.',
  offline: "Couldn't reach the guide. Check your connection and try again.",
};

/**
 * Retrying is always the visitor's choice: each try may use one of the day's questions. Not
 * offered when the same request can't succeed: the daily limit, a wrong code (the code field
 * comes back instead) and a rejected request (a retry would send it unchanged).
 */
export function canRetry(kind: ErrorKind): boolean {
  return kind !== 'dailyLimit' && kind !== 'access' && kind !== 'invalid';
}

export function classifyError(err: unknown): ErrorKind {
  if (!(err instanceof HttpErrorResponse)) {
    return 'unavailable';
  }
  if (err.error instanceof DOMException && err.error.name === 'TimeoutError') {
    return 'timeout';
  }
  const body = err.error as { code?: unknown } | null;
  const code = typeof body?.code === 'string' ? body.code : undefined;
  if (err.status === 0) return 'offline';
  if (err.status === 401) return 'access';
  if (err.status === 422) return 'invalid';
  // Our backend always sends a code; a 429 or 5xx without one is API Gateway's throttle.
  if (err.status === 429) return code === 'daily_limit' ? 'dailyLimit' : 'busy';
  if (err.status >= 500 && !code) return 'busy';
  return 'unavailable';
}
