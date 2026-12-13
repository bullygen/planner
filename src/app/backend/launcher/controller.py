"""At-most-once start with durable intent and an explicit execution gate.

Only trusted coordinators may sign requests. Queue leases/reservations stay in
the queue; these receipts describe container effects and are not job outcomes.
"""

from aps_app.launcher.protocol import sign_response, verify_request
from planner.errors import PlannerError


class Launcher:
    def __init__(self, policy, store, driver, key):
        self.policy, self.store, self.driver, self.key = policy, store, driver, key

    def handle(self, packet, *, now=None):
        payload = verify_request(packet, self.key, now=now)
        with self.store.lock(payload['job_id']):
            plan = self.policy.plan(payload) if payload['action'] == 'start' else None
            record = self.store.admit(payload, plan)
            if record['phase'] != 'STOPPED':
                if payload['action'] == 'start':
                    record = self._start(record, payload)
                else:
                    record = self._control(record, stop=payload['action'] == 'stop')
            # Return no host paths, argv, secrets, or database details to caller.
            receipt = {key: record[key] for key in ('job_id', 'generation', 'identity', 'phase',
                'container_id', 'kernel', 'gate_opened', 'stop_proof', 'updated_at')}
            receipt.update(usage=record.get('usage'), usage_final=record.get('usage_final', False))
            return sign_response(payload, receipt, self.key)

    def _start(self, record, payload):
        plan = record['plan']
        snapshot = self.driver.inspect(plan, record['container_id'])
        if record['phase'] in {'ADMITTED', 'CREATING', 'CREATED'}:
            self.driver.prepare(plan, payload)
        if snapshot is None:
            if record['phase'] not in {'ADMITTED', 'CREATING'}:
                raise PlannerError('LAUNCH_CONTAINER_LOST', 'Нельзя повторять неизвестный исход запуска')
            record = self.store.save(record, phase='CREATING')
            self.driver.create(plan)
            snapshot = self.driver.inspect(plan, None)
            if snapshot is None:
                raise PlannerError('LAUNCH_CREATE_UNCERTAIN', 'Служба не подтвердила создание контейнера')
        record = self._bind(record, snapshot)
        if record['phase'] in {'ADMITTED', 'CREATING', 'CREATED'}:
            if snapshot['status'] != 'created':
                raise PlannerError('LAUNCH_UNEXPECTED_START', 'Контейнер запускался вне сохранённого намерения')
            record = self.store.save(record, phase='STARTING')
            # No exception rolls back STARTING. A retry only observes this effect.
            self.driver.start(record['container_id'])
            snapshot = self.driver.inspect(plan, record['container_id'])
        return self._observe(record, snapshot)

    def _bind(self, record, snapshot):
        if record['container_id'] is None:
            return self.store.save(record, container_id=snapshot['id'])
        if record['container_id'] != snapshot['id']:
            raise PlannerError('LAUNCH_CONTAINER_REPLACED', 'ID контейнера не совпадает с ledger')
        return record

    def _control(self, record, *, stop):
        if stop and record['phase'] == 'ADMITTED' and record['container_id'] is None:
            # create is always preceded by a durable CREATING transition under
            # this lock. Refusal before that point needs no runtime call to fence.
            return self.store.save(record, phase='STOPPED', stop_proof={'method': 'no-create-intent'})
        snapshot = self.driver.inspect(record['plan'], record['container_id'])
        if snapshot is None:
            if stop and record['phase'] == 'ADMITTED':
                return self.store.save(record, phase='STOPPED', stop_proof={'method': 'no-create-intent'})
            raise PlannerError('LAUNCH_CONTAINER_LOST', 'Нет подтверждения остановки прежнего контейнера')
        record = self._bind(record, snapshot)
        if stop:
            record = self.store.save(record, phase='STOPPING')
            if snapshot['running']:
                self.driver.stop(record['container_id'])
                snapshot = self.driver.inspect(record['plan'], record['container_id'])
        return self._observe(record, snapshot, authorize=False)

    def _observe(self, record, snapshot, *, authorize=True):
        if snapshot is None:
            raise PlannerError('LAUNCH_CONTAINER_LOST', 'Исчез контейнер; stop proof не получен')
        record = self._bind(record, snapshot)
        if record['kernel']:
            observed = self.driver.usage(record)
            record = self.store.save(record, usage=observed if observed is not None else record.get('usage'),
                                     usage_final=observed is not None and not snapshot['running'])
        if not snapshot['running']:
            if snapshot['status'] == 'created' and record['phase'] not in {'STARTING', 'STOPPING'}:
                return record
            if snapshot['status'] == 'created' and record['phase'] == 'STARTING':
                raise PlannerError('LAUNCH_START_UNCERTAIN', 'Сохранено намерение старта; повтор запрещён, выполните stop')
            proof = self.driver.stopped(record, snapshot)
            return self.store.save(record, phase='STOPPED', stop_proof=proof)
        if record['phase'] not in {'STARTING', 'RUNNING', 'STOPPING'}:
            raise PlannerError('LAUNCH_UNEXPECTED_START', 'Неожиданный живой контейнер')
        if record['phase'] == 'STOPPING' or not authorize:
            return record
        kernel = self.driver.verify_kernel(record['plan'], snapshot)
        if record['kernel'] is not None and kernel != record['kernel']:
            raise PlannerError('LAUNCH_EXECUTOR_CHANGED', 'Изменилась идентичность процесса/cgroup')
        record = self.store.save(record, kernel=kernel)
        record = self.store.save(record, usage=self.driver.usage(record), usage_final=False)
        # Store possible authorization BEFORE publishing the gate file. A crash
        # never permits stop proof to use the weaker never-authorized branch.
        record = self.store.save(record, gate_opened=True)
        self.driver.authorize(record['plan'])
        return self.store.save(record, phase='RUNNING')
