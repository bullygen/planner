"""Локальный CLI: тот же проект, MSB operations и durable worker, что у web adapter."""

import argparse
import getpass
import json
import os
import sys
import time
from pathlib import Path

from planner.storage.layout import default_root
from planner.errors import PlannerError


def output(value):
    """Машиночитаемый stdout, человеческие сообщения и ошибки — stderr."""
    print(json.dumps(value.to_dict() if hasattr(value, "to_dict") else value, ensure_ascii=False, indent=2))


def parser():
    """Аргументы path являются локальными параметрами оператора, не входом browser config."""
    root = argparse.ArgumentParser(description="Планировщик научных экспериментов")
    root.add_argument("--data-root", type=Path, default=default_root())
    sub = root.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="Веб-сервер; вычисления выполняют отдельные workers")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--tls-cert", type=Path)
    serve.add_argument("--tls-key", type=Path)
    serve.add_argument("--proxy-trusted-ips", default="127.0.0.1", help="Только адреса доверенного TLS proxy")
    worker = sub.add_parser("worker", help="CPU очередь с отдельным процессом на расчёт")
    worker.add_argument("--kind", choices=("worker", "trainer"), default="worker")
    worker.add_argument("--once", action="store_true")
    worker.add_argument('--pool', help='ID зарегистрированного ресурсного пула этого worker')
    worker.add_argument('--executor', choices=('connected', 'offline-process', 'podman'), default='connected',
        help='offline-process: установленный локальный job без БД; только доверенный код, не sandbox')
    worker.add_argument('--launcher-config', help='Серверный JSON profile/key/policy для podman executor')
    layout = sub.add_parser('storage-migrate', help='Перенести остановленное локальное хранилище в каталог --data-root')
    layout.add_argument('--source', required=True, type=Path)
    metadata_transfer = sub.add_parser('metadata-migrate', help='Проверить перенос SQLite в PostgreSQL из APS_DATABASE_URL')
    metadata_transfer.add_argument('--source', required=True, type=Path)
    metadata_transfer.add_argument('--apply', action='store_true')
    metadata_transfer.add_argument('--expected-digest', help='Отпечаток исходной базы из dry-run')
    bootstrap = sub.add_parser("bootstrap-admin", help="Создать первую учётную запись администратора")
    bootstrap.add_argument("--username", default="admin")
    bootstrap.add_argument("--password-file", type=Path, help="Файл секрета; без параметра используется getpass")
    migration = sub.add_parser('auth-migrate', help='Проверить перенос старой auth.sqlite в общую базу')
    migration.add_argument('--apply', action='store_true', help='Создать проверенный backup и принять перенос')
    migration.add_argument('--expected-digest', help='Закреплённый source_digest из dry-run')
    environment = sub.add_parser('environment-export', help='Manifest установленного окружения и каталога операций')
    environment.add_argument('--output', type=Path, required=True)
    environment.add_argument('--image-ref', help='Образ name@sha256:digest, в котором выполнен экспорт')
    environment.add_argument('--allow-checkout', action='store_true', help='Явный локальный профиль разработки вместо установленного wheel')
    publish = sub.add_parser('environment-publish', help='Зарегистрировать в базе APS проверенный manifest окружения')
    publish.add_argument('identifier')
    publish.add_argument('--manifest', type=Path, required=True)
    publish.add_argument('--expected-revision', type=int, default=0)
    publish.add_argument('--label')
    sub.add_parser('resources', help='Пулы, квоты и действующие reservations CPU/RAM')
    pool = sub.add_parser('resource-pool', help='Настроить ресурсный пул из JSON с expected_revision')
    pool.add_argument('pool_id')
    pool.add_argument('--config', type=Path, required=True)
    quota = sub.add_parser('resource-quota', help='Настроить общую квоту пользователя или проекта')
    quota.add_argument('scope', choices=('user', 'project'))
    quota.add_argument('subject')
    quota.add_argument('--config', type=Path, required=True)
    indexing = sub.add_parser('resources-index', help='Проверить индекс ресурсов прежних JobEnvelope')
    indexing.add_argument('--apply', action='store_true')
    recovery = sub.add_parser('resource-recover', help='Проверить локальные orphan attempts без запуска новых jobs')
    recovery.add_argument('--pool', help='Ресурсный пул этого хоста')
    launch = sub.add_parser('launcher-plan', help='Проверить подписанный запрос и подготовить argv; контейнер не запускается')
    launch.add_argument('--policy', type=Path, required=True)
    launch.add_argument('--packet', type=Path, required=True)
    launch.add_argument('--key-file', type=Path, required=True)
    sub.add_parser("catalogue", help="Публичные типы, поля, операции и движки")
    scenario = sub.add_parser('scenario', help='Запустить собственный вход и граф MSB через общую очередь')
    scenario.add_argument('workflow_name', help='Подпись опыта или имя учебного входа')
    scenario.add_argument('workflow_arguments', nargs=argparse.REMAINDER,
                          help='Параметры маршрута; после имени можно передать --help')
    sub.add_parser("projects", help="Список сохранённых проектов")
    create = sub.add_parser("create", help="Новый проект")
    create.add_argument("project_id")
    create.add_argument("--title", default="Научный эксперимент")
    demo = sub.add_parser("demo", help="Добавить явно синтетическую учебную задачу")
    demo.add_argument("project_id")
    demo.add_argument("--scenario", help="Имя установленного примера из catalogue")
    demo.add_argument("--options", default="{}", help="JSON параметров фабрики примера")
    demo.add_argument("--seed", type=int, default=42)
    run = sub.add_parser("run", help="Поставить операцию в очередь; --wait запускает локальный worker")
    run.add_argument("project_id")
    run.add_argument("operation")
    run.add_argument("object_name")
    run.add_argument("--attributes", type=Path, help="JSON параметров операции")
    run.add_argument("--wait", action="store_true")
    run.add_argument('--dry-run', action='store_true', help='Проверить общий контракт без постановки в очередь')
    sub.add_parser("jobs", help="Состояние очереди")
    control = sub.add_parser("job", help="Пауза, продолжение или отмена")
    control.add_argument("job_id")
    control.add_argument("action", choices=("pause", "resume", "cancel"))
    for name, description in (("export", "Экспорт с SHA-256"), ("import", "Импорт в новый каталог")):
        command = sub.add_parser(name, help=description)
        command.add_argument("project_id")
        command.add_argument("bundle", type=Path)
    clone = sub.add_parser("clone", help="Копия переносимого проекта")
    clone.add_argument("project_id")
    clone.add_argument("new_id")
    verify = sub.add_parser("verify", help="Проверить граф проекта и артефакты")
    verify.add_argument("project_id")
    replay = sub.add_parser("replay", help="Повторить журнал расчёта в отдельном проекте")
    replay.add_argument("project_id")
    replay.add_argument("run_id")
    replay.add_argument("--new-id", required=True)
    replay.add_argument("--allow-version-change", action="store_true", help="Явный новый опыт с изменённой реализацией")
    return root


def main(argv=None):
    """Ошибки CLI сохраняют код причины; credentials не передаются как argv."""
    args = parser().parse_args(argv)
    os.environ["MISSION_PLANNER_DATA"] = str(args.data_root.resolve())
    try:
        return dispatch(args)
    except (PlannerError, FileNotFoundError, FileExistsError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(2) from error


def dispatch(args):
    """CLI адаптирует транспорт, а не реализует вторую копию вычислительного workflow."""
    if args.command == 'storage-migrate':
        from aps_app.deploy.storage import migrate
        output(migrate(args.source, args.data_root))
        return
    if args.command == 'scenario':
        from aps_app.jobs.scenario_runner import main as run_workflow
        return run_workflow(args.workflow_name, argv=['--data-root', str(args.data_root), *args.workflow_arguments])
    if args.command == 'metadata-migrate':
        from aps_app.db.transfer import transfer
        output(transfer(args.source, os.environ.get('APS_DATABASE_URL'), data_root=args.data_root,
                        apply=args.apply, expected_digest=args.expected_digest))
        return
    if args.command == 'launcher-plan':
        from aps_app.launcher.policy import LaunchPolicy
        from aps_app.launcher.protocol import load_key, verify_request
        for path in (args.policy, args.packet):
            if path.stat().st_size > 1024**2:
                raise PlannerError('LAUNCH_REQUEST_TOO_LARGE', 'Файл политики или запроса превышает 1 MiB')
        payload = verify_request(json.loads(args.packet.read_text()), load_key(args.key_file))
        output(LaunchPolicy(json.loads(args.policy.read_text())).plan(payload))
        return
    if args.command == "serve":
        import uvicorn

        from aps_app.adapters.web.api import create_app
        uvicorn.run(create_app(args.data_root), host=args.host, port=args.port,
                    ssl_certfile=str(args.tls_cert) if args.tls_cert else None,
                    ssl_keyfile=str(args.tls_key) if args.tls_key else None,
                    proxy_headers=True, forwarded_allow_ips=args.proxy_trusted_ips)
        return
    if args.command == "worker":
        from aps_app.jobs.worker import run_worker
        run_worker(args.data_root, kind=args.kind, once=args.once, executor=args.executor, pool_id=args.pool,
                   launcher_config=args.launcher_config)
        return
    if args.command in {'resources', 'resource-pool', 'resource-quota'}:
        from aps_app.db.database import Database
        from aps_app.jobs.resources import ResourceStore
        database = Database.for_root(args.data_root)
        try:
            resources = ResourceStore(database)
            if args.command == 'resources':
                output(resources.snapshot())
            elif args.command == 'resource-pool':
                output(resources.configure_pool(args.pool_id, **json.loads(args.config.read_text())))
            else:
                output(resources.configure_quota(args.scope, args.subject, **json.loads(args.config.read_text())))
        finally:
            database.close()
        return
    if args.command == 'resources-index':
        from aps_app.jobs.job_manager import JobManager
        from planner.storage.local_project_store import ProjectStore
        output(JobManager(ProjectStore(args.data_root)).index_resources(apply=args.apply))
        return
    if args.command == 'resource-recover':
        from aps_app.jobs.job_manager import JobManager
        from aps_app.jobs.worker import recover_orphans
        from planner.storage.local_project_store import ProjectStore
        jobs = JobManager(ProjectStore(args.data_root))
        with jobs.queue.database.transaction() as connection:
            pool = jobs.queue.resources.select_pool(connection, args.pool)
        output({'recovered': recover_orphans(jobs, pool_id=pool['id'] if pool else None)})
        return
    if args.command == "bootstrap-admin":
        from aps_app.auth.auth import AuthStore
        password = args.password_file.read_text().rstrip("\n") if args.password_file else getpass.getpass("Пароль администратора (не менее 12 символов): ")
        AuthStore(args.data_root).create_user(args.username, password, "admin", bootstrap=True)
        output({"created": args.username})
        return
    if args.command == 'auth-migrate':
        from aps_app.auth.auth import service_database
        from aps_app.auth.migration import migrate_legacy
        database = service_database(args.data_root, migrate=args.apply)
        try:
            output(migrate_legacy(args.data_root, database, apply=args.apply, expected_digest=args.expected_digest))
        finally:
            database.close()
        return
    if args.command == 'environment-publish':
        from contextlib import closing
        from aps_app.catalogue.store import EnvironmentStore
        from aps_app.db.database import Database
        with closing(Database.for_root(args.data_root)) as database:
            result = EnvironmentStore(database).publish(args.identifier, json.loads(args.manifest.read_bytes()),
                expected_revision=args.expected_revision, label=args.label)
        output(result)
        return
    if args.command == 'environment-export':
        from aps_app.catalogue.manifest import export_environment
        from planner import MissionPlanner
        from planner.domain import MissionProject
        from planner.storage.local_project_store import ProjectStore, atomic_json
        planner = MissionPlanner(MissionProject(name='environment-catalogue'), artifact_store=ProjectStore(args.data_root))
        try:
            manifest = export_environment(planner=planner, image_ref=args.image_ref, allow_checkout=args.allow_checkout)
            atomic_json(args.output, manifest)
            output({'output': str(args.output), 'digest': manifest['digest'], 'delivery': manifest['delivery']})
        finally:
            planner.close()
        return
    from aps_app.jobs.job_manager import JobManager
    from planner import MissionPlanner
    from planner.domain import MissionProject
    from planner.storage.local_project_store import ProjectStore
    store = ProjectStore(args.data_root)
    if args.command == "catalogue":
        output(MissionPlanner(MissionProject(name="catalogue")).get_catalogue())
    elif args.command == "projects":
        output(store.list_projects())
    elif args.command == "create":
        output(store.create(args.project_id, args.title))
    elif args.command == "demo":
        intent = MissionPlanner(MissionProject(name="examples")).registry.make_example(
            args.scenario, seed=args.seed, options=json.loads(args.options))
        store.mutate(args.project_id, lambda project: project.add_item(intent))
        output(intent)
    elif args.command == "run":
        attributes = json.loads(args.attributes.read_text()) if args.attributes else {}
        project = store.open(args.project_id)
        if args.dry_run:
            planner = MissionPlanner(project, artifact_store=store)
            subject = project if args.object_name == project.name else project.get_item(args.object_name)
            normalized = planner.validate_request(args.operation, subject, attributes)
            descriptor = planner.operation_catalogue.resolve(args.operation, normalized)
            output({'valid': True, 'operation': descriptor.id, 'attributes': normalized,
                    'contract_version': descriptor.contract_version, 'fingerprint': project.fingerprint()})
            return
        jobs = JobManager(store)
        job = jobs.enqueue(args.project_id, args.operation, args.object_name, attributes, "local-cli", project.fingerprint())
        if args.wait:
            from aps_app.jobs.worker import run_worker
            kind = job['execution_kind']
            # Очередь может содержать другие задачи; дождаться именно своего id.
            while jobs.get(job["id"])["status"] in {"QUEUED", "RUNNING"}:
                if jobs.get(job["id"])["status"] == "QUEUED":
                    run_worker(args.data_root, kind=kind, once=True, job_id=job["id"])
                else:
                    time.sleep(.25)
            job = jobs.get(job["id"])
        output({key: value for key, value in job.items() if key != "token"})
        if args.wait and job["status"] != "COMPLETE":
            raise SystemExit(1)
    elif args.command in {"jobs", "job"}:
        jobs = JobManager(store)
        result = jobs.list() if args.command == "jobs" else [jobs.request(args.job_id, args.action)]
        output([{key: value for key, value in job.items() if key != "token"} for job in result])
    elif args.command == "export":
        output({"bundle": str(store.export_bundle(args.project_id, args.bundle))})
    elif args.command == "import":
        output(store.import_bundle(args.project_id, args.bundle))
    elif args.command == "clone":
        output(store.clone(args.project_id, args.new_id))
    elif args.command == "verify":
        result = store.verify(args.project_id)
        output(result)
        if not result["ok"]:
            raise SystemExit(1)
    elif args.command == "replay":
        from planner.runtime.replay import replay_run
        output(replay_run(store, args.project_id, args.run_id, args.new_id, allow_version_change=args.allow_version_change))
