import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  effect,
  inject,
  viewChild,
} from '@angular/core';
import { MAX_QUESTION_CHARS } from '../api/answer-api';
import { ChatService } from './chat.service';
import { ERROR_MESSAGES } from './errors';

/** The question box, and the access code field under it until a code is accepted. */
@Component({
  selector: 'app-composer',
  templateUrl: './composer.html',
  styleUrl: './composer.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Composer {
  protected readonly chat = inject(ChatService);
  private readonly injector = inject(Injector);
  private readonly box = viewChild<ElementRef<HTMLTextAreaElement>>('box');
  private readonly codeInput = viewChild<ElementRef<HTMLInputElement>>('codeInput');

  protected readonly accessMessage = ERROR_MESSAGES.access;
  protected readonly limitMessage = ERROR_MESSAGES.dailyLimit;

  protected readonly maxLength = MAX_QUESTION_CHARS;
  protected readonly canSend = computed(
    () => !!this.chat.accessCode() && !this.chat.pending() && this.chat.draft().trim() !== '',
  );

  constructor() {
    // After a wrong code, take the visitor straight back to the code field, unless they are
    // typing a question (the box then stays open).
    effect(() => {
      if (this.chat.codeRejected() && !this.chat.accessCode() && !this.chat.keepBoxOpen()) {
        this.focus();
      }
    });
  }

  /** Focuses the question box, or the code field while there is no code, once it has rendered. */
  focus(): void {
    afterNextRender(
      () => (this.chat.accessCode() ? this.box() : this.codeInput())?.nativeElement.focus(),
      { injector: this.injector },
    );
  }

  protected send(event?: Event): void {
    event?.preventDefault();
    if (!this.canSend()) return;
    this.chat.send(this.chat.draft());
    this.chat.draft.set('');
    // Clear the box itself too: the binding can skip a write when the draft looks unchanged.
    const box = this.box()?.nativeElement;
    if (box) box.value = '';
  }

  /** Enter sends. `keydown.enter` skips Shift+Enter (a new line); an IME confirmation is ignored. */
  protected onEnter(event: Event): void {
    if ((event as KeyboardEvent).isComposing) return;
    this.send(event);
  }

  protected submitCode(event: Event, code: string): void {
    event.preventDefault();
    if (this.chat.setAccessCode(code)) this.focus();
  }
}
