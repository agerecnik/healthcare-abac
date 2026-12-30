import { createHash } from 'node:crypto';
import { ServiceUnavailableException, UnauthorizedException } from '@nestjs/common';
import type { Lookups } from './attributes.js';
import type { Server } from './config.js';

// Each server creates a fresh scope per page. Only lookups are reused.
export class LookupScopes {
  private readonly scopes = new Map<string, { server: Server, fingerprint: string, lookups: Lookups }>();

  forRequest(server: Server, token: string, scope: string | undefined, create: () => Lookups) {
    if (!scope) {
      return create();
    }
    const fingerprint = createHash('sha256').update(token).digest('hex');
    const page = this.scopes.get(scope);
    if (page) {
      if (page.server !== server || page.fingerprint !== fingerprint) {
        throw new UnauthorizedException();
      }
      return page.lookups;
    }
    // Evicting a live scope would reset its lookup budget.
    if (this.scopes.size >= 500) {
      throw new ServiceUnavailableException();
    }
    const lookups = create();
    this.scopes.set(scope, { server, fingerprint, lookups });
    setTimeout(() => this.scopes.delete(scope), 30_000).unref();
    return lookups;
  }
}
