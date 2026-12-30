import { config, Subject } from './config.js';
import { affiliations, isCareTeamMember, localReference } from './fhir.js';
import { postForJson } from './http.js';
import { readerToken } from './identity.js';

type Instance = {
  patientId: string, issuer: string, modality: string,
  studyUid: string, seriesUid: string, sopInstanceUid: string
};
export type PendingWrite = { type: string, method: string };
export type Target = {
  resourceType?: string, resourceId?: string,
  currentResource?: Record<string, unknown>, proposedResource?: Record<string, unknown>,
  studyUid?: string, seriesUid?: string, sopInstanceUid?: string, instance?: Instance
};

function stringAtPath(value: unknown, path: string) {
  for (const field of path.split('.')) {
    if (!value || typeof value !== 'object' || !Object.hasOwn(value, field)) {
      return undefined;
    }
    value = (value as Record<string, unknown>)[field];
  }
  return typeof value === 'string' ? value : undefined;
}

export class Lookups {
  private cache = new Map<string, Promise<any[]>>();
  private remainingInstances = 2000;

  constructor(readonly subject: Subject, private pendingTypes: PendingWrite[] = []) {}

  private async search(name: string, value: string) {
    const lookup = config.lookups[name];
    // An update cannot change whether a resource exists. A create or delete can.
    const existenceOnly = lookup && !lookup.parameter && lookup.fields.length === 0;
    if (!lookup || this.pendingTypes.some(write => write.type === lookup.type
        && !(existenceOnly && ['PUT', 'PATCH'].includes(write.method)))) {
      throw new Error('Unreliable lookup');
    }
    const key = JSON.stringify([name, value]);
    if (!this.cache.has(key)) {
      if (this.cache.size >= 256) {
        throw new Error('Too many lookups');
      }
      this.cache.set(key, this.read(name, value));
    }
    return this.cache.get(key)!;
  }

  private async read(name: string, value: string): Promise<any[]> {
    const rows = await postForJson(process.env.FHIR_READER_URL ?? 'http://hapi:8080/attributes',
      { name, value }, await readerToken('hapi'));
    const lookup = config.lookups[name];
    if (!Array.isArray(rows) || rows.some(row => row.resourceType !== lookup.type
        || typeof row.id !== 'string' || !/^[A-Za-z0-9.-]{1,64}$/.test(row.id))) {
      throw new Error('Invalid FHIR response');
    }
    if (!lookup.parameter && (rows.length > 1 || (rows.length === 1 && lookup.type + '/' + rows[0].id !== value))) {
      throw new Error('Mismatched FHIR read');
    }
    return rows;
  }

  private async byIdentifier(name: string, system: string, value: string) {
    if (!system || !value || /[,|\\]/.test(value)) {
      return null;
    }
    const rows = await this.search(name, system + '|' + value);
    const matches = rows.filter(row => row.identifier?.some(
      (identifier: {system: string, value: string}) => identifier.system === system && identifier.value === value));
    if (matches.length !== 1) {
      return null;
    }
    if (name === 'practitioner' && matches[0].active !== undefined) {
      if (typeof matches[0].active !== 'boolean') {
        throw new Error('Invalid Practitioner status');
      }
      if (!matches[0].active) {
        return null;
      }
    }
    return matches[0].resourceType + '/' + matches[0].id;
  }

  private async patient(target: Target, instances: Instance[]) {
    if (target.studyUid) {
      const first = instances[0];
      if (!first?.patientId || instances.some(item => item.patientId !== first.patientId || item.issuer !== first.issuer)) {
        return null;
      }
      const system = config.archives.orthanc[first.issuer];
      return typeof system === 'string' ? this.byIdentifier('patient', system, first.patientId) : null;
    }

    const path = config.careTeamPatient[target.resourceType!];
    if (path === 'resourceId') {
      return localReference({ reference: 'Patient/' + (target.resourceId ?? '') }, 'Patient');
    }
    const reference = path && stringAtPath(target.proposedResource ?? target.currentResource, path);
    return localReference({ reference }, 'Patient');
  }

  async attribute(name: string, target: Target, instances: Instance[]) {
    if (name === 'instances') {
      return instances;
    }
    const lookup = config.lookups[name];
    if (lookup?.source) {
      const value = stringAtPath({ subject: this.subject, resource: target }, lookup.source);
      if (!value) {
        return [];
      }
      if (lookup.identifierSystem) {
        return this.byIdentifier(name, lookup.identifierSystem, value);
      }
      if (!lookup.parameter && !localReference({ reference: value }, lookup.type)) {
        return [];
      }
      return this.search(name, value);
    }
    const practitioner = await this.byIdentifier('practitioner', config.practitionerSystem, this.subject.id);
    if (name === 'affiliations') {
      return practitioner ? affiliations(await this.search('roles', practitioner), practitioner) : [];
    }
    if (name === 'careTeam') {
      const patient = await this.patient(target, instances);
      if (!patient || !practitioner || !(await this.search('patientExists', patient)).length) {
        return false;
      }
      return isCareTeamMember(await this.search('teams', patient), patient, practitioner);
    }
    throw new Error('Unknown attribute');
  }

  async dicomInstances(target: Target, action: string): Promise<Instance[]> {
    const instances = action === 'dicom.store' ? [target.instance] :
      await postForJson(process.env.DICOM_READER_URL ?? 'http://orthanc:8042/attributes', target, await readerToken('orthanc'));
    if (!Array.isArray(instances) || (action === 'dicom.study' && !instances.length)
        || instances.some(item => !item || item.studyUid !== target.studyUid
          || (target.seriesUid && item.seriesUid !== target.seriesUid)
          || (target.sopInstanceUid && item.sopInstanceUid !== target.sopInstanceUid)
          || typeof item.issuer !== 'string'
          || [item.patientId, item.modality, item.studyUid, item.seriesUid, item.sopInstanceUid]
            .some(value => typeof value !== 'string' || !value))) {
      throw new Error('Invalid DICOM response');
    }
    this.remainingInstances -= instances.length;
    if (this.remainingInstances < 0) {
      throw new Error('Too many instances');
    }
    return instances;
  }
}
