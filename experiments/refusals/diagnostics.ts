import { HttpException } from '@nestjs/common';
import { AsyncLocalStorage } from 'node:async_hooks';
import { appendFileSync } from 'node:fs';

type Summary = Record<string, string | number | boolean>;
const requests = new AsyncLocalStorage<Summary>();

export function traceId() {
  return requests.getStore()?.trace as string | undefined;
}

export function traceHeaders(): Record<string, string> {
  const trace = traceId();
  return trace ? { 'X-Trace': trace } : {};
}

export function mark(fields: Summary) {
  const summary = requests.getStore();
  if (summary) Object.assign(summary, fields);
}

// Keep the original short-circuit evaluation. A true flag means at least one
// candidate reached and passed this condition. Absent flags were never evaluated.
export function check(field: string, value: boolean) {
  const summary = requests.getStore();
  if (summary) summary[field] ||= value;
  return value;
}

export async function traced<T>(trace: string | undefined, kind: string, run: () => Promise<T>) {
  if (typeof trace !== 'string' || !/^[0-9a-f]{16}$/.test(trace)) return run();
  const start = performance.now();
  const summary: Summary = { trace, kind, status: 200 };
  return requests.run(summary, async () => {
    try {
      const result = await run();
      if (kind === 'careTeam') summary.careTeam = result === true;
      if (kind === 'affiliations' && Array.isArray(result)) summary.affiliations = result.length;
      delete summary.error;
      return result;
    } catch (error) {
      if (error instanceof Error && error.name === 'TimeoutError') summary.timeout = true;
      summary.status = error instanceof HttpException ? error.getStatus() : 500;
      summary.error ??= kind;
      throw error;
    } finally {
      summary.ms = Math.round(performance.now() - start);
      appendFileSync('/faults/abac.jsonl', JSON.stringify(summary) + '\n');
    }
  });
}
