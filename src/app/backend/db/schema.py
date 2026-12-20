"""Service tables; no parallel ORM for the physical MSB ontology."""

from sqlalchemy import BigInteger, Column, Float, ForeignKey, Index, Integer, LargeBinary, MetaData, String, Table, Text

metadata = MetaData()
jobs = Table('jobs', metadata,
    Column('id', Text, primary_key=True), Column('project_id', Text, nullable=False),
    Column('operation', Text, nullable=False), Column('object_name', Text, nullable=False),
    Column('attributes', Text, nullable=False), Column('owner', Text, nullable=False),
    Column('status', Text, nullable=False), Column('requested', Text), Column('token', Text),
    Column('progress', Text, nullable=False), Column('error', Text), Column('created_at', Text, nullable=False),
    Column('updated_at', Text, nullable=False), Column('fingerprint', Text, nullable=False),
    Column('result_name', Text), Column('pid', Integer))
job_execution = Table('job_execution', metadata, Column('job_id', Text, primary_key=True),
                      Column('execution_kind', Text, nullable=False), Column('version', BigInteger, nullable=False, server_default='0'))
job_envelopes = Table('job_envelopes', metadata, Column('job_id', Text, primary_key=True),
    Column('sha256', Text, nullable=False), Column('idempotency_key', Text, nullable=False))
job_leases = Table('job_leases', metadata, Column('job_id', Text, primary_key=True),
    Column('generation', BigInteger, nullable=False), Column('deadline', Float), Column('heartbeat', Float),
    Column('executor_stopped_at', Text), Column('stop_receipt', Text))

# A version of the service schema, not a scientific format or MSB type registry.
SERVICE_REVISION = '0026_mcp'
version = Table('alembic_version', MetaData(), Column('version_num', String(32), primary_key=True))

resource_control = Table('resource_control', metadata, Column('id', Integer, primary_key=True))
resource_pools = Table('resource_pools', metadata, Column('id', Text, primary_key=True),
    Column('revision', BigInteger, nullable=False), Column('enabled', Integer, nullable=False),
    Column('capacity', Text, nullable=False), Column('kinds', Text, nullable=False), Column('environments', Text, nullable=False),
    Column('executor', Text, nullable=False, server_default='process'))
resource_quotas = Table('resource_quotas', metadata, Column('scope', Text, primary_key=True),
    Column('subject', Text, primary_key=True), Column('revision', BigInteger, nullable=False), Column('capacity', Text, nullable=False))
job_resource_requests = Table('job_resource_requests', metadata,
    Column('job_id', Text, primary_key=True), Column('document', Text, nullable=False))
resource_reservations = Table('resource_reservations', metadata,
    Column('job_id', Text, primary_key=True), Column('generation', BigInteger, primary_key=True),
    Column('pool_id', Text, nullable=False), Column('pool_revision', BigInteger, nullable=False),
    Column('owner', Text, nullable=False), Column('project_id', Text, nullable=False),
    Column('cpu_count', BigInteger, nullable=False), Column('rss_bytes', BigInteger, nullable=False),
    Column('created_at', Text, nullable=False), Column('released_at', Text), Column('stop_receipt', Text))
resource_waits = Table('resource_waits', metadata, Column('job_id', Text, primary_key=True),
    Column('reason', Text, nullable=False), Column('checked_at', Float, nullable=False))

environment_manifests = Table('environment_manifests', metadata,
    Column('digest', Text, primary_key=True), Column('document', Text, nullable=False))
compute_environments = Table('compute_environments', metadata,
    Column('id', Text, primary_key=True), Column('label', Text, nullable=False),
    Column('manifest_digest', Text, nullable=False), Column('revision', BigInteger, nullable=False),
    Column('enabled', Integer, nullable=False))

projects = Table('service_projects', metadata,
    Column('id', Text, primary_key=True), Column('title', Text, nullable=False),
    Column('title_folded', Text, nullable=False, server_default=''),
    Column('owner', Text, nullable=False), Column('event_cursor', BigInteger, nullable=False),
    Column('ready', Integer, nullable=False), Column('public_revision', Text),
    Column('visibility_version', BigInteger, nullable=False, server_default='0'))
members = Table('project_members', metadata,
    Column('project_id', Text, primary_key=True), Column('user_id', Text, primary_key=True),
    Column('policy', Text, nullable=False))
branches = Table('project_branches', metadata,
    Column('project_id', Text, primary_key=True), Column('id', Text, primary_key=True),
    Column('head_revision', Text, nullable=False), Column('owner', Text, nullable=False),
    Column('protected', Integer, nullable=False), Column('base_revision', Text), Column('request_key', Text))
Index('ix_branch_request_key', branches.c.project_id, branches.c.owner, branches.c.request_key, unique=True)
project_forks = Table('project_forks', metadata,
    Column('source', Text, primary_key=True), Column('actor', Text, primary_key=True), Column('request_key', Text, primary_key=True),
    Column('source_revision', Text, nullable=False), Column('target', Text, nullable=False, unique=True), Column('revision', Text))
reviews = Table('project_reviews', metadata,
    Column('id', Text, primary_key=True), Column('project_id', Text, nullable=False),
    Column('author', Text, nullable=False), Column('source_branch', Text, nullable=False),
    Column('source_revision', Text, nullable=False), Column('base_revision', Text, nullable=False),
    Column('title', Text, nullable=False), Column('created_at', Text, nullable=False),
    Column('status', Text, nullable=False), Column('reviewer', Text), Column('decided_at', Text),
    Column('decision_note', Text), Column('decision_hash', Text), Column('target_revision', Text), Column('result_revision', Text))
Index('ix_review_project', reviews.c.project_id, reviews.c.created_at)
project_inputs = Table('project_inputs', metadata,
    Column('generation', Integer, nullable=False, server_default='0'),
    Column('project_id', Text, primary_key=True), Column('sha256', Text, primary_key=True),
    Column('filename', Text, nullable=False), Column('reference', Text, nullable=False), Column('created_by', Text, nullable=False))
Index('ix_input_name', project_inputs.c.project_id, project_inputs.c.filename, project_inputs.c.generation)
revisions = Table('experiment_revisions', metadata,
    Column('project_id', Text, primary_key=True), Column('id', Text, primary_key=True),
    Column('parent_id', Text), Column('author', Text, nullable=False),
    Column('snapshot_ref', Text, nullable=False), Column('journal_ref', Text),
    Column('source_refs', Text, nullable=False, server_default='{}'),
    Column('prepared_refs', Text, nullable=False, server_default='{}'),
    Column('model_inputs_ref', Text),
    Column('fingerprint', Text, nullable=False), Column('created_at', Text, nullable=False))
drafts = Table('project_drafts', metadata,
    Column('id', Text, primary_key=True), Column('project_id', Text, nullable=False),
    Column('branch_id', Text, nullable=False), Column('user_id', Text, nullable=False),
    Column('base_revision', Text, nullable=False), Column('payload', Text, nullable=False),
    Column('status', Text, nullable=False), Column('error_code', Text), Column('request_key', Text),
    Column('request_hash', Text), Column('response', Text))
Index('ix_configuration_request_key', drafts.c.project_id, drafts.c.user_id, drafts.c.request_key, unique=True)
events = Table('project_events', metadata,
    Column('project_id', Text, primary_key=True), Column('cursor', BigInteger, primary_key=True),
    Column('kind', Text, nullable=False), Column('branch_id', Text), Column('revision', Text),
    Column('run_id', Text), Column('entity_ref', Text), Column('payload', Text, nullable=False, server_default='{}'))
submissions = Table('project_submissions', metadata,
    Column('project_id', Text, primary_key=True), Column('user_id', Text, primary_key=True),
    Column('request_key', Text, primary_key=True), Column('request_hash', Text, nullable=False),
    Column('job_id', Text, nullable=False, unique=True), Column('branch_id', Text, nullable=False),
    Column('revision', Text, nullable=False))
job_notifications = Table('job_notifications', metadata,
    Column('id', Text, primary_key=True), Column('project_id', Text, nullable=False),
    Column('job_id', Text, nullable=False), Column('version', BigInteger, nullable=False),
    Column('branch_id', Text, nullable=False), Column('revision', Text, nullable=False),
    Column('status', Text, nullable=False), Column('requested', Text))
job_commands = Table('job_commands', metadata,
    Column('project_id', Text, primary_key=True), Column('user_id', Text, primary_key=True),
    Column('request_key', Text, primary_key=True), Column('request_hash', Text, nullable=False),
    Column('job_id', Text, nullable=False), Column('response', Text, nullable=False))

auth_control = Table('auth_control', metadata,
    Column('id', Integer, primary_key=True), Column('key_digest', Text), Column('local_key', LargeBinary))
installation_settings = Table('installation_settings', metadata, Column('name', Text, primary_key=True), Column('value', Text))
accounts = Table('accounts', metadata,
    Column('id', Text, primary_key=True), Column('username', Text, nullable=False, unique=True),
    Column('password_hash', Text, nullable=False), Column('role', Text, nullable=False),
    Column('active', Integer, nullable=False), Column('deleted', Integer, nullable=False),
    Column('created', Float, nullable=False), Column('auth_epoch', BigInteger, nullable=False))
auth_sessions = Table('auth_sessions', metadata,
    Column('token_hash', Text, primary_key=True), Column('account_id', Text, ForeignKey('accounts.id'), nullable=False),
    Column('auth_epoch', BigInteger, nullable=False), Column('created', Float, nullable=False),
    Column('accessed', Float, nullable=False), Column('expires', Float, nullable=False))
session_projects = Table('session_projects', metadata,
    Column('session', Text, ForeignKey('auth_sessions.token_hash', ondelete='CASCADE'), primary_key=True),
    Column('tab', Text, primary_key=True), Column('project_id', Text, nullable=False),
    Column('expires', Float, nullable=False))
auth_attempts = Table('auth_attempts', metadata,
    Column('bucket', Text, primary_key=True), Column('failures', Integer, nullable=False),
    Column('blocked_until', Float, nullable=False), Column('last_attempt', Float, nullable=False))
auth_audit = Table('auth_audit', metadata,
    Column('id', Integer, primary_key=True, autoincrement=True), Column('timestamp', Float, nullable=False),
    Column('actor', Text, nullable=False), Column('actor_id', Text), Column('action', Text, nullable=False),
    Column('target', Text), Column('outcome', Text, nullable=False), Column('legacy_id', Integer))
auth_tokens = Table('auth_tokens', metadata,
    Column('id', Text, primary_key=True), Column('token_hash', Text, nullable=False, unique=True),
    Column('account_id', Text, ForeignKey('accounts.id'), nullable=False), Column('auth_epoch', BigInteger, nullable=False),
    Column('project_id', Text, nullable=False), Column('scopes', Text, nullable=False),
    Column('audience', Text, nullable=False), Column('agent_id', Text), Column('parent_session_hash', Text),
    Column('created', Float, nullable=False), Column('expires', Float, nullable=False),
    Column('revoked', Integer, nullable=False))
auth_migrations = Table('auth_migrations', metadata,
    Column('id', Text, primary_key=True), Column('source_digest', Text, nullable=False),
    Column('created', Float, nullable=False), Column('counts', Text, nullable=False))

doc_requests = Table('doc_requests', metadata,
    Column('id', Text, primary_key=True), Column('project_id', Text, nullable=False),
    Column('user_id', Text, nullable=False), Column('request_key', Text, nullable=False),
    Column('request_hash', Text, nullable=False), Column('payload', Text, nullable=False),
    Column('status', Text, nullable=False), Column('commit_sha', Text),
    Column('sync_status', Text, nullable=False), Column('error_code', Text),
    Column('created_at', Float, nullable=False))
doc_remotes = Table('doc_remotes', metadata,
    Column('project_id', Text, primary_key=True), Column('url', Text, nullable=False),
    Column('branch', Text, nullable=False), Column('revision', BigInteger, nullable=False),
    Column('allow_local', Integer, nullable=False), Column('synced_head', Text))

workspaces = Table('code_workspaces', metadata,
    Column('id', Text, primary_key=True), Column('project_id', Text, nullable=False),
    Column('branch_id', Text, nullable=False), Column('user_id', Text, nullable=False),
    Column('base_revision', Text, nullable=False), Column('head_commit', Text, nullable=False),
    Column('version', BigInteger, nullable=False), Column('graph_name', Text, nullable=False),
    Column('applied_revision', Text, nullable=False), Column('applied_source_hash', Text, nullable=False),
    Column('selection_id', Text),
    Column('created_at', Float, nullable=False), Column('updated_at', Float, nullable=False))
workspace_requests = Table('workspace_requests', metadata,
    Column('id', Text, primary_key=True), Column('workspace_id', Text, nullable=False),
    Column('user_id', Text, nullable=False), Column('request_key', Text, nullable=False),
    Column('request_hash', Text, nullable=False), Column('payload', Text, nullable=False),
    Column('status', Text, nullable=False), Column('response', Text), Column('created_at', Float, nullable=False))
workspace_runs = Table('workspace_runs', metadata,
    Column('job_id', Text, primary_key=True), Column('workspace_id', Text, nullable=False),
    Column('code_commit', Text, nullable=False), Column('source_ref', Text, nullable=False))

mcp_connections = Table('mcp_connections', metadata,
    Column('id', Text, ForeignKey('auth_tokens.id', ondelete='CASCADE'), primary_key=True),
    Column('name', Text), Column('last_used', Float), Column('connected_at', Float),
    Column('context_at', Float), Column('context_trace_id', Text), Column('oauth', Integer, nullable=False))

mcp_requests = Table('mcp_requests', metadata,
    Column('id', Text, primary_key=True), Column('request_hash', Text, nullable=False),
    Column('expires', Float), Column('response', Text))
Index('ix_mcp_expiry', mcp_requests.c.expires)

Index('auth_tokens_owner', auth_tokens.c.account_id, auth_tokens.c.created)
Index('ix_workspace_owner_branch', workspaces.c.project_id, workspaces.c.branch_id, workspaces.c.user_id, unique=True)
Index('ix_doc_request_key', doc_requests.c.project_id, doc_requests.c.user_id, doc_requests.c.request_key, unique=True)
Index('job_notifications_project', job_notifications.c.project_id, job_notifications.c.job_id, job_notifications.c.version, unique=True)
Index('jobs_dispatch', jobs.c.status, jobs.c.created_at)
Index('ix_reservations_pool', resource_reservations.c.pool_id, resource_reservations.c.released_at)
Index('ix_workspace_request_key', workspace_requests.c.workspace_id, workspace_requests.c.user_id,
      workspace_requests.c.request_key, unique=True)
