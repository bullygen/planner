"""Optional HTTP access to the same private project files and receipts used by the IDE."""

from dataclasses import dataclass, field
import uuid

from planner.client.remote import JobHandle, RemoteError, RemotePlanner, _identifier, _outside_job


@dataclass(frozen=True)
class WorkspaceHandle:
    """Address a personal workspace. File versions and project revisions are supplied explicitly."""

    client: RemotePlanner = field(repr=False, compare=False)
    workspace_id: str
    branch_id: str

    @property
    def _base(self):
        return '/workspaces/' + _identifier(self.workspace_id)

    def _write(self, path, body, key):
        return self.client._request('POST', self._base + path, body=body,
                                    request_key=uuid.uuid4().hex if key is None else key)

    def state(self):
        state = self.client._request('GET', self._base)
        if (state.get('id'), state.get('project_id'), state.get('branch_id')) != (
                self.workspace_id, self.client.project_id, self.branch_id):
            raise RemoteError('REMOTE_WORKSPACE_MISMATCH', 'Ответ не принадлежит выбранной рабочей области')
        return state

    def read_file(self, path):
        return self.client._request('GET', self._base + '/file', params={'path': path})

    def save_files(self, version, changes, *, request_key=None):
        """Publish one private Git edit. A null file value deletes that path."""
        return self._write('/files', {'version': version, 'changes': changes}, request_key)

    def draft(self, request_id):
        return self.client._request('GET', self._base + '/drafts/' + _identifier(request_id))

    def validate(self, version, base_revision, *, bindings=None):
        return self.client._request('POST', self._base + '/validate', body={
            'version': version, 'base_revision': base_revision, 'bindings': {} if bindings is None else bindings})

    def apply_workflow(self, version, base_revision, graph_name, *, bindings=None, request_key=None):
        return self._write('/apply', {'version': version, 'base_revision': base_revision, 'graph_name': graph_name,
                                      'bindings': {} if bindings is None else bindings}, request_key)

    def preview_merge(self, version, target_revision, target_graph, *, request_key=None):
        return self._write('/merges', {'version': version, 'target_revision': target_revision,
                                      'target_graph': target_graph}, request_key)

    def merge_file(self, merge_id, path):
        return self.client._request('GET', self._base + '/merges/' + _identifier(merge_id) + '/file',
                                    params={'path': path})

    def apply_merge(self, version, merge_id, resolutions, *, request_key=None):
        return self._write('/merges/' + _identifier(merge_id) + '/apply',
                           {'version': version, 'resolutions': resolutions}, request_key)

    def apply_script(self, version, base_revision, name, configuration, *, request_key=None):
        """Freeze explicitly listed files and the RunScript contract without executing them."""
        return self._write('/scripts', {'version': version, 'base_revision': base_revision, 'name': name,
                                        'configuration': configuration}, request_key)

    def generator(self, base_revision, object_name):
        return self.client._request('GET', self._base + '/generator',
                                    params={'base_revision': base_revision, 'object_name': object_name})

    def preview_preparation(self, version, base_revision, job_id, output_name, *, request_key=None):
        return self._write('/preparations', {'version': version, 'base_revision': base_revision,
                                            'job_id': job_id, 'output_name': output_name}, request_key)

    def accept_preparation(self, version, preview_id, *, request_key=None):
        return self._write('/preparations/' + _identifier(preview_id) + '/apply', {'version': version}, request_key)

    def _submit(self, path, body, key):
        _outside_job()
        key = uuid.uuid4().hex if key is None else key
        receipt = self._write(path, body, key)
        return JobHandle(self.client, _identifier(receipt['job_id']), _identifier(receipt['revision']), key)

    def submit_pipeline(self, version, *, bindings=None, compute_budget=None, environment=None, request_key=None):
        """Enqueue the accepted workspace graph; the coordinator pins the revision and code."""
        return self._submit('/jobs', {'version': version, 'bindings': {} if bindings is None else bindings,
                                      'budget': compute_budget, 'environment': environment}, request_key)

    def submit_script(self, version, script_request, *, compute_budget=None, environment, request_key=None):
        return self._submit('/scripts/jobs', {'version': version, 'script_request': script_request,
                                             'budget': compute_budget, 'environment': environment}, request_key)
