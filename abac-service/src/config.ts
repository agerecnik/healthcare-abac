import { readFileSync } from 'node:fs';
import { readDeployment } from './deployment.js';

export const deployment = readDeployment(process.env);

export type Server = 'hapi' | 'orthanc';
export type Subject = { id: string, issuer: string, roles: string[], claims: Record<string, unknown> };
export type Coding = { system?: string, code?: string };
export type Reference = { reference?: string };
export type Period = { start?: string, end?: string };

export const config: {
  practitionerSystem: string;
  claims: string[];
  archives: Record<string, Record<string, string>>;
  lookups: Record<string, { type: string, parameter?: string, fields: string[], source?: string, identifierSystem?: string }>;
  careTeamPatient: Record<string, string>;
} = JSON.parse(readFileSync('/config/attributes.json', 'utf8'));

config.claims.push(...deployment.extraClaims);

function readKeys(): Record<string, string> {
  try {
    const keys = JSON.parse(readFileSync('/private/keys.json', 'utf8'));
    if (['hapi', 'orthanc', 'hapi-reader', 'orthanc-reader'].every(
      name => typeof keys?.[name] === 'string' && keys[name].trim())) {
      return keys;
    }
  } catch {
    // A JSON parse error can include part of a secret.
  }
  throw new Error('Missing or invalid service credentials in /private/keys.json');
}

export const keys = readKeys();
