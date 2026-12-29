import 'reflect-metadata';
import { randomUUID } from 'node:crypto';
import { BadRequestException, Body, Controller, Get, Headers, HttpCode, Module, Param, Post,
  ServiceUnavailableException, UnauthorizedException } from '@nestjs/common';
import type { NestExpressApplication } from '@nestjs/platform-express';
import { NestFactory } from '@nestjs/core';
import { Lookups, PendingWrite, Target } from './attributes.js';
import { keys, post, Server, Subject } from './config.js';
import { authenticate } from './identity.js';

const actions = {
  hapi: ['fhir.read', 'fhir.create', 'fhir.update', 'fhir.delete', 'fhir.search', 'fhir.history', 'fhir.meta', 'fhir.bundle'],
  orthanc: ['dicom.query', 'dicom.study', 'dicom.retrieve', 'dicom.metadata', 'dicom.store']
};

type Request = {
  requestId: string, action: string, resource: Target, context?: Record<string, unknown>,
  scope?: string, pendingTypes?: PendingWrite[], reader?: boolean
};

function caller(headers: Record<string, string>, body: Request): Server {
  const name = headers['x-server'];
  if ((name !== 'hapi' && name !== 'orthanc') || keys[name] !== headers['x-server-key']) {
    throw new UnauthorizedException();
  }
  if (!/^[\da-f-]{36}$/.test(body?.requestId)) {
    throw new BadRequestException();
  }
  return name;
}

async function decide(input: unknown) {
  const result = await post(process.env.SAPL_URL ?? 'http://sapl:8080/api/pdp/decide-once', input, undefined, 7500);
  if (Object.keys(result).length !== 1 || !['PERMIT', 'DENY', 'NOT_APPLICABLE'].includes(result.decision)) {
    throw new Error('Unsupported decision');
  }
  return result.decision === 'PERMIT' ? 'PERMIT' : 'DENY';
}

// A scope is created by a server for one page. It never contains decisions.
const pages = new Map<string, { server: Server, token: string, lookups: Lookups }>();
const attributes = new Map<string, (name: string) => Promise<unknown>>();

function lookupsFor(server: Server, token: string, subject: Subject, body: Request) {
  if (!body.scope) {
    return new Lookups(subject, body.pendingTypes);
  }
  const page = pages.get(body.scope);
  if (page) {
    if (page.server !== server || page.token !== token) {
      throw new UnauthorizedException();
    }
    return page.lookups;
  }
  const lookups = new Lookups(subject, body.pendingTypes);
  pages.set(body.scope, { server, token, lookups });
  setTimeout(() => pages.delete(body.scope!), 30000).unref();
  return lookups;
}

@Controller()
class Authorization {
  @Get('health')
  async health() {
    await decide({ subject: { roles: [] }, action: 'health', resource: {}, environment: {} });
    return { ready: true };
  }

  @Post('v1/authenticate')
  @HttpCode(200)
  async authenticate(@Headers() headers: Record<string, string>, @Body() body: Request) {
    const server = caller(headers, body);
    await authenticate(headers.authorization, body.reader ? server : undefined);
    return { requestId: body.requestId, authenticated: true };
  }

  // The URL is a random, single-decision capability passed only to SAPL.
  @Get('attributes/:id/:name')
  async lookup(@Param('id') id: string, @Param('name') name: string) {
    const read = attributes.get(id);
    if (!read) {
      throw new BadRequestException();
    }
    return { value: await read(name) };
  }

  @Post('v1/authorize')
  @HttpCode(200)
  async authorize(@Headers() headers: Record<string, string>, @Body() body: Request) {
    const server = caller(headers, body);
    const { requestId, action, resource } = body;
    if (!actions[server].includes(action) || !resource || typeof resource !== 'object') {
      throw new BadRequestException();
    }
    const subject = await authenticate(headers.authorization);
    const lookups = lookupsFor(server, headers.authorization, subject, body);
    const id = randomUUID();
    try {
      const instances = server === 'orthanc' && action !== 'dicom.query'
        ? await lookups.dicomInstances(resource, action) : [];
      if (server === 'orthanc' && action !== 'dicom.query' && !instances.length) {
        return { requestId, decision: 'DENY' };
      }
      attributes.set(id, name => lookups.attribute(name, resource, instances));
      const environment = { ...body.context, lookup: 'http://abac:3000/attributes/' + id + '/' };
      const decision = await decide({ subject, action, resource, environment });
      return { requestId, decision };
    } catch {
      console.warn(JSON.stringify({ requestId, action, result: 'ERROR', reason: 'evaluation failed' }));
      throw new ServiceUnavailableException();
    } finally {
      attributes.delete(id);
    }
  }
}

@Module({ controllers: [Authorization] })
class App {}

const app = await NestFactory.create<NestExpressApplication>(App, { logger: false, bodyParser: false });
app.useBodyParser('json', { limit: '256kb' });
await app.listen(3000, '0.0.0.0');
