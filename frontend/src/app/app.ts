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
import { ChatService } from './chat/chat.service';
import { Composer } from './chat/composer';
import { TurnView } from './chat/turn';

@Component({
  selector: 'app-root',
  imports: [Composer, TurnView],
  templateUrl: './app.html',
  styleUrl: './app.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class App {
  protected readonly chat = inject(ChatService);
  protected readonly started = computed(() => this.chat.turns().length > 0);
  private readonly log = viewChild<ElementRef<HTMLElement>>('log');
  private readonly composer = viewChild.required(Composer);

  constructor() {
    const injector = inject(Injector);
    // Bring the newest turn's top into view, so a new answer is read from its start.
    effect(() => {
      this.chat.turns();
      afterNextRender(
        () => this.log()?.nativeElement.lastElementChild?.scrollIntoView?.({ block: 'start' }),
        { injector },
      );
    });
  }

  protected newChat(): void {
    this.chat.newChat();
    this.composer().focus();
  }
}
