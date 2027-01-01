import { URL } from 'node:url';

const validId = /^[A-Za-z0-9][A-Za-z0-9._-]*$/;
const httpUrl = /^https?:\/\/(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:]+\])(?::[0-9]+)?(?:\/[\w.~-]+)*\/?$/;

// Compose supplies the service addresses. Derive routes here, once at startup.
export function readDeployment(env: NodeJS.ProcessEnv) {
  function url(name: string, fallback?: string) {
    const value = env[name] ?? fallback;
    if (value === undefined) {
      throw new Error(name + ' is required');
    }
    const address = URL.parse(value);
    // Reject inputs the URL parser would silently repair, including dot segments.
    if (!address || address.port === '0' || !httpUrl.test(value) || /\/\.\.?(\/|$)/.test(value)) {
      throw new Error(name + ' must be an HTTP(S) URL without credentials, query or fragment');
    }
    return value.replace(/\/$/, '');
  }

  function identifier(name: string) {
    const value = env[name];
    if (!value || !validId.test(value)) {
      throw new Error(name + ' must be a valid identifier');
    }
    return value;
  }

  const port = env.ABAC_PORT;
  if (!port || !/^[1-9]\d{0,4}$/.test(port) || Number(port) > 65535) {
    throw new Error('ABAC_PORT must be a port number between 1 and 65535');
  }
  const realm = '/realms/' + identifier('KEYCLOAK_REALM');
  function realmUrl(name: string) {
    const base = url(name);
    if (new URL(base).pathname.split('/').includes('realms')) {
      throw new Error(name + ' must be the Keycloak server base without /realms');
    }
    return base + realm;
  }
  const issuer = url('KEYCLOAK_ISSUER', realmUrl('KEYCLOAK_PUBLIC_URL'));
  if (!issuer.endsWith(realm)) {
    throw new Error('KEYCLOAK_ISSUER must end with /realms/ followed by KEYCLOAK_REALM');
  }
  const clinicalClients = (env.CLINICAL_CLIENTS ?? '').split(',');
  if (clinicalClients.some(id => !validId.test(id) || id === 'hapi-reader' || id === 'orthanc-reader')) {
    throw new Error('CLINICAL_CLIENTS must list clinical client IDs separated by commas');
  }
  const extraClaims = env.EXTRA_CLAIMS?.split(',') ?? [];
  if (extraClaims.some(name => !name || /\s/.test(name))) {
    throw new Error('EXTRA_CLAIMS must list claim names separated by commas');
  }
  const callback = url('ABAC_CALLBACK_URL', url('ABAC_URL'));
  return {
    port: Number(port), issuer, clinicalClients, extraClaims,
    audience: identifier('CLINICAL_AUDIENCE'),
    oidc: realmUrl('KEYCLOAK_INTERNAL_URL') + '/protocol/openid-connect/',
    sapl: url('SAPL_URL'),
    fhirReader: url('FHIR_READER_URL', url('HAPI_URL') + '/attributes'),
    dicomReader: url('DICOM_READER_URL', url('ORTHANC_URL') + '/attributes'),
    attributeUrl: (id: string) => callback + '/attributes/' + id + '/'
  };
}
