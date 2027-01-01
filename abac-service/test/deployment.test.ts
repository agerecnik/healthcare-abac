import assert from 'node:assert/strict';
import test from 'node:test';
import { readDeployment } from '../src/deployment.js';

const settings = {
  ABAC_PORT: '3100', ABAC_URL: 'https://auth.example/abac/',
  KEYCLOAK_PUBLIC_URL: 'https://login.example/id/', KEYCLOAK_INTERNAL_URL: 'http://identity:8081',
  KEYCLOAK_REALM: 'clinic', CLINICAL_CLIENTS: 'app,portal', CLINICAL_AUDIENCE: 'records',
  HAPI_URL: 'http://records:8081/', ORTHANC_URL: 'https://images.example',
  SAPL_URL: 'https://policy.example/check/'
};

test('deployment derives realm, reader and per-decision URLs independently of the listener', () => {
  const config = readDeployment(settings);
  assert.equal(config.port, 3100);
  assert.equal(config.issuer, 'https://login.example/id/realms/clinic');
  assert.equal(config.oidc, 'http://identity:8081/realms/clinic/protocol/openid-connect/');
  assert.equal(config.audience, 'records');
  assert.deepEqual(config.clinicalClients, ['app', 'portal']);
  assert.equal(config.sapl, 'https://policy.example/check');
  assert.equal(config.fhirReader, 'http://records:8081/attributes');
  assert.equal(config.dicomReader, 'https://images.example/attributes');
  assert.equal(config.attributeUrl('one'), 'https://auth.example/abac/attributes/one/');
  assert.equal(config.attributeUrl('two'), 'https://auth.example/abac/attributes/two/');
});

test('explicit issuer, callback base and full reader endpoints override derived URLs', () => {
  const config = readDeployment({
    ...settings, KEYCLOAK_ISSUER: 'https://issuer.example:443/realms/clinic/',
    ABAC_CALLBACK_URL: 'http://callback:3100', FHIR_READER_URL: 'https://private.example/facts/fhir',
    DICOM_READER_URL: 'http://[::1]:8100/facts/dicom/'
  });
  assert.equal(config.issuer, 'https://issuer.example:443/realms/clinic');
  assert.equal(config.attributeUrl('one'), 'http://callback:3100/attributes/one/');
  assert.equal(config.fhirReader, 'https://private.example/facts/fhir');
  assert.equal(config.dicomReader, 'http://[::1]:8100/facts/dicom');
});

test('invalid addresses fail at startup without disclosing their values', () => {
  for (const value of ['', 'relative', 'ftp://host', 'https:///bad', 'http://host:0', 'http://host:65536',
    'https://user:secret@host', 'http://host?key=secret', 'https://host/foo#secret', 'http://host/../foo',
    'https://host//foo', 'https://host/with space']) {
    assert.throws(() => readDeployment({ ...settings, ABAC_CALLBACK_URL: value }),
      { message: /^ABAC_CALLBACK_URL (?!.*secret)/ });
  }
});

test('missing settings, invalid ports and inconsistent identities name the offending setting', () => {
  for (const port of ['', '0', '-1', '65536', '3000.0', '1e3']) {
    assert.throws(() => readDeployment({ ...settings, ABAC_PORT: port }), /ABAC_PORT/);
  }
  for (const [name, value] of Object.entries({
    SAPL_URL: undefined, FHIR_READER_URL: '', KEYCLOAK_INTERNAL_URL: 'http://id/realms/clinic',
    KEYCLOAK_ISSUER: 'https://login.example/realms/other', KEYCLOAK_REALM: '../clinic',
    CLINICAL_CLIENTS: 'app,hapi-reader', CLINICAL_AUDIENCE: '', EXTRA_CLAIMS: 'name,,department'
  })) {
    assert.throws(() => readDeployment({ ...settings, [name]: value }), new RegExp(name));
  }
});
