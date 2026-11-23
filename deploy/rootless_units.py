"""Render the private services of one APS installation as rootless Quadlets."""

import json


def argument(value):
    # systemd expands specifiers, including inside double quotes.
    return json.dumps(str(value).replace("%", "%%").replace("$", "$$"), ensure_ascii=False)


def same_path(path, mode="rw"):
    return f"{path}:{path}:{mode},z"


def quadlet(
    name,
    image,
    *,
    arguments=(),
    entrypoint=None,
    volumes=(),
    networks=(),
    environment=None,
    extra=(),
    dependencies=(),
    user="10001:10001",
):
    lines = ["[Unit]", f"Description=APS {name}"]
    if dependencies:
        services = " ".join(dependencies)
        lines.extend(["Requires=" + services, "After=" + services])
    lines += [
        "",
        "[Container]",
        "ContainerName=" + name,
        "Image=" + image,
        "Pull=never",
        "NoNewPrivileges=true",
        "LogDriver=journald",
    ]
    if user:
        uid, gid = user.split(":")
        lines.extend([f"UserNS=keep-id:uid={uid},gid={gid}", "User=" + user, "DropCapability=all"])
    for network in networks:
        lines.append("Network=" + network + ".network")
    for volume in volumes:
        lines.append("Volume=" + volume.replace("%", "%%"))
    for key, value in (environment or {}).items():
        lines.append("Environment=" + argument(f"{key}={value}"))
    if entrypoint:
        lines.append("PodmanArgs=--entrypoint=" + entrypoint)
    if arguments:
        lines.append("Exec=" + " ".join(argument(arg) for arg in arguments))
    lines.extend(extra)
    lines += [
        "",
        "[Service]",
        "Restart=on-failure",
        "TimeoutStartSec=120",
        "",
        "[Install]",
        "WantedBy=default.target",
    ]
    return "\n".join(lines) + "\n"


def render(config, release, control_python):
    name, data, state, run = config["name"], config["data"], config["state"], config["run"]
    public, editor, dbnet = (name + "-" + suffix for suffix in ("public", "editors", "metadata"))
    roles, files = {}, {}
    for network, internal in [(public, False), (editor, True)] + (
        [(dbnet, True)] if config["profile"] == "server" else []
    ):
        files[network + ".network"] = (
            f"[Network]\nNetworkName={network}\nDriver=bridge\nInternal={str(internal).lower()}\n"
        )
    runtime = config["runtime_image"]
    prepare = name + "-directories.service"
    runtime_dirs = [run / part for part in ("http", "s", "b", "jobs", "ide")]
    roles[prepare] = (
        "[Unit]\nDescription=APS private runtime directories\n\n[Service]\nType=oneshot\n"
        "UMask=0077\nRemainAfterExit=yes\nExecStart=/usr/bin/mkdir -p "
        + " ".join(map(argument, runtime_dirs))
        + "\n"
    )
    for role in ("jobs", "ide"):
        launcher = name + "-launcher-" + role
        conf = release / role
        args = [
            control_python,
            "-I",
            "-m",
            "aps_app.launcher",
            "--policy",
            conf / "policy.json",
            "--key-file",
            state / "keys" / role / "key",
            "--state",
            state / "ledgers" / role,
            "--listen",
            run / role / "control.sock",
        ]
        roles[launcher + ".service"] = (
            "[Unit]\nDescription=APS trusted launcher "
            + role
            + "\nRequires="
            + prepare
            + "\nAfter="
            + prepare
            + "\n\n[Service]\n"
            "UMask=0077\nRestart=on-failure\nExecStart="
            + " ".join(map(argument, args))
            + "\n\n[Install]\nWantedBy=default.target\n"
        )
    server = config["profile"] == "server"
    dbname = name + "-db"
    if server:
        files[dbname + ".container"] = quadlet(
            dbname,
            config["postgres_image"],
            networks=[dbnet],
            user=config["postgres_user"],
            environment={
                "POSTGRES_DB": "aps",
                "POSTGRES_USER": "aps",
                "POSTGRES_PASSWORD_FILE": "/run/aps-pg-password",
            },
            volumes=[
                f"{state / 'pgdata'}:/var/lib/postgresql/data:rw,z",
                f"{state / 'secrets/pg-password'}:/run/aps-pg-password:ro,z",
            ],
            extra=[
                "PodmanArgs=--network-alias=aps-postgres",
                "HealthCmd=pg_isready -U aps -d aps",
                "HealthInterval=3s",
            ],
        )
    database_deps = [dbname + ".service"] if server else []
    db_extra = ["EnvironmentFile=" + argument(state / "secrets/db.env")] if server else []
    common = {
        "MISSION_PLANNER_DATA": "/data",
        "MISSION_PLANNER_AUTH_MODE": "password",
        "MISSION_PLANNER_ALLOWED_HOSTS": config["hostname"],
        "MISSION_PLANNER_ALLOW_INSECURE_LAN": "false",
        "MISSION_PLANNER_JOB_LIMITS": json.dumps(
            {
                "cpu_count": config["job_cpus"],
                "rss_bytes": config["job_memory_mib"] * 1024**2,
                "wall_time_s": config["job_seconds"],
                "cpu_time_s": config["job_seconds"] * config["job_cpus"],
            },
            separators=(",", ":"),
        ),
    }
    metadata_network = [dbnet] if server else []
    # The proxy can reach the two listeners only over private Unix sockets.
    # Only the API can request an IDE, only the queue supervisors can start jobs.
    base = [f"{data}:/data:rw,z"]
    sock = run / "http"
    routes, sockets, bootstrap = (state / "ide-routes", run / "s", run / "b")
    api = name + "-api"
    api_mounts = [
        *base,
        same_path(sock),
        same_path(routes),
        same_path(sockets),
        same_path(bootstrap),
        same_path(state / "volumes/ide"),
        same_path(release / "ide", "ro"),
        same_path(state / "keys/ide", "ro"),
        same_path(run / "ide", "ro"),
    ]
    if config.get("ca_file"):
        api_mounts.append(same_path(config["ca_file"], "ro"))
    file_env = {
        "APS_WORKSPACE_GATEWAY_CONFIG": release / "ide/gateway.json",
        "APS_DEFAULT_JOB_ENVIRONMENT": config["environment_id"],
        "MISSION_PLANNER_RESOURCE_CAPS": config["resource_caps"],
    }
    listen = ["--uds", str(sock / "api.sock"), "--proxy-headers", "--forwarded-allow-ips", "*"]
    files[api + ".container"] = quadlet(
        api,
        runtime,
        entrypoint="/opt/venv/bin/uvicorn",
        arguments=["aps_app.adapters.web.api:create_app", "--factory", *listen],
        volumes=api_mounts,
        networks=[public, *metadata_network],
        environment=common | file_env,
        dependencies=[*database_deps, name + "-launcher-ide.service"],
        extra=db_extra,
    )
    gateway = name + "-gateway"
    files[gateway + ".container"] = quadlet(
        gateway,
        runtime,
        entrypoint="/opt/venv/bin/uvicorn",
        arguments=[
            "aps_app.workspaces.gateway:create_gateway_app",
            "--factory",
            "--uds",
            sock / "gateway.sock",
            "--proxy-headers",
            "--forwarded-allow-ips",
            "*",
        ],
        volumes=[
            *base,
            same_path(sock),
            same_path(routes, "ro"),
            same_path(sockets, "ro"),
            same_path(release / "gateway", "ro"),
        ],
        networks=metadata_network,
        environment=common | {"APS_WORKSPACE_GATEWAY_CONFIG": release / "gateway/listener.json"},
        dependencies=[prepare, *database_deps],
        extra=db_extra + ([] if server else ["Network=none"]),
    )
    for kind in ("worker", "trainer"):
        role = name + "-" + kind
        files[role + ".container"] = quadlet(
            role,
            runtime,
            arguments=[
                "--data-root",
                "/data",
                "worker",
                "--kind",
                kind,
                "--pool",
                name,
                "--executor",
                "podman",
                "--launcher-config",
                release / "jobs/coordinator.json",
            ],
            volumes=[
                *base,
                same_path(release / "jobs", "ro"),
                same_path(state / "keys/jobs", "ro"),
                same_path(run / "jobs", "ro"),
                same_path(state / "volumes/jobs"),
            ],
            networks=metadata_network,
            environment=common | {"MISSION_PLANNER_RESOURCE_CAPS": config["resource_caps"]},
            dependencies=[*database_deps, name + "-launcher-jobs.service"],
            extra=db_extra + ([] if server else ["Network=none"]),
        )
    proxy = name + "-proxy"
    files[proxy + ".container"] = quadlet(
        proxy,
        config["caddy_image"],
        entrypoint="caddy",
        arguments=["run", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"],
        networks=[public, editor],
        volumes=[
            same_path(sock, "ro"),
            f"{release / 'proxy/Caddyfile'}:/etc/caddy/Caddyfile:ro,z",
            f"{config['tls_cert']}:/run/aps-cert:ro,z",
            f"{config['tls_key']}:/run/aps-key:ro,z",
            f"{state / 'caddy'}:/data:rw,z",
            f"{state / 'caddy-config'}:/config:rw,z",
        ],
        extra=[
            "PodmanArgs=--network-alias=" + config["hostname"],
            f"PublishPort={config['bind']}:{config['port']}:{config['port']}",
        ],
        dependencies=[api + ".service", gateway + ".service"],
    )
    return files, roles


def caddyfile(hostname, port, run):
    servers = []
    for host, socket in [(hostname, "api.sock"), ("*." + hostname, "gateway.sock")]:
        upstream = "unix/" + str(run / "http" / socket)
        servers.append(
            f"https://{host}:{port} {{\n  tls /run/aps-cert /run/aps-key\n"
            f"  reverse_proxy {json.dumps(upstream)}\n}}\n"
        )
    return "{\n  admin off\n  auto_https disable_redirects\n}\n" + "\n".join(servers)
