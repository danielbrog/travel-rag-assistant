import { inProvince } from './narrow-question';

describe('inProvince', () => {
  const cases: [string, string][] = [
    ['Where can I see Northern Lights?', 'Where can I see Northern Lights in Yukon?'],
    ['Best hikes', 'Best hikes in Yukon'],
    ['Any hot springs?!', 'Any hot springs in Yukon?!'],
    ['Where can I ski ? ', 'Where can I ski in Yukon?'],
    ['Things to do...', 'Things to do in Yukon...'],
    ['Is <b>this</b> safe?', 'Is <b>this</b> safe in Yukon?'],
  ];
  for (const [question, narrowed] of cases) {
    it(`narrows "${question}"`, () => {
      expect(inProvince(question, 'Yukon')).toBe(narrowed);
    });
  }

  it('leaves a question that already names the province, in any case', () => {
    expect(inProvince('Hikes in the yukon?', 'Yukon')).toBe('Hikes in the yukon?');
    expect(inProvince('Hikes in Québec?', 'Quebec')).toBe('Hikes in Québec?');
  });

  it('leaves a question with no words', () => {
    expect(inProvince('?!', 'Yukon')).toBe('?!');
  });

  it('leaves a question that would get too long, so the filter alone narrows it', () => {
    const question = 'a'.repeat(95) + '?';
    const narrowed = 'a'.repeat(95) + ' in Yukon?'; // 105 characters
    expect(inProvince(question, 'Yukon', 104)).toBe(question);
    expect(inProvince(question, 'Yukon', 105)).toBe(narrowed);
  });
});
