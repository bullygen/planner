"""Replay a published calendar revision with only its recorded MSB/CAS inputs."""

import argparse
import json
from pathlib import Path
import sqlite3
import tempfile

from planner import MissionPlanner
from planner.domain import ArtifactRef, MissionProject
from planner.domain.jobs.publications import validate_publications
from planner.storage.local_project_store import ProjectStore


def verify(data, receipt, output):
    case = json.loads(receipt.read_text())
    project_id = case['project']
    original = ProjectStore(data)
    with sqlite3.connect(data/'system/jobs.sqlite') as db:
        def revision(key):
            row = db.execute('SELECT snapshot_ref,journal_ref,parent_id FROM experiment_revisions WHERE project_id=? AND id=?',
                             (project_id,key)).fetchone()
            assert row is not None
            return row
        def load(raw):
            return json.loads(original.read_artifact(project_id,ArtifactRef.from_dict(json.loads(raw))))
        after, journal, parent = revision(case['revision'])
        before = load(revision(parent)[0])
        expected = load(after)
        entries = load(journal)
    saved = expected['items']['calendar-accepted']['provenance']['calendar_replay']
    capsule = ArtifactRef.from_dict(saved['snapshot'])
    source = MissionProject.from_dict(json.loads(original.read_artifact(project_id,capsule)))
    verified = validate_publications(source)
    with tempfile.TemporaryDirectory() as tmp:
        store = ProjectStore(tmp)
        store.create(project_id)
        source.name = project_id
        store.save(project_id,source)
        for raw in saved['artifacts']:
            ref = ArtifactRef.from_dict(raw)
            actual = store.put_artifact_file(project_id, original.project_path(project_id)/ref.relative_path,
                                              role=ref.role,media_type=ref.media_type)
            assert actual.sha256 == ref.sha256 and actual.size_bytes == ref.size_bytes
        fresh = MissionProject.from_dict(before)
        with MissionPlanner(fresh, artifact_store=store) as planner:
            result=planner.replay(entries)
            assert not result.failed and fresh.to_dict()==expected
            assert store.read_artifact(project_id,capsule)==original.read_artifact(project_id,capsule)
    output.write_text(json.dumps({'status':'PASS','revision':case['revision'],'source_revision':parent,
        'recorded_input_sha256':capsule.sha256,'sealed_objects':sorted(verified),'copied_refs':len(saved['artifacts']),
        'separate_project_store':True,'source_snapshot_unchanged':load(after)==expected,
        'operations':len(entries) if isinstance(entries,list) else len(entries.get('entries',[]))}, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('fixture', type=Path)
    parser.add_argument('receipt', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    verify(args.fixture/'data',args.receipt,args.output)
