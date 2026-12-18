import { MAX_QUESTION_CHARS } from '../api/answer-api';

/** Ending punctuation (and spaces around it) that " in <Province>" goes in front of. */
const ENDING = /[\s.?!…]+$/;

/** Lower case without accents, so "Québec" names Quebec, as the backend reads it. */
const fold = (text: string) => text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();

/**
 * The question narrowed to one province: "Where can I ski?" becomes "Where can I ski in Yukon?".
 * Returns the question unchanged when it already names the province, has no words, or would
 * get too long; the province filter sent with it narrows the search either way (ADR 0017).
 */
export function inProvince(question: string, province: string, max = MAX_QUESTION_CHARS): string {
  const base = question.replace(ENDING, '');
  if (!base || fold(base).includes(fold(province))) return question;
  const narrowed = `${base} in ${province}${question.slice(base.length).replace(/\s/g, '')}`;
  return narrowed.length > max ? question : narrowed;
}
