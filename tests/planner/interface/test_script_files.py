"""One name for a local project input, an immutable job input and a separate output."""
import hashlib
import json

import httpx
import pytest

from planner.client import script
from planner.client.remote import RemotePlanner
from planner.errors import PlannerError
from planner.storage.local_project_store import artifact_reference

NAME = 'сеанс/экран.vtk'
MESH = b'# vtk DataFile Version 3.0\nshape\nBINARY\n' + bytes(range(256)) * 3000


def test_local_input_and_output_cannot_escape_or_overwrite_each_other(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv('APS_SCRIPT_CONTEXT', raising=False)
    mesh = tmp_path / 'inputs' / NAME
    mesh.parent.mkdir(parents=True)
    mesh.write_bytes(MESH)
    assert script.input_path(NAME) == mesh
    target = script.output_path(NAME)
    target.write_bytes(b'changed')
    assert target == tmp_path / 'outputs' / NAME and mesh.read_bytes() == MESH
    (tmp_path / 'outputs/linked').hardlink_to(mesh)
    with pytest.raises(PlannerError, match='PATH_UNSAFE'):
        script.output_path('linked')
    for lookup in (script.input_path, script.output_path):
        for path in ('', '.', '..', '../out', '/tmp/t', 'a//b', 'a/./b', 'C:/x', 'a\\b', 'a/../b'):
            with pytest.raises(PlannerError, match='PATH_UNSAFE'):
                lookup(path)
    (tmp_path / 'outputs/link').symlink_to(mesh.parent)
    (tmp_path / 'inputs').rename(tmp_path / 'moved')
    (tmp_path / 'inputs').symlink_to(tmp_path / 'moved')
    with pytest.raises(PlannerError, match='PATH_UNSAFE'):
        script.input_path(NAME)
    with pytest.raises(PlannerError, match='PATH_UNSAFE'):
        script.output_path('link/экран.vtk')


def test_worker_uses_named_files_and_checks_the_bytes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    context = tmp_path / 'context.json'
    mesh = tmp_path / 'artifact'
    mesh.write_bytes(MESH)
    ref = artifact_reference(hashlib.sha256(MESH).hexdigest(), len(MESH),
                             role='script-output', media_type='application/octet-stream')
    target = tmp_path / 'outputs' / 'nested/changed.vtk'
    context.write_text(json.dumps({'inputs': {NAME: str(mesh)}, 'input_refs': {NAME: ref.to_dict()},
                                   'results': {NAME: {'payloads': {}}}, 'outputs': {NAME: str(target)}}))
    monkeypatch.setenv('APS_SCRIPT_CONTEXT', str(context))
    assert script.input_path(NAME).read_bytes() == MESH
    script.output_path(NAME).write_bytes(b'changed')
    assert target.read_bytes() == b'changed' and mesh.read_bytes() == MESH
    (tmp_path / 'inputs').mkdir()
    (tmp_path / 'inputs/local').write_bytes(MESH)
    for lookup in (script.input_path, script.output_path):
        with pytest.raises(PlannerError):
            lookup('local')
    mesh.write_bytes(MESH[::-1])
    with pytest.raises(PlannerError, match='JOB_INPUT_CHANGED'):
        script.input_path(NAME)


def test_binary_result_requires_input_path(tmp_path, monkeypatch):
    context = tmp_path / 'context.json'
    context.write_text(json.dumps({'inputs': {'a': 'not-opened'}, 'results': {'a': {'payloads': {}}},
                                   'input_refs': {'a': {'role': 'script-output', 'media_type': 'image/png'}}}))
    monkeypatch.setenv('APS_SCRIPT_CONTEXT', str(context))
    with pytest.raises(PlannerError, match='input_path'):
        script.read_result('a')


def test_qualified_project_filename_and_conditional_replace(tmp_path):
    sent = []
    def upload(request):
        body = request.read()
        sent.append(dict(request.url.params))
        reference = artifact_reference(hashlib.sha256(body).hexdigest(), len(body),
                                       role='project-input', media_type='application/octet-stream')
        assert request.url.path.endswith('/inputs/' + reference.sha256)
        return httpx.Response(200, json=reference.to_dict())

    local = tmp_path / 'screen.vtk'
    local.write_bytes(MESH)
    with RemotePlanner('https://aps.invalid', project_id='test', token='test',
                       transport=httpx.MockTransport(upload)) as remote:
        old = remote.upload_file(local, filename=NAME)
        local.write_bytes(b'new')
        new = remote.upload_file(local, filename=NAME, replace=old)
        assert remote.upload_file(local) == new
    assert sent == [{'filename': NAME, 'size_bytes': str(len(MESH))},
                    {'filename': NAME, 'size_bytes': '3', 'replace_sha256': old.sha256},
                    {'filename': local.name, 'size_bytes': '3'}]
