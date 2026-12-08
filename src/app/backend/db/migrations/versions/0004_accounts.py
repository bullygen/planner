"""Accounts and scoped credentials use the shared service database."""

import sqlalchemy as sa
from alembic import op

revision = '0004_accounts'
down_revision = '0003_submissions'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('auth_control', sa.Column('id', sa.Integer(), primary_key=True), sa.Column('key_digest', sa.Text()))
    op.execute(sa.text('INSERT INTO auth_control (id) VALUES (1)'))
    op.create_table('accounts', sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('username', sa.Text(), nullable=False, unique=True), sa.Column('password_hash', sa.Text(), nullable=False),
        sa.Column('role', sa.Text(), nullable=False), sa.Column('active', sa.Integer(), nullable=False),
        sa.Column('deleted', sa.Integer(), nullable=False), sa.Column('created', sa.Float(), nullable=False),
        sa.Column('auth_epoch', sa.BigInteger(), nullable=False))
    op.create_table('auth_sessions', sa.Column('token_hash', sa.Text(), primary_key=True),
        sa.Column('account_id', sa.Text(), sa.ForeignKey('accounts.id'), nullable=False),
        sa.Column('auth_epoch', sa.BigInteger(), nullable=False), sa.Column('created', sa.Float(), nullable=False),
        sa.Column('accessed', sa.Float(), nullable=False), sa.Column('expires', sa.Float(), nullable=False))
    op.create_table('auth_attempts', sa.Column('bucket', sa.Text(), primary_key=True),
        sa.Column('failures', sa.Integer(), nullable=False), sa.Column('blocked_until', sa.Float(), nullable=False),
        sa.Column('last_attempt', sa.Float(), nullable=False))
    op.create_table('auth_audit', sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('timestamp', sa.Float(), nullable=False), sa.Column('actor', sa.Text(), nullable=False),
        sa.Column('actor_id', sa.Text()), sa.Column('action', sa.Text(), nullable=False), sa.Column('target', sa.Text()),
        sa.Column('outcome', sa.Text(), nullable=False), sa.Column('legacy_id', sa.Integer()))
    op.create_table('auth_tokens', sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('token_hash', sa.Text(), nullable=False, unique=True),
        sa.Column('account_id', sa.Text(), sa.ForeignKey('accounts.id'), nullable=False),
        sa.Column('auth_epoch', sa.BigInteger(), nullable=False), sa.Column('project_id', sa.Text(), nullable=False),
        sa.Column('scopes', sa.Text(), nullable=False), sa.Column('audience', sa.Text(), nullable=False),
        sa.Column('agent_id', sa.Text()), sa.Column('created', sa.Float(), nullable=False),
        sa.Column('expires', sa.Float(), nullable=False), sa.Column('revoked', sa.Integer(), nullable=False))
    op.create_table('auth_migrations', sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('source_digest', sa.Text(), nullable=False), sa.Column('created', sa.Float(), nullable=False),
        sa.Column('counts', sa.Text(), nullable=False))
    op.create_index('auth_tokens_owner', 'auth_tokens', ['account_id', 'created'])


def downgrade():
    raise RuntimeError('Restore a verified backup; account identities and revocations must be retained')
