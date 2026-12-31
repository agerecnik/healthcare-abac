import { readFileSync } from 'node:fs';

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

if (process.env.EXTRA_CLAIMS) {
  config.claims.push(...process.env.EXTRA_CLAIMS.split(','));
}

export const keys: Record<string, string> = JSON.parse(readFileSync('/private/keys.json', 'utf8'));
