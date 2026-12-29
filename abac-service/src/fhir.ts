import { Coding, Period, Reference } from './config.js';

export function localReference(value: Reference | undefined, type: string) {
  const reference = value?.reference;
  if (reference?.startsWith(type + '/') && /^[A-Za-z0-9.-]{1,64}$/.test(reference.slice(type.length + 1))) {
    return reference;
  }
  return null;
}

// Partial R4 dates cover the whole calendar unit. Use UTC for dates without a zone.
function boundary(value: string, end: boolean) {
  const date = /^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$/.exec(value);
  if (!date) {
    return value.includes('T') ? Date.parse(value) : NaN;
  }
  const instant = new Date(value);
  if (isNaN(instant.getTime()) || !instant.toISOString().startsWith(value)) {
    return NaN;
  }
  if (!end) {
    return instant.getTime();
  }
  if (date[3]) {
    instant.setUTCDate(instant.getUTCDate() + 1);
  } else if (date[2]) {
    instant.setUTCMonth(instant.getUTCMonth() + 1);
  } else {
    instant.setUTCFullYear(instant.getUTCFullYear() + 1);
  }
  return instant.getTime() - 1;
}

export function current(period: Period | undefined, now = Date.now()) {
  if (!period) {
    return true;
  }
  return (period.start === undefined || boundary(period.start, false) <= now)
      && (period.end === undefined || boundary(period.end, true) >= now);
}

type Role = {
  practitioner?: Reference, organization?: Reference, period?: Period,
  active?: boolean, code?: { coding?: Coding[] }[]
};

export function affiliations(roles: Role[], practitioner: string) {
  return roles.flatMap(role => {
    const organization = localReference(role.organization, 'Organization');
    if (!organization || role.active !== true || !current(role.period)
        || localReference(role.practitioner, 'Practitioner') !== practitioner) {
      return [];
    }
    const codes = (role.code ?? []).flatMap(concept => concept.coding ?? [])
      .filter(coding => coding.system && coding.code);
    return [{ organization, codes }];
  });
}

type Team = {
  status?: string, subject?: Reference, period?: Period,
  participant?: { member?: Reference, period?: Period }[]
};

export function isCareTeamMember(teams: Team[], patient: string, practitioner: string) {
  return teams.some(team =>
    team.status === 'active' && current(team.period)
    && localReference(team.subject, 'Patient') === patient
    && team.participant?.some(person =>
      current(person.period) && localReference(person.member, 'Practitioner') === practitioner));
}
