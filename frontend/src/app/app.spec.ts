import { TestBed } from '@angular/core/testing';
import { App } from './app';

describe('App', () => {
  async function render(): Promise<HTMLElement> {
    await TestBed.configureTestingModule({ imports: [App] }).compileComponents();
    const fixture = TestBed.createComponent(App);
    await fixture.whenStable();
    return fixture.nativeElement as HTMLElement;
  }

  it('shows the title and what the guide does', async () => {
    const page = await render();
    expect(page.querySelector('h1')?.textContent).toBe("Brog's Travel Guide");
    expect(page.querySelector('.intro p')?.textContent).toContain('travelling in Canada');
  });

  it('says in the footer where questions go and that they are not stored', async () => {
    const footer = (await render()).querySelector('footer')?.textContent ?? '';
    expect(footer).toContain("Anthropic's Claude API");
    expect(footer).toContain("aren't stored by this app");
    expect(footer).toContain('No analytics, no tracking cookies');
  });

  it('credits Wikivoyage with links to the site and the CC BY-SA licence', async () => {
    const links = Array.from((await render()).querySelectorAll('footer a'));
    const hrefs = links.map((a) => a.getAttribute('href'));
    expect(hrefs).toContain('https://en.wikivoyage.org/');
    expect(hrefs).toContain('https://creativecommons.org/licenses/by-sa/4.0/');
    for (const a of links) {
      expect(a.getAttribute('rel')).toBe('noopener noreferrer');
    }
  });
});
