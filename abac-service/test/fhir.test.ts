import test from 'node:test';
import assert from 'node:assert/strict';
import { current, localReference, affiliations, isCareTeamMember } from '../src/fhir.js';

const patient = 'Patient/a';
const practitioner = 'Practitioner/example';

test('a foreign or versioned reference does not identify a local patient', () => {
  for (const reference of ['https://foreign/Patient/a', '#a', 'Patient/a/_history/1', 'Person/a']) {
    assert.equal(localReference({ reference }, 'Patient'), null);
  }
  assert.equal(localReference({ reference: patient }, 'Patient'), patient);
});

test('both period boundaries are inclusive and invalid dates cannot qualify', () => {
  const instant = '2025-01-01T10:00:00Z';
  assert.ok(current({ start: instant, end: instant }, Date.parse(instant)));
  assert.equal(current({ end: 'invalid' }), false);
  assert.equal(current({ start: '2099-01-01' }), false);
});

test('FHIR end includes the whole specified day, month or year in UTC', () => {
  const last = Date.parse('2024-02-29T23:59:59.999Z');
  for (const end of ['2024-02-29', '2024-02', '2024']) {
    assert.ok(current({ end }, last));
  }
  assert.equal(current({ end: '2024-02' }, last + 1), false);
  assert.equal(current({ end: '2024' }, Date.parse('2025-01-01')), false);
  assert.ok(current({ start: '2024-03-01T00:30:00+01:00' }, last));
  assert.equal(current({ end: '2024-03-01T00:30:00+01:00' }, last), false);
  assert.equal(current({ start: '2024-02-31' }, last + 864000000), false);
});

test('a participant and subject on different teams cannot be combined', () => {
  const team = { status: 'active', subject: { reference: patient } };
  const participant = [{ member: { reference: practitioner } }];
  assert.equal(isCareTeamMember([team, { status: 'active', participant }], patient, practitioner), false);
  assert.equal(isCareTeamMember([{ ...team, participant }], patient, practitioner), true);
});

test('each organization keeps its own complete codings', () => {
  const role = { active: true, practitioner: { reference: practitioner } };
  const coding = { system: 'urn:examples', code: 'example' };
  const roles = [
    { ...role, organization: { reference: 'Organization/a' }, code: [{ coding: [coding] }] },
    { ...role, organization: { reference: 'Organization/b' }, code: [{ coding: [{ system: 'x' }, { code: 'y' }] }] }
  ];
  assert.deepEqual(affiliations(roles, practitioner), [
    { organization: 'Organization/a', codes: [coding] }, { organization: 'Organization/b', codes: [] }
  ]);
});
