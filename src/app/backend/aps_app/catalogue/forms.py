"""Presentation schemas from installed contracts; MSB still validates configuration."""

from copy import deepcopy

from planner.storage.local_project_store import digest


def browser_schema(schema):
    """Translate the supported 2020-12 assertions to RJSF's draft-07 dialect.

    Only schema locations are traversed: const/default/enum/examples and x-*
    metadata are literal data. Unsupported assertions never become no-op UI
    validation. The original InputForm/OperationDescriptor stays authoritative.
    """
    unsupported = set()

    def convert(rule):
        if rule is True:
            return {'x-json': True}
        if not isinstance(rule, dict):
            return deepcopy(rule)
        if not rule:
            return {'x-json': True}
        unsupported.update(set(rule) & {'$dynamicRef', '$dynamicAnchor', '$recursiveRef', '$recursiveAnchor',
            '$anchor', 'unevaluatedItems', 'unevaluatedProperties', 'minContains', 'maxContains',
            'dependencies', 'additionalItems'})
        if isinstance(rule.get('$ref'), str) and any(part in rule['$ref'] for part in ('/prefixItems/', '/dependentSchemas/')):
            unsupported.add('reference-to-translated-keyword')
        result = deepcopy(rule)
        for key in ('properties', 'patternProperties', '$defs', 'definitions', 'dependentSchemas'):
            if key in result:
                result[key] = {name: convert(child) for name, child in rule[key].items()}
        for key in ('items', 'additionalProperties', 'contains', 'not', 'if', 'then', 'else', 'propertyNames'):
            if key in result:
                result[key] = convert(rule[key])
        for key in ('allOf', 'anyOf', 'oneOf'):
            if key in result:
                result[key] = [convert(child) for child in rule[key]]
        if 'prefixItems' in rule:
            result['items'] = [convert(child) for child in rule['prefixItems']]
            result['additionalItems'] = convert(rule.get('items', True))
            del result['prefixItems']
        dependencies = {}
        for key, required in result.pop('dependentRequired', {}).items():
            dependencies[key] = required
        for key, child in result.pop('dependentSchemas', {}).items():
            dependencies[key] = {'allOf': [{'required': dependencies[key]}, child]} if key in dependencies else child
        if dependencies:
            result['dependencies'] = dependencies
        if '$schema' in result:
            result['$schema'] = 'http://json-schema.org/draft-07/schema#'
        return result

    converted = convert(schema)
    return converted, sorted(unsupported)


def presented(schema):
    converted, unsupported = browser_schema(schema)
    return {'schema': converted, 'source_schema_sha256': digest(schema), 'schema_dialect': 'draft-07', 'format_assertion': False,
        'unsupported_assertions': unsupported}


def form_schemas(public, catalogue):
    forms = {}
    for name, form in public['input_forms'].items():
        draft = deepcopy(form['draft'])
        draft['provenance'] = {**draft.get('provenance', {}), 'input_form': name}
        forms['input:' + name] = {'kind': 'configuration', 'title': form['title'],
            **presented(form['schema']), 'draft': draft}
        if name == 'experiment_system':
            for section in ('components', 'mounts', 'connections', 'model_bindings', 'observations', 'transfers', 'constraints', 'state_conditions'):
                schema = form['schema']['properties']['data']['properties'][section]['items']
                forms['part:experiment_system:' + section] = {'kind': 'configuration-part', 'title': schema.get('title', section),
                    **presented(schema), 'draft': {}}
    definitions = {name: row['presentation_schema'] for name, row in catalogue['types'].items()}
    for name in public['configuration_types']:
        row = catalogue['types'][name]
        schema = deepcopy(row['presentation_schema'])
        # Keep only referenced definitions, including transitive/cyclic references.
        pending, seen = [schema], set()
        while pending:
            value = pending.pop()
            if isinstance(value, dict):
                reference = value.get('$ref', '')
                if reference.startswith('#/$defs/'):
                    key = reference[8:].replace('~1', '/').replace('~0', '~')
                    if key not in seen:
                        seen.add(key)
                        pending.append(definitions[key])
                pending.extend(value.values())
            elif isinstance(value, list):
                pending.extend(value)
        if seen:
            schema['$defs'] = {key: definitions[key] for key in sorted(seen)}
        for key, description in row['field_descriptions'].items():
            if key in schema.get('properties', {}):
                schema['properties'][key]['description'] = description
        forms['type:' + name] = {'kind': 'configuration', 'title': name, 'schema': schema,
            'draft': {**deepcopy(row['defaults']), 'type': name, 'name': ''}}
    for name, row in catalogue['operations'].items():
        contract = row['contract']
        forms['operation:' + name] = {'kind': 'parameters', 'title': row['title'],
            **presented(contract['parameters_schema']), 'draft': {}}
    for engine in catalogue['engines']:
        prefix = 'engine:' + engine['kind'] + ':' + engine['plugin_id']
        capabilities = engine.get('capabilities', {})
        if isinstance(capabilities.get('parameters_schema'), dict):
            forms[prefix] = {'kind': 'engine-parameters', 'title': engine['plugin_id'],
                **presented(capabilities['parameters_schema']), 'draft': {}}
        for mode, schema in capabilities.get('optimizer_modes', {}).items():
            forms[prefix + ':' + mode] = {'kind': 'engine-parameters', 'title': engine['plugin_id'] + ' · ' + mode,
                **presented(schema), 'draft': {}}
    return forms
