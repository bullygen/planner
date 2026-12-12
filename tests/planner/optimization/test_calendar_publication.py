"""Recorded schedules can be revised and replayed, while user JSON cannot certify a plan."""

from copy import deepcopy

import pytest
from planner import MissionPlanner
from planner.domain import Action, MissionProject, RunManifest, ScheduleCandidate
from planner.domain.jobs.publications import record_publication, validate_publications
from planner.domain.jobs.run_outputs import selected_plan
from msb_arch.errors import HandlerError
from tests.fixtures.antenna import demo_intent


def test_recorded_plan_revision_checks_source_and_replays_on_an_independent_snapshot():
    intent = demo_intent(scan_count=1)
    goal = intent.goals.get_items()[0]
    plan = ScheduleCandidate(name='verified-output', scenario=intent.scenario, goals=intent.goals, actions=[
        Action(name='integration', goal_id=goal.name, kind=goal.kind, start_s=50., duration_s=goal.duration_s,
               resources=goal.resources, target_id=goal.target_id)])
    project = MissionProject(name='calendar')
    manifest = RunManifest(name='source-job', state='COMPLETE', started_at='2014-04-23T13:00:00Z', project_fingerprint=project.fingerprint(),
                           scenario_hash=plan.scenario.fingerprint(), pipeline={'operation': 'check'},
                           provenance={'result_name': plan.name, 'experiment_revision': {'revision':'source-revision'}})
    for item in (plan, manifest):
        project.add_item(item)
        record_publication(project, item)
    before = project.to_dict()
    _, source = selected_plan(project, validate_publications(project), plan, 'check', None)
    source.update(job=manifest.name, step=None, revision='source-revision')
    descriptor = {'type':'ScheduleCandidate', 'name':'my-plan', 'from_run':source,
                  'changes':[{'action_id':'integration', 'patch':{'start_s':60., 'locked':True}}]}
    with MissionPlanner(project,plugins=()) as planner:
        derived = planner.configure(project,entity=descriptor)
        assert derived.status=='DRAFT' and derived.actions[0].locked and derived.actions[0].start_s==60
        assert project.get_item(plan.name).actions[0].start_s==50
        with MissionPlanner(MissionProject.from_dict(before),plugins=()) as independent:
            assert not independent.replay(planner.journal).failed
            assert independent.project.get_item('my-plan').to_dict()==derived.to_dict()
        invalid = deepcopy(descriptor)
        invalid['from_run']['publication_sha256']='0'*64
        with pytest.raises(HandlerError,match='CALENDAR_SOURCE_INVALID'):
            planner.configure(project, entity=invalid)
        with pytest.raises(HandlerError,match='CONFIG_TYPE_FORBIDDEN'):
            planner.configure(project,entity=derived.to_dict() | {'name':'manufactured','status':'FEASIBLE'})
        with pytest.raises(HandlerError,match='LOCKED_PLAN'):
            planner.edit(derived,changes=[{'action_id':'integration','patch':{'locked':False}}])
