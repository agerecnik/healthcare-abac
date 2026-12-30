import { visit } from 'jsonc-parser';

export async function postForJson(url: string, body: unknown, token?: string, timeout = 3000) {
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
