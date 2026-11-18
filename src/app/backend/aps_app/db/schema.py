"""Service tables; no parallel ORM for the physical MSB ontology."""

from sqlalchemy import BigInteger, Column, Float, Integer, MetaData, String, Table, Text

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
                      Column('execution_kind', Text, nullable=False))
job_envelopes = Table('job_envelopes', metadata, Column('job_id', Text, primary_key=True),
    Column('sha256', Text, nullable=False), Column('idempotency_key', Text, nullable=False))
job_leases = Table('job_leases', metadata, Column('job_id', Text, primary_key=True),
    Column('generation', BigInteger, nullable=False), Column('deadline', Float), Column('heartbeat', Float))

# A version of the service schema, not a scientific format or MSB type registry.
SERVICE_REVISION = '0001_queue'
