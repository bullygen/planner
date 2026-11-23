"""Rootless APS profile configuration and on-host installation."""

import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

from rootless_units import caddyfile, render
from rootless_backup import capture, restore

ROOT = Path(__file__).resolve().parents[1]
OCI = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]*@sha256:[a-f0-9]{64}")


def path_option(value):
    path = Path(value).expanduser().resolve()
    if path == Path("/") or any(c in str(path) for c in (":", ",", "\n", "\r", "\0")):
        raise ValueError("Нужен отдельный путь, допустимый в bind mount Podman")
    return path


def settings(args):
    options = json.loads(args.config.read_bytes()) if args.config else {}
    keys = {
        "runtime_image",
        "workspace_image",
        "tls_certificate",
        "tls_key",
        "ca_certificate",
        "bind_address",
        "port",
        "job_cpus",
        "job_memory_mib",
        "job_slots",
        "job_seconds",
        "ide_cpus",
        "ide_memory_mib",
        "max_ides",
        "ide_idle_seconds",
        "ide_seconds",
        "build_jobs",
        "launcher_python",
        "admin_password_file",
        "model_inputs",
        "migrate_sqlite",
    }
    if not isinstance(options, dict) or set(options) - keys:
        raise ValueError("Неизвестные поля профиля rootless")
    if not args.data_dir:
        raise ValueError("Укажите --data-dir с каталогом данных APS")
    data = path_option(args.data_dir)
    name = "aps-" + hashlib.sha256(os.fsencode(data)).hexdigest()[:12]
    state = path_option(
        args.prefix or Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "aps" / name
    )
    run = path_option(Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / name)
    dirs = (state, data, run)
    if any(a.is_relative_to(b) for i, a in enumerate(dirs) for j, b in enumerate(dirs) if i != j):
        raise ValueError("Каталоги данных, служебной установки и сокетов должны быть раздельными")
    hostname = args.hostname or ("aps.localhost" if args.profile == "local" else "")
    if not re.fullmatch(
        r"(?=.{1,200}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?", hostname
    ):
        raise ValueError("Для API и отдельных origin IDE нужно DNS-имя --hostname")
    bind = str(
        ipaddress.ip_address(
            options.get("bind_address", "127.0.0.1" if args.profile == "local" else "0.0.0.0")
        )
    )
    if ":" in bind:
        bind = "[" + bind + "]"
    config = {
        "profile": args.profile,
        "data": data,
        "state": state,
        "run": run,
        "name": name,
        "hostname": hostname,
        "bind": bind,
    }
    config["migrate_sqlite"] = options.get("migrate_sqlite", False)
    if type(config["migrate_sqlite"]) is not bool or config["migrate_sqlite"] and args.profile != "server":
        raise ValueError("migrate_sqlite — настройка переноса в серверный PostgreSQL")
    limits = {
        "port": 8443,
        "job_cpus": 1,
        "job_memory_mib": 1024,
        "job_slots": 1,
        "job_seconds": 600,
        "ide_cpus": 1,
        "ide_memory_mib": 768,
        "max_ides": 1 if args.profile == "local" else 3,
        "ide_idle_seconds": 1800,
        "ide_seconds": 28800,
        "build_jobs": 1,
    }
    for key, default in limits.items():
        value = options.get(key, default)
        if type(value) is not int or not 0 < value < 2**31:
            raise ValueError("Некорректное значение " + key)
        config[key] = value
    if not 1024 <= config["port"] <= 65535 or config["ide_idle_seconds"] > config["ide_seconds"]:
        raise ValueError("Проверьте непривилегированный порт и время работы IDE")
    for key in ("runtime_image", "workspace_image"):
        if key in options and (not isinstance(options[key], str) or not OCI.fullmatch(options[key])):
            raise ValueError("Для " + key + " нужен образ с OCI digest")
        config[key] = options.get(key)
    for key, target in [
        ("tls_certificate", "tls_cert"),
        ("tls_key", "tls_key"),
        ("ca_certificate", "ca_file"),
        ("launcher_python", "launcher_python"),
        ("admin_password_file", "admin_password_file"),
        ("model_inputs", "model_inputs"),
    ]:
        if key == "launcher_python" and key in options:
            config[target] = Path(options[key]).expanduser().absolute()
        else:
            config[target] = path_option(options[key]) if key in options else None
    if (
        bool(config["tls_key"]) != bool(config["tls_cert"])
        or args.action != "restore"
        and args.profile == "server"
        and not config["tls_cert"]
    ):
        raise ValueError("Для серверного TLS укажите сертификат API и поддоменов IDE и соответствующий ключ")
    lock = json.loads((ROOT / "deploy/images.lock.json").read_text())
    config.update(caddy_image=lock["caddy"], postgres_image=lock["postgres"])
    config["resource_caps"] = json.dumps(
        {
            kind: {"cpu_count": config["job_cpus"], "rss_bytes": config["job_memory_mib"] * 1024**2}
            for kind in ("worker", "trainer")
        },
        separators=(",", ":"),
    )
    return config


def podman(*args, capture=False, check=True):
    result = subprocess.run(
        ["podman", "--remote=false", *map(str, args)],
        check=check,
        text=True,
        stdout=subprocess.PIPE if capture else None,
    )
    return result.stdout.strip() if capture and check else result


def store_file(path, content):
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd, stage = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(stage, path)
    finally:
        Path(stage).unlink(missing_ok=True)


def store_json(path, obj):
    store_file(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def secret(path):
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    if not path.exists():
        store_file(path, secrets.token_hex(32) + "\n")
    if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077:
        raise ValueError("Нужен приватный файл секрета службы")
    return path


def profile_files(config, release, job_manifest, ide_manifest):
    state, run = config["state"], config["run"]
    origin = f"https://{config['hostname']}:{config['port']}"
    listener = {
        "root": str(state / "ide-routes"),
        "socket_root": str(run / "s"),
        "parent_origin": origin,
        "origin_template": origin.replace("https://", "https://{workspace_id}.", 1),
    }
    store_json(release / "gateway/listener.json", listener)
    store_json(
        release / "ide/gateway.json",
        {
            **listener,
            "bootstrap_root": str(run / "b"),
            "launcher_config": str(release / "ide/coordinator.json"),
        },
    )
    for role, manifest, image in [
        ("jobs", job_manifest, config["runtime_image"]),
        ("ide", ide_manifest, config["workspace_image"]),
    ]:
        cpus, mib, wall = (
            config[k]
            for k in (
                ("job_cpus", "job_memory_mib", "job_seconds")
                if role == "jobs"
                else ("ide_cpus", "ide_memory_mib", "ide_seconds")
            )
        )
        cap = {
            "cpu_count": cpus,
            "rss_bytes": mib * 1024**2,
            "pids": 128,
            "wall_time_s": wall,
            "tmpfs_bytes": min(64, mib) * 1024**2,
        }
        policy = {
            "format_id": "aps-launch-policy-1.0",
            "volumes_root": str(state / "volumes" / role),
            "images": {manifest["digest"]: image},
            "profiles": {"cpu": cap},
        }
        coordinator = {
            "policy": str(release / role / "policy.json"),
            "key_file": str(state / "keys" / role / "key"),
            "socket": str(run / role / "control.sock"),
            "profile_id": "cpu",
        }
        if role == "ide":
            policy.update(
                format_id="aps-workspace-launch-policy-1.0",
                socket_root=str(run / "s"),
                bootstrap_root=str(run / "b"),
                network=config["name"] + "-editors",
                idle_timeout_s=config["ide_idle_seconds"],
            )
            if config.get("ca_file"):
                policy["ca_file"] = str(config["ca_file"])
            coordinator.update(environment_digest=manifest["digest"], max_running=config["max_ides"])
        else:
            coordinator["format_id"] = "aps-coordinator-launcher-1.0"
        store_json(release / role / "policy.json", policy)
        store_json(release / role / "coordinator.json", coordinator)
    store_file(release / "proxy/Caddyfile", caddyfile(config["hostname"], config["port"], run))


def pull_pinned(image, *, offline=False):
    if not OCI.fullmatch(image):
        raise ValueError("Для запуска нужен проверенный OCI digest")
    if podman("image", "exists", image, check=False).returncode:
        if offline:
            raise ValueError("Закреплённый образ отсутствует в автономном хранилище: " + image)
        podman("pull", image)
    return podman("image", "inspect", "--format", "{{.Id}}", image, capture=True)


def prepare_images(config, offline):
    if not config["runtime_image"] or not config["workspace_image"]:
        if offline:
            raise ValueError(
                "Для автономного режима укажите предварительно загруженные runtime_image и workspace_image"
            )
        versioned = (ROOT / ".git").exists()
        revision = (
            subprocess.check_output(["git", "-C", ROOT, "rev-parse", "HEAD"], text=True).strip()
            if versioned
            else "source"
        )
        clean = versioned and not subprocess.check_output(["git", "-C", ROOT, "status", "--porcelain"])
        models = config["model_inputs"] or config["data"] / "projects/model-inputs/models"
        tables = models / "soap/Files"
        science_target = "native-science-runtime" if tables.is_dir() else "science-runtime"
        for key, target in [("runtime_image", science_target), ("workspace_image", "workspace")]:
            if config[key]:
                continue
            tag = f"localhost/{config['name']}-{target}:{revision[:12]}"
            options = [
                "--build-arg",
                "APS_WORKSPACE_BASE=" + science_target,
                "--build-arg",
                f"BUILD_JOBS={config['build_jobs']}",
            ]
            if tables.is_dir():
                options += ["--volume", f"{tables}:/data/projects/model-inputs/models/soap/Files:ro"]
            if clean:
                options += ["--build-arg", "APS_BUILD_GIT_COMMIT=" + revision]
            podman("build", "--jobs=1", "--target", target, *options, "--tag", tag, ROOT)
            digest = podman("image", "inspect", "--format", "{{.Digest}}", tag, capture=True)
            reference = tag + "@" + digest
            if not OCI.fullmatch(reference) or podman("image", "exists", reference, check=False).returncode:
                raise ValueError(
                    "Сборка завершилась без разрешимой локальной OCI-ссылки. Укажите закреплённые образы в конфигурации."
                )
            config[key] = reference
    images = [config["runtime_image"], config["workspace_image"], config["caddy_image"]]
    if config["profile"] == "server":
        images.append(config["postgres_image"])
    return {image: pull_pinned(image, offline=offline) for image in images}


def prepare_tls(config):
    import ssl

    if not config["tls_cert"]:
        target = config["state"] / "tls" / config["hostname"]
        if not target.exists():
            target.parent.mkdir(exist_ok=True, mode=0o700)
            stage = Path(tempfile.mkdtemp(dir=target.parent))
            try:
                hostname = config["hostname"]
                key = ["-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes"]

                def openssl(*args):
                    subprocess.run(["openssl", *args], cwd=stage, check=True)

                openssl(
                    "req",
                    "-x509",
                    *key,
                    "-days",
                    "3650",
                    "-subj",
                    "/CN=APS local CA",
                    "-keyout",
                    "ca.key",
                    "-out",
                    "ca.pem",
                    "-addext",
                    "basicConstraints=critical,CA:TRUE",
                    "-addext",
                    "keyUsage=critical,keyCertSign,cRLSign",
                )
                openssl(
                    "req",
                    "-new",
                    *key,
                    "-subj",
                    "/CN=" + hostname,
                    "-keyout",
                    "server.key",
                    "-out",
                    "server.csr",
                )
                (stage / "extensions").write_text(
                    f"basicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\nsubjectAltName=DNS:{hostname},DNS:*.{hostname}\n"
                )
                openssl(
                    "x509",
                    "-req",
                    "-in",
                    "server.csr",
                    "-CA",
                    "ca.pem",
                    "-CAkey",
                    "ca.key",
                    "-CAcreateserial",
                    "-days",
                    "365",
                    "-extfile",
                    "extensions",
                    "-out",
                    "server.pem",
                )
                stage.rename(target)
            finally:
                if stage.exists():
                    shutil.rmtree(stage)
        config.update(
            tls_cert=target / "server.pem", tls_key=target / "server.key", ca_file=target / "ca.pem"
        )
    ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(config["tls_cert"], config["tls_key"])


def host_python(config, release, wheelhouse):
    python = config.get("launcher_python")
    if not python:
        subprocess.run([sys.executable, "-I", "-m", "venv", release / "launcher-venv"], check=True)
        python = release / "launcher-venv/bin/python"
        wheels = []
        for glob in ("asc_mission_planner-*.whl", "aps_app-*.whl"):
            selected = list((ROOT / "build/wheels").glob(glob))
            if len(selected) != 1:
                raise ValueError(
                    "Поставьте wheel planner и приложения в build/wheels или укажите launcher_python"
                )
            wheels.extend(selected)
        options = ["--no-index", "--find-links", str(wheelhouse.resolve())] if wheelhouse else []
        subprocess.run(
            [
                python,
                "-I",
                "-m",
                "pip",
                "--disable-pip-version-check",
                "install",
                *options,
                "-c",
                ROOT / "external/dependency_manifests/requirements.lock",
                "-c",
                ROOT / "external/dependency_manifests/requirements-app.lock",
                *wheels,
            ],
            check=True,
        )
    subprocess.run(
        [
            python,
            "-I",
            "-c",
            "import aps_app,sys; from pathlib import Path; from aps_app.workspaces.launch import WorkspacePolicy; "
            "assert Path(aps_app.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())",
        ],
        check=True,
    )
    return python


def export_manifest(image, directory):
    directory.mkdir(mode=0o700, exist_ok=True, parents=True)
    podman(
        "run",
        "--pull=never",
        "--rm",
        "--read-only",
        "--network=none",
        "--tmpfs",
        "/tmp:rw,nosuid,nodev",
        "--userns=keep-id:uid=10001,gid=10001",
        "--user",
        "10001:10001",
        "--volume",
        f"{directory}:/result:rw,z",
        "--entrypoint",
        "/opt/venv/bin/aps",
        image,
        "--data-root",
        "/tmp/metadata",
        "environment-export",
        "--image-ref",
        image,
        "--output",
        "/result/environment.json",
    )
    value = json.loads((directory / "environment.json").read_text())
    if not re.fullmatch("[a-f0-9]{64}", value["digest"]):
        raise ValueError("Некорректный manifest установленного окружения")
    return value


def validate_images(config, release, python):
    from deploy import verify_runtime

    expected = json.loads(
        subprocess.check_output(
            [
                python,
                "-I",
                "-c",
                "import json; from planner.runtime.source_version import source_version; print(json.dumps(source_version()))",
            ],
            text=True,
        )
    )
    for role, image in [("runtime", config["runtime_image"]), ("workspace", config["workspace_image"])]:
        raw = podman(
            "run",
            "--rm",
            "--pull=never",
            "--network=none",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,nosuid,nodev",
            "--memory=512m",
            "--memory-swap=512m",
            "--cpus=1",
            "--pids-limit=128",
            "--entrypoint",
            "/opt/venv/bin/python",
            image,
            "-I",
            "/opt/aps/check_runtime.py",
            "--docs-root",
            "/opt/aps/docs",
            capture=True,
        )
        report = json.loads(raw)
        verify_runtime(report, ROOT, None, planner_tree=expected["source_tree_sha256"])
        store_json(release / (role + "-check.json"), report)


def validate_quadlets(files, release):
    candidates = [
        shutil.which("podman-user-generator"),
        "/usr/lib/systemd/user-generators/podman-user-generator",
        "/usr/libexec/podman/quadlet",
        "/usr/lib/podman/quadlet",
    ]
    generator = next((path for path in candidates if path and os.access(path, os.X_OK)), None)
    if not generator:
        raise ValueError("Не найден установленный генератор Quadlet")
    check = release / "quadlets"
    check.mkdir(mode=0o700)
    for name, contents in files.items():
        store_file(check / name, contents)
    result = subprocess.run(
        [generator, "--user", "--dryrun"],
        env=dict(os.environ, QUADLET_UNIT_DIRS=str(check)),
        check=True,
        text=True,
        stdout=subprocess.PIPE,
    )
    expected = {name.removesuffix(".container") + ".service" for name in files if name.endswith(".container")}
    emitted = set(re.findall(r"^---([^/]+\.service)---$", result.stdout, re.MULTILINE))
    if not expected <= emitted:
        raise ValueError("Генератор Quadlet не подготовил все контейнерные службы")
    store_file(release / "generated-units.txt", result.stdout)


def unit_paths(config):
    home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return home / "containers/systemd", home / "systemd/user"


def service(action, *names, check=True):
    return subprocess.run(["systemctl", "--user", action, *names], check=check)


def health(config, *, timeout=40):
    import http.client
    import socket
    import ssl

    ctx = ssl.create_default_context(cafile=config.get("ca_file"))
    host = config["hostname"]
    address = config["bind"].strip("[]")
    address = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(address, address)
    deadline = time.monotonic() + timeout
    error = None
    while time.monotonic() < deadline:
        try:
            with (
                socket.create_connection((address, config["port"]), timeout=3) as connection,
                ctx.wrap_socket(connection, server_hostname=host) as tls,
            ):
                tls.sendall(
                    f"GET /health HTTP/1.1\r\nHost: {host}:{config['port']}\r\nConnection: close\r\n\r\n".encode()
                )
                response = http.client.HTTPResponse(tls)
                response.begin()
                if response.status != 200 or json.loads(response.read(8192)) != {
                    "service": "mission-planner",
                    "status": "ok",
                }:
                    raise ValueError("Не получена идентичность API APS")
            with (
                socket.create_connection((address, config["port"]), timeout=3) as connection,
                ctx.wrap_socket(connection, server_hostname="a" * 32 + "." + host),
            ):
                return
        except (OSError, ValueError, http.client.HTTPException) as failure:
            error = failure
            time.sleep(0.5)
    raise RuntimeError("TLS-проверка API или имени IDE не прошла") from error


def preflight(profile, data, offline):
    import runpy

    doctor = runpy.run_path(str(ROOT / "src/app/backend/aps_app/deploy/doctor.py"))["inspect_host"]
    ancestor = next(path for path in (data, *data.parents) if path.is_dir())

    def check(image=None):
        report = doctor(profile, runtime=True, data_dir=ancestor, probe_image=image)
        if report["missing"]:
            print(json.dumps(report, ensure_ascii=False, indent=2))
            raise SystemExit(2)
        return report

    check()
    reference = json.loads((ROOT / "deploy/images.lock.json").read_text())["probe"]
    identifier = pull_pinned(reference, offline=offline)
    report = check(identifier)
    if "aps-local-check-" in Path("/proc/self/cgroup").read_text():
        raise RuntimeError(
            "Активация постоянных служб systemd выполняется на подготовленном хосте вне временной cgroup проверки"
        )
    return report


def verify_units(config, old, new):
    for root, kind in zip(unit_paths(config), ("quadlets", "services"), strict=True):
        for name in old.get(kind, {}).keys() | new.get(kind, {}).keys():
            target = root / name
            if target.is_symlink() or (target.read_text() if target.exists() else None) != old.get(
                kind, {}
            ).get(name):
                raise ValueError("Unit занят или изменён вне установщика: " + name)


def write_units(config, old, new):
    for root, kind in zip(unit_paths(config), ("quadlets", "services"), strict=True):
        for name, body in new.get(kind, {}).items():
            store_file(root / name, body)
        for name in old.get(kind, {}).keys() - new.get(kind, {}).keys():
            (root / name).unlink(missing_ok=True)
    service("daemon-reload")


def controls(config):
    return [
        config["name"] + "-" + role + ".service"
        for role in ("proxy", "api", "gateway", "worker", "trainer", "launcher-jobs", "launcher-ide")
    ]


def stop_controls(config):
    # Stop ingress and wait for systemd to finish stopping this installation's services.
    for unit in controls(config):
        stop_confirmed(unit)


def stop_confirmed(unit):
    service("stop", unit, check=False)
    result = subprocess.run(
        ["systemctl", "--user", "show", unit, "-p", "LoadState", "-p", "ActiveState", "-p", "MainPID"],
        text=True,
        capture_output=True,
    )
    values = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    if values.get("LoadState") == "not-found":
        return
    if (
        result.returncode
        or values.get("ActiveState") not in {"inactive", "failed"}
        or values.get("MainPID") != "0"
    ):
        raise RuntimeError("Не подтверждена остановка " + unit)


def require_idle(config):
    prefix = config["name"]
    editors = podman(
        "ps",
        "--filter",
        "label=aps.workspace_network=" + prefix + "-editors",
        "--format",
        "{{.ID}}",
        capture=True,
    )
    if editors:
        raise RuntimeError("Открыты IDE этой установки. Сохраните работу и дождитесь их остановки.")
    counter = (
        "from aps_app.workspaces.runtime import WorkspaceRuntimeRegistry; import sys; "
        "print(WorkspaceRuntimeRegistry.from_file(sys.argv[1]).provisioner.occupied())"
    )
    occupied = subprocess.check_output(
        [config["control_python"], "-I", "-c", counter, config["release_path"] / "ide/gateway.json"],
        text=True,
    ).strip()
    if occupied != "0":
        raise RuntimeError("Launcher ещё не подтвердил освобождение рабочих областей")
    # Use the old API's database URL and data mount, never a guessed local DB.
    script = (
        "from aps_app.db.database import Database; from aps_app.db.schema import jobs,resource_reservations; "
        "from sqlalchemy import select,func; db=Database.for_root('/data',migrate=False); "
        "c=db.engine.connect(); print(c.scalar(select(func.count()).select_from(jobs).where("
        "jobs.c.status.in_(['RUNNING','QUEUED','WAITING_RESOURCE']))),"
        "c.scalar(select(func.count()).select_from(resource_reservations).where(resource_reservations.c.released_at.is_(None)))); c.close(); db.close()"
    )
    pg = config["profile"] == "server"
    if pg:
        postgres_ready(config)
    result = podman(
        "run",
        "--rm",
        "--pull=never",
        "--network",
        prefix + "-metadata" if pg else "none",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,nosuid,nodev",
        "--userns=keep-id:uid=10001,gid=10001",
        "--user",
        "10001:10001",
        "--volume",
        f"{config['data']}:/data:rw,z",
        *(["--env-file", config["state"] / "secrets/db.env"] if pg else []),
        "--entrypoint",
        "/opt/venv/bin/python",
        config["runtime_image"],
        "-I",
        "-c",
        script,
        capture=True,
    )
    if result.split() != ["0", "0"]:
        raise RuntimeError("В очереди остались ожидающие задания или действующие reservations")


def postgres_ready(config):
    if config["profile"] != "server":
        return
    name = config["name"] + "-db"
    service("start", name + ".service")
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if (
            podman(
                "exec", name, "pg_isready", "-q", "-U", "aps", "-d", "aps", capture=True, check=False
            ).returncode
            == 0
        ):
            return
        time.sleep(0.5)
    raise RuntimeError("PostgreSQL APS не подтвердил готовность")


def start_roles(config):
    postgres_ready(config)
    service("start", *[config["name"] + "-" + role + ".service" for role in ("worker", "trainer", "proxy")])
    health(config)
    for role in ("api", "gateway", "worker", "trainer", "proxy"):
        container = config["name"] + "-" + role
        expected = config["caddy_image"] if role == "proxy" else config["runtime_image"]
        image_id = podman("image", "inspect", "--format", "{{.Id}}", expected, capture=True).removeprefix(
            "sha256:"
        )
        observed = podman(
            "inspect", "--format", "{{.State.Running}} {{.Image}}", container, capture=True
        ).split()
        if len(observed) != 2 or observed[0] != "true" or observed[1].removeprefix("sha256:") != image_id:
            raise RuntimeError("Не подтверждены служба и образ " + role)


def pool_settings(config, release):
    manifest = json.loads((release / "job-manifest/environment.json").read_bytes())
    return {
        "capacity": {
            "cpu_count": config["job_cpus"] * config["job_slots"],
            "rss_bytes": config["job_memory_mib"] * 1024**2 * config["job_slots"],
            "max_jobs": config["job_slots"],
        },
        "kinds": ["trainer", "worker"],
        "executor": "podman",
        "enabled": True,
        "environments": [manifest["engine_digest"]],
    }


def migration_source(config, previous):
    if config["profile"] != "server" or previous:
        return None
    marker = config["state"] / "restored.json"
    if marker.is_file():
        receipt = json.loads(marker.read_bytes())
        if (receipt.get("profile"), receipt.get("data")) != ("server", str(config["data"])):
            raise ValueError("Каталог данных или профиль отличается от восстановленной установки")
        if receipt.get("postgres_version"):
            version_file = config["state"] / "pgdata/PG_VERSION"
            if not version_file.is_file() or version_file.read_text().strip() != receipt["postgres_version"]:
                raise ValueError("Отсутствует восстановленный кластер PostgreSQL указанной версии")
            return None
    candidates = [path for path in ("aps.sqlite", "system/jobs.sqlite") if (config["data"] / path).is_file()]
    if config["migrate_sqlite"]:
        if len(candidates) != 1:
            raise ValueError("Для переноса нужна одна исходная SQLite в каталоге данных")
        return "/data/" + candidates[0]
    if candidates:
        raise ValueError("Для существующей SQLite требуется согласованный перенос метаданных в PostgreSQL")
    return None


def initialize(config, release, previous=None):
    pg = config["profile"] == "server"
    name = config["name"]
    capacity = pool_settings(config, release)["capacity"]
    old_pool = (
        ["--previous-pool", json.dumps(pool_settings(saved_config(previous), Path(previous["release"])))]
        if previous
        else []
    )
    database_args = ["--env-file", config["state"] / "secrets/db.env"] if pg else []
    models = config.get("model_inputs")
    model_mount = ["--volume", f"{models}:/run/model-inputs:ro"] if models else []
    source = migration_source(config, previous)
    transfer_args = ["--sqlite-source", source] if source else []
    password = config["admin_password_file"] or secret(config["state"] / "secrets/admin-password")
    podman(
        "run",
        "--rm",
        "--pull=never",
        "--read-only",
        "--network",
        name + "-metadata" if pg else "none",
        "--tmpfs",
        "/tmp:rw,nosuid,nodev",
        "--userns=keep-id:uid=10001,gid=10001",
        "--user",
        "10001:10001",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        *database_args,
        *model_mount,
        "--volume",
        f"{config['data']}:/data:rw,z",
        "--volume",
        f"{release / 'job-manifest'}:/inputs:ro,z",
        "--volume",
        f"{password}:/run/aps-password:ro,z",
        "--entrypoint",
        "/opt/venv/bin/python",
        config["runtime_image"],
        "-I",
        "-m",
        "aps_app.deploy.initialize",
        "--data-root",
        "/data",
        "--manifest",
        "/inputs/environment.json",
        "--pool",
        name,
        "--environment-id",
        config["environment_id"],
        "--capacity",
        json.dumps(capacity),
        "--password-file",
        "/run/aps-password",
        *old_pool,
        *transfer_args,
        *(["--model-inputs", "/run/model-inputs"] if models else []),
    )


def secret_files(config):
    state = config["state"]
    files = {"job-key": state / "keys/jobs/key", "ide-key": state / "keys/ide/key"}
    for name in ("admin-password", "pg-password"):
        path = state / "secrets" / name
        if path.is_file():
            files[name] = path
    local_ca = state / "tls" / config["hostname"]
    if local_ca.is_dir():
        files.update({name: local_ca / name for name in ("ca.key", "ca.pem", "server.key", "server.pem")})
    return {name: str(value) for name, value in files.items()}


def backup(config, directory, python):
    if os.path.lexists(directory):
        raise FileExistsError(directory)
    directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".aps-backup-", dir=directory.parent) as temporary:
        bundle = Path(temporary) / "bundle"
        capture(config, bundle)
        files = secret_files(config)
        manifest = json.loads((bundle / "manifest.json").read_bytes())
        store_json(
            bundle / "manifest.json",
            {
                **manifest,
                "hostname": config["hostname"],
                "secret_names": sorted(files),
                "data_cipher": "AES-256-GCM",
                "runtime_image": config["runtime_image"],
                "workspace_image": config["workspace_image"],
            },
        )
        tool = [python, "-I", "-m", "aps_app.deploy.backup_secrets"]
        key = secret(config["state"] / "keys/recovery/key")
        subprocess.run([*tool, "seal", bundle, key, json.dumps(files)], check=True)
        subprocess.run([*tool, "seal-data", bundle, key], check=True)
        bundle.rename(directory)


def saved_config(receipt):
    value = dict(receipt["configuration"])
    for key in (
        "state",
        "data",
        "run",
        "tls_cert",
        "tls_key",
        "ca_file",
        "launcher_python",
        "admin_password_file",
        "model_inputs",
    ):
        if value.get(key):
            value[key] = Path(value[key])
    value["control_python"] = Path(receipt["launcher_python"])
    value["release_path"] = Path(receipt["release"])
    return value


def shutdown(config):
    require_idle(config)
    try:
        for role in ("proxy", "gateway", "api"):
            stop_confirmed(config["name"] + "-" + role + ".service")
        require_idle(config)
        stop_controls(config)
        if config["profile"] == "server":
            stop_confirmed(config["name"] + "-db.service")
    except BaseException:
        start_roles(config)
        raise


def restore_backup(config, directory, key, python, *, replace):
    manifest = json.loads((directory / "manifest.json").read_bytes())
    if manifest["profile"] != config["profile"]:
        raise ValueError("Для восстановления выберите исходный профиль базы данных")
    hostname = manifest["hostname"]
    if not re.fullmatch("[a-z0-9.-]+", hostname) or hostname in {".", ".."}:
        raise ValueError("Некорректное имя установки в резервной копии")
    state = config["state"]
    known = {
        "job-key": state / "keys/jobs/key",
        "ide-key": state / "keys/ide/key",
        "admin-password": state / "secrets/admin-password",
        "pg-password": state / "secrets/pg-password",
    }
    known.update(
        {name: state / "tls" / hostname / name for name in ("ca.key", "ca.pem", "server.key", "server.pem")}
    )
    names = manifest["secret_names"]
    if not isinstance(names, list) or len(names) != len(set(names)) or set(names) - known.keys():
        raise ValueError("Недопустимый список секретов резервной копии")
    with tempfile.TemporaryDirectory(dir=state) as temporary:
        decoded = {name: str(Path(temporary) / name) for name in names}
        subprocess.run(
            [
                python,
                "-I",
                "-m",
                "aps_app.deploy.backup_secrets",
                "unseal",
                directory,
                key,
                json.dumps(decoded),
            ],
            check=True,
        )
        for name in names:
            target = known[name]
            if target.exists() and target.read_bytes() != Path(decoded[name]).read_bytes():
                raise ValueError("Секрет отличается от существующей установки: " + name)
        source = directory
        if manifest.get("data_cipher") == "AES-256-GCM":
            source = Path(temporary) / "authenticated-data"
            source.mkdir()
            subprocess.run(
                [python, "-I", "-m", "aps_app.deploy.backup_secrets", "unseal-data", directory, key, source],
                check=True,
            )
        previous = restore(config, source, replace=replace)
        for name in names:
            if not known[name].exists():
                store_file(known[name], Path(decoded[name]).read_text())
    return previous


def install_profile(args):
    if not args.data_dir:
        raise ValueError("Укажите --data-dir")
    data = path_option(args.data_dir)
    report = preflight(args.profile, data, args.offline) if args.action == "install" else None
    if args.action != "install" and args.action != "restore":
        name = "aps-" + hashlib.sha256(os.fsencode(data)).hexdigest()[:12]
        state = path_option(
            args.prefix
            or Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "aps" / name
        )
        if not (state / "deployment.json").is_file():
            raise ValueError("Нет сохранённой установки по этому пути")
        config = {"state": state, "data": data, "profile": args.profile}
    else:
        if args.action == "restore" and not args.hostname and args.backup_dir:
            args.hostname = json.loads((args.backup_dir / "manifest.json").read_bytes())["hostname"]
        config = settings(args)
    state = config["state"]
    state.mkdir(parents=True, mode=0o700, exist_ok=True)
    if state.stat().st_uid != os.getuid() or state.stat().st_mode & 0o077:
        raise ValueError("Служебный каталог установки должен принадлежать оператору и иметь режим 0700")
    with (state / ".install.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (state / "activation.json").is_file():
            recover_switch(state)
        if args.action == "install":
            install_locked(config, args, report)
        else:
            manage(config, args)


def manage(config, args):
    state = config["state"]
    if args.action == "restore":
        if not args.backup_dir or not args.recovery_key or (state / "deployment.json").exists():
            raise ValueError("Укажите --backup-dir, --recovery-key и новую установку с пустым хранилищем")
        with tempfile.TemporaryDirectory(dir=state) as temp:
            python = host_python(config, Path(temp), args.wheelhouse)
            restore_backup(config, path_option(args.backup_dir), args.recovery_key, python, replace=False)
        version = state / "pgdata/PG_VERSION"
        store_json(
            state / "restored.json",
            {
                "profile": config["profile"],
                "data": str(config["data"]),
                "postgres_version": version.read_text().strip()
                if config["profile"] == "server" and version.is_file()
                else None,
            },
        )
        print(json.dumps({"profile": args.profile, "status": "restored", "data": str(config["data"])}))
        return
    current = json.loads((state / "deployment.json").read_bytes())
    if current["profile"] != args.profile or current["data"] != str(config["data"]):
        raise ValueError("Профиль и данные не совпадают с сохранённой установкой")
    config = saved_config(current)
    verify_units(config, current, current)
    if args.action == "start":
        start_roles(config)
    elif args.action == "stop":
        shutdown(config)
    elif args.action == "backup":
        if not args.backup_dir:
            raise ValueError("Укажите новый каталог --backup-dir")
        running = (
            service("is-active", "--quiet", config["name"] + "-proxy.service", check=False).returncode == 0
        )
        shutdown(config)
        try:
            backup(config, path_option(args.backup_dir), Path(current["launcher_python"]))
        finally:
            if running:
                start_roles(config)
    elif args.action == "rollback":
        if not current.get("previous_release"):
            raise ValueError("Нет предыдущего выпуска для отката")
        old = json.loads((Path(current["previous_release"]) / "receipt.json").read_bytes())
        switch(config, current, old, Path(current["launcher_python"]))
    print(json.dumps({"action": args.action, "profile": args.profile, "data": str(config["data"])}))


def install_locked(config, args, report):
    state, data = config["state"], config["data"]
    receipt = state / "deployment.json"
    old = json.loads(receipt.read_bytes()) if receipt.exists() else {}
    if old and (old["profile"] != config["profile"] or old["data"] != str(data)):
        raise ValueError("Профиль или каталог данных отличается от действующей установки")
    migration_source(config, old)
    if args.offline and not args.wheelhouse and not config["launcher_python"]:
        raise ValueError("Для автономной установки задайте --wheelhouse или установленный launcher_python")
    ram = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    reserved = (
        config["job_slots"] * config["job_memory_mib"] + config["max_ides"] * config["ide_memory_mib"]
    ) * 1024**2
    if reserved > 3 * ram // 4 or max(config["job_cpus"], config["ide_cpus"]) > len(os.sched_getaffinity(0)):
        raise ValueError("Заданные вычисления и IDE превышают ресурсы хоста с резервом 25% RAM")
    images = prepare_images(config, args.offline)
    prepare_tls(config)
    if config["profile"] == "server":
        uid, gid = [
            podman(
                "run",
                "--rm",
                "--pull=never",
                "--network=none",
                "--entrypoint",
                "id",
                config["postgres_image"],
                flag,
                "postgres",
                capture=True,
            )
            for flag in ("-u", "-g")
        ]
        if not uid.isdecimal() or not gid.isdecimal() or int(uid) == 0:
            raise ValueError("Не определён пользователь образа PostgreSQL")
        config["postgres_user"] = uid + ":" + gid
    identity = hashlib.sha256(
        json.dumps(
            {
                "settings": config,
                "images": images,
                "recipe": {
                    filename: hashlib.sha256((ROOT / "deploy" / filename).read_bytes()).hexdigest()
                    for filename in ("rootless.py", "rootless_units.py")
                },
                "certificate": hashlib.sha256(config["tls_cert"].read_bytes()).hexdigest(),
            },
            sort_keys=True,
            default=str,
        ).encode()
    ).hexdigest()
    if old and old["identity"] == identity:
        verify_units(config, old, old)
        start_roles(config)
        print(json.dumps({"profile": config["profile"], "status": "running", "release": old["release"]}))
        return
    for directory in (
        "releases",
        "backups",
        "ide-routes",
        "caddy",
        "caddy-config",
        "volumes/jobs",
        "volumes/ide",
        "secrets",
    ):
        (state / directory).mkdir(mode=0o700, parents=True, exist_ok=True)
    for role in ("jobs", "ide"):
        secret(state / "keys" / role / "key")
    data.mkdir(mode=0o700, parents=True, exist_ok=True)
    if config["profile"] == "server":
        (state / "pgdata").mkdir(mode=0o700, exist_ok=True)
        password = secret(state / "secrets/pg-password").read_text().strip()
        store_file(
            state / "secrets/db.env",
            "APS_DATABASE_URL=postgresql+psycopg://aps:" + password + "@aps-postgres:5432/aps\n",
        )
    release = Path(tempfile.mkdtemp(prefix=identity[:12] + "-", dir=state / "releases"))
    python = host_python(config, release, args.wheelhouse)
    validate_images(config, release, python)
    jobs = export_manifest(config["runtime_image"], release / "job-manifest")
    ide = export_manifest(config["workspace_image"], release / "ide-manifest")
    config["environment_id"] = "cpu-" + jobs["digest"][:24]
    profile_files(config, release, jobs, ide)
    files, roles = render(config, release, python)
    validate_quadlets(files, release)
    new = {
        "identity": identity,
        "profile": config["profile"],
        "data": str(data),
        "release": str(release),
        "images": images,
        "quadlets": files,
        "services": roles,
        "preflight": report,
        "launcher_python": str(python),
        "configuration": {
            key: str(value) if isinstance(value, Path) else value for key, value in config.items()
        },
        "previous_release": old.get("release"),
    }
    store_json(release / "receipt.json", new)
    saved = switch(config, old, new, python)
    print(
        json.dumps(
            {
                "profile": config["profile"],
                "status": "running",
                "release": str(release),
                "url": f"https://{config['hostname']}:{config['port']}",
                "backup": str(saved),
            }
        )
    )


def switch(config, old, new, python):
    """First start, upgrade and software rollback share one recoverable activation."""
    state = config["state"]
    original = saved_config(old) if old else config
    target = saved_config(new)
    verify_units(config, old, new)
    saved = state / "backups" / uuid.uuid4().hex
    pending = {"old": old, "new": new, "backup": str(saved), "phase": "quiesce", "python": str(python)}
    journal = state / "activation.json"
    store_json(journal, pending)
    try:
        if old:
            shutdown(original)
        backup(original, saved, python)
        pending["phase"] = "switch"
        store_json(journal, pending)
        write_units(config, old, new)
        postgres_ready(target)
        initialize(target, Path(new["release"]), old)
        pending["phase"] = "expose"
        store_json(journal, pending)
        start_roles(target)
        store_json(state / "deployment.json", new)
        journal.unlink()
        return saved
    except BaseException:
        recover_switch(state)
        raise


def recover_switch(state):
    journal = state / "activation.json"
    pending = json.loads(journal.read_bytes())
    old, new = pending["old"], pending["new"]
    receipt = state / "deployment.json"
    if receipt.exists() and json.loads(receipt.read_bytes()) == new:
        journal.unlink()
        return
    target = saved_config(new)
    if pending["phase"] in {"switch", "expose"}:
        if pending["phase"] == "expose":
            # Clients may already have saved work. Keep those revisions and
            # only revert services if the database is compatible.
            shutdown(target)
        else:
            stop_controls(target)
            if target["profile"] == "server":
                stop_confirmed(target["name"] + "-db.service")
            restore_backup(
                saved_config(old) if old else target,
                Path(pending["backup"]),
                state / "keys/recovery/key",
                Path(pending["python"]),
                replace=True,
            )
        write_units(target, new, old)
    if old:
        original = saved_config(old)
        if pending["phase"] == "expose":
            postgres_ready(original)
            initialize(original, Path(old["release"]), new)
        start_roles(original)
    journal.unlink()
