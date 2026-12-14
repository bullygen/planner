from aps_app.db.database import Database, upgrade_schema
from aps_app.db.schema import auth_tokens
from sqlalchemy import select, text

def test_migration_preserves_independent_token_rows(tmp_path):
    database = Database.sqlite(tmp_path / 'old.sqlite', migrate=False)
    with database.transaction(write=True) as connection:
        upgrade_schema(connection, '0012_revision_receipts')
        connection.execute(text("INSERT INTO accounts (id,username,password_hash,role,active,deleted,created,auth_epoch) VALUES ('u','legacy','unused-fixture-hash','viewer',1,0,10,3)"))
        connection.execute(text("INSERT INTO service_projects (id,title,owner,event_cursor,ready) VALUES ('p','Legacy','u',0,1)"))
        connection.execute(text("INSERT INTO auth_tokens (id,token_hash,account_id,auth_epoch,project_id,scopes,audience,created,expires,revoked) VALUES ('t','digest','u',3,'p','[\"read\"]','aps-api-v1',10,20,0)"))
    database.migrate()
    with database.transaction() as connection:
        row = connection.execute(select(auth_tokens)).mappings().one()
        assert row['parent_session_hash'] is None and row['token_hash'] == 'digest'
        assert row['auth_epoch'] == 3 and row['audience'] == 'aps-api-v1' and row['revoked'] == 0
    database.close()
