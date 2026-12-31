import { createRemoteJWKSet, jwtVerify } from 'jose';
import { UnauthorizedException } from '@nestjs/common';
import { config, keys, Server, Subject } from './config.js';
import { postForJson } from './http.js';

const oidc = 'http://keycloak:8080/realms/healthcare/protocol/openid-connect/';
const issuer = `http://localhost:${process.env.KEYCLOAK_PORT ?? '8180'}/realms/healthcare`;
const clinicalClients = (process.env.CLINICAL_CLIENTS ?? 'clinical').split(',');
const signingKeys = createRemoteJWKSet(new URL(oidc + 'certs'), { timeoutDuration: 2500 });

export async function authenticate(header: string, reader?: Server): Promise<Subject> {
  try {
    if (!/^Bearer [\w.-]+$/.test(header)) {
      throw new Error();
    }
    const { payload } = await jwtVerify(header.slice(7), signingKeys, {
      issuer, audience: reader ? reader + '-reader' : 'healthcare',
      algorithms: ['RS256'], requiredClaims: ['sub', 'iat', 'exp'], maxTokenAge: '15m'
    });
    const clients = reader ? [reader + '-reader'] : clinicalClients;
    if (payload.typ !== 'Bearer' || !clients.includes(String(payload.azp)) || !payload.sub) {
      throw new Error();
    }
    const roles = (payload.realm_access as { roles: string[] })?.roles ?? [];
    const claims = Object.fromEntries(config.claims.map(name => [name, payload[name]]));
    return { issuer, id: payload.sub, roles, claims };
  } catch {
    throw new UnauthorizedException();
  }
}

const credentials = new Map<Server, { token: string, expires: number }>();

export async function readerToken(server: Server) {
  const current = credentials.get(server);
  if (current && current.expires > Date.now()) {
    return current.token;
  }
  const client = server + '-reader';
  const reply = await postForJson(oidc + 'token', new URLSearchParams({
    grant_type: 'client_credentials', client_id: client, client_secret: keys[client]
  }));
  credentials.set(server, { token: reply.access_token, expires: Date.now() + (reply.expires_in - 15) * 1000 });
  return reply.access_token as string;
}
