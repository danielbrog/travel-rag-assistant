import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { Citation } from '../api/answer-api';
import { Inline } from './answer-parser';

/** Only Wikivoyage articles are linked, whatever a reply says. */
const SOURCE_URL = /^https:\/\/en\.wikivoyage\.org\//;

/** One line of an answer: text, bold text and [n] links, set with textContent only (ADR 0017). */
@Component({
  selector: 'app-inline-text',
  templateUrl: './inline-text.html',
  styleUrl: './inline-text.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class InlineText {
  readonly parts = input.required<Inline[]>();
  readonly citations = input.required<Citation[]>();

  protected source(n: number): Citation | null {
    const citation = this.citations()[n - 1];
    return citation && SOURCE_URL.test(citation.url) ? citation : null;
  }
}
