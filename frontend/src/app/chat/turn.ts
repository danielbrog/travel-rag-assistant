import { DatePipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { parseAnswer } from './answer-parser';
import { InlineText, isWikivoyageUrl } from './inline-text';
import { Turn } from './chat.service';
import { ERROR_MESSAGES, canRetry } from './errors';

@Component({
  selector: 'app-turn',
  imports: [DatePipe, InlineText],
  templateUrl: './turn.html',
  styleUrl: './turn.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class TurnView {
  readonly turn = input.required<Turn>();
  readonly last = input(false);
  /** Try again was clicked; the page decides what to do (it calls ChatService.retry). */
  readonly retryClicked = output();
  /** The suggested question was clicked; the page sends it as the next question. */
  readonly suggestionClicked = output<string>();
  /** A province chip was clicked; the page asks the question again for that province. */
  readonly provinceClicked = output<string>();

  protected readonly blocks = computed(() => {
    const reply = this.turn().reply;
    return reply ? parseAnswer(reply.answer, reply.citations.length) : [];
  });
  protected readonly citations = computed(() => this.turn().reply?.citations ?? []);
  /** The sources list: only Wikivoyage URLs link, and a bad date is left out rather than shown. */
  protected readonly sources = computed(() =>
    this.citations().map((citation) => {
      const edited = new Date(citation.last_edited);
      return {
        citation,
        linked: isWikivoyageUrl(citation.url),
        edited: isNaN(edited.getTime()) ? null : edited,
      };
    }),
  );
  /** Only the latest answer offers its suggestion: older ones are stale (ADR 0016). */
  protected readonly suggestion = computed(() =>
    this.last() ? this.turn().reply?.suggested_question?.trim() || null : null,
  );
  /**
   * Province chips: only on the latest broad answer that spans two or more provinces, never on a
   * narrowed one, and not when there is a suggestion, which then is the only offer (ADR 0017).
   */
  protected readonly provinces = computed(() => {
    const turn = this.turn();
    if (!this.last() || turn.narrows || this.suggestion()) return [];
    const provinces = [...new Set(turn.reply?.provinces ?? [])];
    return provinces.length >= 2 ? provinces : [];
  });
  protected readonly truncated = computed(() => this.turn().reply?.truncated === true);
  protected readonly message = computed(() => {
    const error = this.turn().error;
    return error ? ERROR_MESSAGES[error] : '';
  });
  protected readonly retryable = computed(() => {
    const error = this.turn().error;
    return this.last() && !!error && canRetry(error);
  });
}
