import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { parseAnswer } from './answer-parser';
import { InlineText } from './inline-text';
import { Turn } from './chat.service';
import { ERROR_MESSAGES, canRetry } from './errors';

@Component({
  selector: 'app-turn',
  imports: [InlineText],
  templateUrl: './turn.html',
  styleUrl: './turn.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class TurnView {
  readonly turn = input.required<Turn>();
  readonly last = input(false);
  /** Try again was clicked; the page decides what to do (it calls ChatService.retry). */
  readonly retryClicked = output();

  protected readonly blocks = computed(() => {
    const reply = this.turn().reply;
    return reply ? parseAnswer(reply.answer, reply.citations.length) : [];
  });
  protected readonly citations = computed(() => this.turn().reply?.citations ?? []);
  protected readonly message = computed(() => {
    const error = this.turn().error;
    return error ? ERROR_MESSAGES[error] : '';
  });
  protected readonly retryable = computed(() => {
    const error = this.turn().error;
    return this.last() && !!error && canRetry(error);
  });
}
