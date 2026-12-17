import { HttpErrorResponse } from '@angular/common/http';
import { ErrorKind, canRetry, classifyError } from './errors';

const http = (status: number, error: unknown = null) => new HttpErrorResponse({ status, error });

describe('classifyError', () => {
  const cases: [string, unknown, ErrorKind][] = [
    ['401 access_denied', http(401, { code: 'access_denied', message: 'x' }), 'access'],
    ['429 daily_limit', http(429, { code: 'daily_limit', message: 'x' }), 'dailyLimit'],
    ['429 with no code (gateway throttle)', http(429, { message: 'Too Many Requests' }), 'busy'],
    ['502 with an HTML page', http(502, '<html>Bad gateway</html>'), 'busy'],
    ['504 with no body', http(504), 'busy'],
    ['503 not_ready', http(503, { code: 'not_ready', message: 'x' }), 'unavailable'],
    ['500 server_error', http(500, { code: 'server_error', message: 'x' }), 'unavailable'],
    ['422 invalid_request', http(422, { code: 'invalid_request', message: 'x' }), 'invalid'],
    ['a 200 that is not our reply', http(200), 'unavailable'],
    ['offline (status 0)', http(0, new ProgressEvent('error')), 'offline'],
    ['timeout', http(0, new DOMException('signal timed out', 'TimeoutError')), 'timeout'],
    ['not an HTTP error', new Error('boom'), 'unavailable'],
  ];

  for (const [name, err, kind] of cases) {
    it(`maps ${name} to ${kind}`, () => {
      expect(classifyError(err)).toBe(kind);
    });
  }

  it('offers a retry except for the daily limit, a wrong code and a rejected request', () => {
    expect(canRetry('dailyLimit')).toBe(false);
    expect(canRetry('access')).toBe(false);
    expect(canRetry('invalid')).toBe(false);
    expect(canRetry('busy')).toBe(true);
    expect(canRetry('timeout')).toBe(true);
  });
});
