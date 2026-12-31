"""Instrument only the disposable ABAC build, retaining the real SAPL and FHIR requests."""
from pathlib import Path
from textwrap import indent

src = Path('/build/src')


def replace(file, old, new):
    path = src / (file + '.ts')
    source = path.read_text()
    assert source.count(old) == 1, (file, old)
    path.write_text(source.replace(old, new))


for file, names in [('main', 'traced, traceId, mark'), ('http', 'traceHeaders, mark'),
                    ('attributes', 'mark, check'), ('fhir', 'check'), ('identity', 'mark')]:
    path = src / (file + '.ts')
    path.write_text(f"import {{ {names} }} from './diagnostics.js';\n" + path.read_text())

# Capture the trace in the existing capability closure. SAPL initiates a separate
# HTTP request, so its attribute callback needs an independent async context.
for kind in ['authenticate', 'authorize']:
    source = (src / 'main.ts').read_text()
    start = source.index('\n', source.index('  async ' + kind + '(')) + 1
    body = source[start:source.index('\n  }', start)]
    replace('main', body, f"    return traced(headers['x-trace'], '{kind}', async () => {{\n"
            + indent(body, '  ') + '\n    });')

replace('main', 'let unanswered = 0;', 'const trace = traceId();\n        let unanswered = 0;')
replace('main', 'await lookups.attribute(name, resource, instances);',
        """await traced(trace,
            name === 'careTeam' || name === 'affiliations' ? name : 'attribute',
            () => lookups.attribute(name, resource, instances));""")
replace('main', 'await authenticate(headers.authorization, body.reader',
        "mark({reader: !!body.reader});\n      await authenticate(headers.authorization, body.reader")
replace('main', 'const subject = await authenticate(headers.authorization);',
        """mark({error: 'authentication'});
      const subject = await authenticate(headers.authorization);
      mark({error: 'scope', read: action === 'fhir.read', patient: resource.resourceType === 'Patient'});""")
replace('main', 'const decision = await decide({ subject, action, resource, environment });',
        """mark({error: 'sapl', sapl: 'ERROR'});
        const decision = await decide({ subject, action, resource, environment });
        mark({decision, unanswered});
        if (unanswered) mark({error: 'incomplete attribute'});""")
replace('main', 'if (Object.keys(result).length',
        """mark({sapl: ['PERMIT', 'DENY', 'NOT_APPLICABLE', 'INDETERMINATE'].includes(result?.decision)
    ? result.decision : 'INVALID'});
  if (Object.keys(result).length""")
replace('main', "console.warn(JSON.stringify({ requestId, action, result: 'ERROR', reason: 'evaluation failed' }));",
        "mark({decision: 'ERROR'});")
replace('identity', 'const claims = Object.fromEntries',
        """if (!reader && Array.isArray(roles)) {
      mark({nurse: roles.includes('nurse'), clinician: roles.includes('clinician'), admin: roles.includes('admin')});
    }
    const claims = Object.fromEntries""")
replace('http', 'headers: {', 'headers: {\n      ...(!form && traceHeaders()),')
replace('http', 'const mime = response.headers',
        "if (!form) mark({upstream: response.status});\n  const mime = response.headers")

replace('attributes', 'const lookup = config.lookups[name];\n    // An update',
        """mark({error: ['practitioner', 'patientExists', 'teams', 'roles'].includes(name) ? name : 'lookup'});
    const lookup = config.lookups[name];
    // An update""")
replace('attributes', 'return this.cache.get(key)!;',
        """const rows = await this.cache.get(key)!;
    if (name === 'roles') mark({roleRows: rows.length});
    if (name === 'teams') mark({teamRows: rows.length});
    return rows;""")
replace('attributes', 'if (matches.length !== 1) {',
        """if (name === 'practitioner') {
      mark({practitionerRows: rows.length, practitionerMatches: matches.length});
    }
    if (matches.length !== 1) {""")
replace('attributes', 'if (!matches[0].active) {',
        'mark({inactive: !matches[0].active});\n      if (!matches[0].active) {')
replace('attributes', "if (name === 'affiliations') {",
        "mark({practitioner: !!practitioner});\n    if (name === 'affiliations') {")
replace('attributes', "if (!patient || !practitioner || !(await this.search('patientExists', patient)).length) {",
        """mark({patientReference: !!patient});
      if (!patient || !practitioner || !check('patientExists', !!(await this.search('patientExists', patient)).length)) {""")
replace('attributes', "return isCareTeamMember(await this.search('teams', patient), patient, practitioner);",
        "return check('member', isCareTeamMember(await this.search('teams', patient), patient, practitioner));")
for field, expression in [('active', "team.status === 'active'"), ('currentTeam', 'current(team.period)'),
                          ('samePatient', "localReference(team.subject, 'Patient') === patient"),
                          ('currentMember', 'current(person.period)')]:
    replace('fhir', expression, f"check('{field}', {expression})")
