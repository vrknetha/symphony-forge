import { describe, expect, it } from 'vitest';
import { formatDateTime, formatMoney } from './index';

// Audit: these pure-logic cases own time zones, precision, currency digits and invalid input.
// Float conversion loses large-value precision; fixed digits break JPY and KWD.
// Init/sync owns delivery; these cases exercise the real helper without a test seam.
describe('format helpers', () => {
  it('shows one instant in each person’s time zone', () => {
    expect(formatDateTime('2026-10-24T20:30:00.000Z', 'Asia/Kolkata')).toBe('2026-10-25 02:00');
    expect(formatDateTime('2026-10-24T20:30:00.000Z', 'America/New_York')).toBe('2026-10-24 16:30');
  });

  it("formats exact decimal money with each currency's own fraction digits", () => {
    for (const [amount, currency, expected] of [
      ['1234.5600', 'USD', 'USD\u00A01,234.56'],
      ['-0.0500', 'USD', 'USD\u00A0-0.05'],
      ['1234', 'JPY', 'JPY\u00A01,234'],
      ['12345678901234.5650', 'USD', 'USD\u00A012,345,678,901,234.57'],
      ['1.2345', 'KWD', 'KWD\u00A01.235'],
    ]) {
      expect(formatMoney(amount, currency)).toBe(expected);
    }
  });

  it('refuses malformed money and currency codes', () => {
    for (const [amount, currency] of [
      ['1.5', 'usd'], ['1,5', 'USD'], ['', 'USD'], ['1e3', 'USD'],
      [' 1', 'USD'], ['1.', 'USD'], ['1', 'US'], ['1', 'USDD'],
    ]) {
      expect(() => formatMoney(amount, currency)).toThrow(RangeError);
    }
  });
});
