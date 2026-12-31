import assert from 'node:assert/strict';
import test from 'node:test';
import { inspect } from 'node:util';
import { ServiceUnavailableException, UnauthorizedException } from '@nestjs/common';
import type { Lookups } from '../src/attributes.js';
import { LookupScopes } from '../src/lookup-scopes.js';

// Only object identity matters here. No clinical reader is needed.
const create = () => ({} as Lookups);

test('only the same server and caller can reuse lookups on a single page', () => {
  const scopes = new LookupScopes();
  const token = 'Bearer synthetic-token';
  const first = scopes.forRequest('hapi', token, 'page', create);
  assert.equal(scopes.forRequest('hapi', token, 'page', create), first);
  assert.notEqual(scopes.forRequest('hapi', token, 'next', create), first);
  assert.throws(() => scopes.forRequest('hapi', 'Bearer another', 'page', create), UnauthorizedException);
  assert.throws(() => scopes.forRequest('orthanc', token, 'page', create), UnauthorizedException);
  assert.doesNotMatch(inspect(scopes, { depth: null }), /synthetic-token/);
});

test('a full cache preserves active budgets and leaves unscoped requests independent', () => {
  const scopes = new LookupScopes();
  const get = (scope?: string) => scopes.forRequest('hapi', 'caller', scope, create);
  const first = get('0');
  for (let i = 1; i < 500; i++) {
    get(String(i));
  }
  assert.throws(() => get('overflow'), ServiceUnavailableException);
  assert.equal(get('0'), first);
  assert.notEqual(get(), get());
});

test('scopes expire 30 seconds after creation even when reused', t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const scopes = new LookupScopes();
  const get = (scope: string) => scopes.forRequest('orthanc', 'caller', scope, create);
  const first = get('0');
  t.mock.timers.tick(29_999);
  assert.equal(get('0'), first);
  const later = get('1');
  t.mock.timers.tick(1);
  assert.notEqual(get('0'), first);
  assert.equal(get('1'), later);
});
