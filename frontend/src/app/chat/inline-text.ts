import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { Citation } from '../api/answer-api';
import { Inline } from './answer-parser';

/** Only Wikivoyage articles are linked, whatever a reply says. */
const SOURCE_URL = /^https:\/\/en\.wikivoyage\.org\//;

export function isWikivoyageUrl(url: string): boolean {
  return SOURCE_URL.test(url);
}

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

  /** Each part with its checked source: a cite links only when its URL is a Wikivoyage article. */
  protected readonly pieces = computed(() =>
    this.parts().map((part) => ({
      part,
      source: part.kind === 'cite' ? this.source(part.n) : null,
    })),
  );

  private source(n: number): Citation | null {
    const citation = this.citations()[n - 1];
    return citation && isWikivoyageUrl(citation.url) ? citation : null;
  }
}
