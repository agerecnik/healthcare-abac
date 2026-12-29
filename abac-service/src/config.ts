import { readFileSync } from 'node:fs';
import { visit } from 'jsonc-parser';

export type Server = 'hapi' | 'orthanc';
export type Subject = { id: string, issuer: string, roles: string[], claims: Record<string, unknown> };
export type Coding = { system?: string, code?: string };
export type Reference = { reference?: string };
export type Period = { start?: string, end?: string };

export const config: {
  issuer: string;
  practitionerSystem: string;
  claims: string[];
  archives: Record<string, Record<string, string>>;
  lookups: Record<string, { type: string, parameter?: string, fields: string[], source?: string, identifierSystem?: string }>;
  careTeamPatient: Record<string, string>;
} = JSON.parse(readFileSync('/config/attributes.json', 'utf8'));

export const keys: Record<string, string> = JSON.parse(readFileSync('/private/keys.json', 'utf8'));

export async function post(url: string, body: unknown, token?: string, timeout = 3000) {
  const form = body instanceof URLSearchParams;
  const response = await fetch(url, {
    method: 'POST', redirect: 'error', signal: AbortSignal.timeout(timeout),
    headers: {
      'content-type': form ? 'application/x-www-form-urlencoded' : 'application/json',
      ...(token && { authorization: 'Bearer ' + token })
    },
    body: form ? body : JSON.stringify(body)
  });
  const mime = response.headers.get('content-type')?.split(';')[0].trim().toLowerCase();
  if (response.status !== 200 || mime !== 'application/json') {
    throw new Error('Invalid response');
  }
  let text = '';
  const decoder = new TextDecoder('utf-8', { fatal: true });
  for await (const chunk of response.body!) {
    text += decoder.decode(chunk, { stream: true });
    if (text.length > 1024 * 1024) {
      throw new Error('Response too large');
    }
  }
  text += decoder.decode();
  // JSON.parse alone silently keeps the last of two conflicting decisions.
  const objects: Set<string>[] = [];
  visit(text, {
    onObjectBegin() { objects.push(new Set()); },
    onObjectEnd() { objects.pop(); },
    onObjectProperty(name) {
      const keys = objects.at(-1)!;
      if (keys.has(name)) {
        throw new Error('Duplicate JSON property');
      }
      keys.add(name);
    }
  });
  return JSON.parse(text);
}
