"""One declared catalogue and validation boundary around public MSB dispatch.

The catalogue does not execute handlers. OperationBoundary is an ordinary MSB
interceptor, so synchronous calls, pipelines and async facades use the same
normalization. Queue admission can call normalize independently of execution.
"""

from copy import deepcopy
from dataclasses import replace

from msb_arch import Response

from planner.errors import PlannerError
from planner.ports.operation import OperationDescriptor
from planner.runtime.results import publication_contract, validate_publication as validate_publication


class OperationCatalogue:
    """Metadata indexed by public ID and MSB route, with no handler registry."""

    def __init__(self, descriptors=(), *, operation_guard=None):
        self._operation_guard = operation_guard
        self._pipeline_checks = {}
        self._descriptors = {}
        self._routes = {}
        for descriptor in descriptors:
            self.register(descriptor)

    def register(self, descriptor, *, namespace=None):
        """Reject collisions and unnamespaced external verbs before publishing metadata."""
        self.check_registration(descriptor, namespace=namespace)
        snapshot = deepcopy(descriptor)
        self._descriptors[snapshot.id] = snapshot
        self._routes[snapshot.operation, snapshot.task] = snapshot.id

    def check_registration(self, descriptor, *, namespace=None):
        """Check a registration before MSB adds its handler; this method changes no state."""
        if not isinstance(descriptor, OperationDescriptor):
            raise PlannerError('OPERATION_DESCRIPTOR_INVALID', 'Нужен OperationDescriptor')
        if namespace is not None and (descriptor.provider_id != namespace or
                descriptor.task is None and not descriptor.operation.startswith((namespace + '.', namespace + '__'))):
            raise PlannerError('OPERATION_NAMESPACE_INVALID', 'Новая операция должна принадлежать namespace провайдера')
        route = descriptor.operation, descriptor.task
        if descriptor.id in self._descriptors or route in self._routes:
            raise PlannerError('OPERATION_DUPLICATE', 'Повторное описание операции', operation=descriptor.id)

    def resolve(self, operation, attributes):
        """Resolve only installed IDs; attributes never select a Python import path."""
        if not isinstance(operation, str) or not isinstance(attributes, dict):
            raise PlannerError('OPERATION_REQUEST_INVALID', 'Нужны имя операции и объект параметров')
        task = attributes.get('task') if operation == 'run_task' else None
        if operation == 'run_task' and (not isinstance(task, str) or not task):
            raise PlannerError('TASK_REQUIRED', 'Выберите зарегистрированный шаг сценария')
        key = self._routes.get((operation, task))
        if key is None:
            raise PlannerError('1491_TASK_UNAVAILABLE' if operation == 'run_task' else '0802_OPERATION_UNAVAILABLE',
                               'Операция не объявлена установленным провайдером')
        descriptor = deepcopy(self._descriptors[key])
        if self._operation_guard is not None:
            self._operation_guard(descriptor)
        return descriptor

    def normalize(self, operation, subject, attributes, *, context=None, contract_version=None):
        """Independently normalize a caller or restored worker request, without execution."""
        return self.prepare(operation, subject, attributes, context=context, contract_version=contract_version)[1]

    def prepare(self, operation, subject, attributes, *, context=None, contract_version=None):
        """Keep one private copy of the contract for admission and result validation."""
        descriptor = self.resolve(operation, attributes)
        parameters = {key: value for key, value in attributes.items()
                      if key != 'compute_budget' and not (operation == 'run_task' and key == 'task')}
        normalized = descriptor.validate_request(subject, parameters, context=context,
                                                 contract_version=contract_version)
        if operation in self._pipeline_checks:
            self._pipeline_checks[operation](subject, normalized, context)
        if descriptor.task is not None:
            normalized['task'] = descriptor.task
        if 'compute_budget' in attributes:
            from planner.runtime.compute_budget import validate_limits
            validate_limits(attributes['compute_budget'])
            normalized['compute_budget'] = deepcopy(attributes['compute_budget'])
        return descriptor, normalized

    def operation_names(self):
        return {name for name, _ in self._routes}

    def declared_types(self):
        return {kind for item in self._descriptors.values()
                for kind in (*item.input_types, *item.result_types, *item.publication_types)}

    def describe(self):
        """Return independent JSON metadata for the constructor, CLI, HTTP and docs."""
        return {name: descriptor.describe() for name, descriptor in self._descriptors.items()}

    def descriptor(self, identifier):
        """Read a registered contract by catalogue ID, including abstract run_task."""
        if identifier not in self._descriptors:
            raise PlannerError('OPERATION_UNAVAILABLE', 'Контракт не зарегистрирован')
        return deepcopy(self._descriptors[identifier])


def standard_operations():
    """Common operation contracts, including the execution kind for stored jobs."""
    from planner.operations.contracts import planning_contracts
    from planner.plugins.training.core.contracts import operation_contracts
    return (*planning_contracts(), *operation_contracts())


def assemble_operations(plugins, implementations, *, operation_guard=None):
    """Compose shared verbs and namespaced installed extensions before MSB registration.

    Standard signatures are shared between providers. A new domain verb needs
    its provider namespace; an alternative numerical engine keeps using the
    existing verbs. This function registers no callable dispatcher.
    """
    standards = {item.operation: item for item in standard_operations()}
    selected = {implementation.OPERATION: implementation for implementation in implementations}
    declarations, owners = dict(standards), set()
    for plugin in plugins:
        for implementation, descriptor in plugin.operations:
            name = descriptor.operation
            if name in owners:
                raise PlannerError('OPERATION_DUPLICATE', 'Несколько провайдеров одной операции', operation=name)
            if name not in standards and not name.startswith((plugin.name + '.', plugin.name + '__')):
                raise PlannerError('OPERATION_NAMESPACE_INVALID', 'Новому глаголу нужен namespace провайдера')
            if name in standards:
                expected = standards[name].describe()
                actual = descriptor.describe()
                for field in ('contract_version', 'parameters_schema', 'parameter_variants', 'input_types', 'result_types'):
                    if actual[field] != expected[field]:
                        raise PlannerError('OPERATION_CONTRACT_MISMATCH', 'Провайдер изменил стандартный контракт', operation=name, field=field)
            selected[name], declarations[name] = implementation, descriptor
            owners.add(name)
    descriptors = []
    for name, descriptor in declarations.items():
        if name not in selected and name not in {'inspect', 'catalogue', 'save', 'load'}:
            continue
        if name in selected:
            implementation = selected[name]
            inputs = tuple(kind for kind in descriptor.input_types
                if callable(getattr(implementation, '_' + name, None)) or any(
                    callable(getattr(implementation, '_' + name + '_' + base.__name__.lower(), None))
                    for base in kind.__mro__))
            descriptor = replace(descriptor, input_types=inputs,
                parameter_variants={key: value for key, value in descriptor.parameter_variants.items()
                                    if key in {kind.__name__ for kind in inputs}},
                description=implementation.__doc__ or descriptor.description)
        descriptors.append(descriptor)
    catalogue = OperationCatalogue(descriptors, operation_guard=operation_guard)
    if operation_guard is not None and owners:
        # Keep access checks on nested steps when a plugin replaces the standard validator.
        from planner.workflow import PIPELINE_OPERATIONS
        for name in owners & PIPELINE_OPERATIONS:
            check = standards[name].request_validator
            if declarations[name].request_validator is not check:
                catalogue._pipeline_checks[name] = check
    for plugin in plugins:
        for task in plugin.tasks:
            catalogue.register(task.operation_descriptor(plugin.name, plugin.version))
    return tuple(selected.values()), catalogue


class OperationBoundary:
    """Use MSB's public interceptor interface; preserve Response and journal semantics."""

    def __init__(self, manipulator, catalogue):
        self.manipulator, self.catalogue = manipulator, catalogue

    def __call__(self, request, call_next):
        """Validate before dispatch and after return; cancellation remains a BaseException."""
        source = request.get('obj')
        if source is None:
            source = self.manipulator.get_managing_object()
        token = None
        try:
            project = getattr(self.manipulator, 'project', None)
            if project is not None:
                from planner.domain.publications import validate_publications
                validate_publications(project, expected=self.manipulator._publication_baseline)
            unknown = set(request) - {'operation', 'obj', 'attributes', 'method', 'contract_version'}
            if unknown:
                raise PlannerError('OPERATION_REQUEST_INVALID', 'Неизвестные управляющие поля запроса')
            attributes = request.get('attributes') or {}
            if request.get('method') is not None:
                attributes = {**attributes, 'method': request['method']}
            descriptor, normalized = self.catalogue.prepare(request.get('operation'), source, attributes,
                context=self.manipulator, contract_version=request.get('contract_version'))
            parameters = {key: value for key, value in normalized.items()
                          if key != 'compute_budget' and not (descriptor.task is not None and key == 'task')}
            publications = {}
            token = publication_contract.set((self.manipulator, descriptor, source, parameters, publications))
            response = call_next({**request, 'obj': source, 'attributes': normalized})
            if project is not None:
                entries = validate_publications(project, expected=self.manipulator._publication_baseline)
                self.manipulator._publication_baseline.update(entries)
            if response.get('status'):
                value = response.value if isinstance(response, Response) else response['result']
                published = (getattr(value, 'name', None) in publications
                             and publications[value.name] == value.fingerprint())
                if published:
                    descriptor.validate_result_type(value)
                else:
                    # An unregistered return may be a stored result read by an
                    # operation; validate the logical view when its schema needs data.
                    logical = self.manipulator.materialize(value) if (
                        (descriptor.result_schema or descriptor.result_validator) and
                        callable(getattr(self.manipulator, 'materialize', None))) else value
                    descriptor.validate_result(logical, source, parameters, context=self.manipulator)
            return response
        except PlannerError as error:
            return Response(status=False, object=source, error=str(error), error_type='PlannerError')
        finally:
            if token is not None:
                publication_contract.reset(token)
