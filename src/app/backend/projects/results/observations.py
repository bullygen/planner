"""One projection of immutable observation requests for Gantt, Goals and script inputs."""

from planner.domain import DataProduct
from planner.domain.content import digest
from planner.runtime.telemetry.observations import catalogue, request_goals as request_goals, sessions as sessions


def pinned_world(service, connection, project_id, revision, plan):
    stamp = plan.scenario.provenance.get('system_program', {})
    name = stamp.get('system_name')
    if name:
        version = service._revision(connection, project_id, revision)
        item = service._snapshot(project_id, version).get_item(name)
        if isinstance(item, DataProduct) and digest(item.data) == stamp.get('system_hash'):
            return item.data


def report(store, project_id, plan, source, world, streams):
    from aps_app.projects.calendar.series import saved_rows
    twins = [owner for _, _, _, owner, field in streams if field == 'telemetry']
    executed = saved_rows(store, project_id, twins[0], 'executed_actions') if len(twins) == 1 else None
    return dict(source=source, executions=len(twins), epoch_utc=plan.scenario.epoch_utc,
                **catalogue(plan, world, executed))
