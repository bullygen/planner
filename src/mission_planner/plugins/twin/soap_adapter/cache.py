"""Опциональный дисковый cache завершённых SOAP sequence для spacecraft/svlbi.

Сохраняется результат полного прогона от начальных условий, не checkpoint
динамического состояния. Ресурсные балансы, наведение и маски L3 выполняются
повторно вызывающим SoapTwin. Старые history без cache receipt не импортируются.
"""

import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4

from mission_planner.ports.simulator import SimulationIssue, SimulationResult, SimulationStatus
from mission_planner.storage.local_project_store import digest

from mission_planner.plugins.twin.soap_adapter.payload import load_payload
from mission_planner.plugins.twin.soap_adapter.payload import prepare_payload
from mission_planner.plugins.twin.soap_adapter.payload import validate_payload
from mission_planner.plugins.twin.soap_adapter.payload import with_actions


class CachedSoapSimulator:
    """Обёртка run_sequence: точные входы, native binary, assets и SHA выходов.

Передавайте экземпляр в SoapTwin(simulator=...). Cache каталог принадлежит
оператору сервиса, как и SOAP history. Параллельные записи публикуются атомарно;
одновременные одинаковые misses могут выполнить два настоящих прогона.
enabled=False принудительно запускает исходный simulator для независимой
финальной проверки. Ошибки, TIMEOUT и отмена никогда не кешируются.
"""

    def __init__(self, simulator, directory):
        self.simulator = simulator
        self.directory = Path(directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.enabled = True
        self.hits = self.misses = 0
        self.last_hit = False
        self._file_hashes = {}

    def status(self):
        """Installation идентифицирует исходный simulator, не виртуальную сборку."""
        return self.simulator.status()

    def ensure_ready(self, *, force_check=False):
        return self.simulator.ensure_ready(force_check=force_check)

    def validate(self, payload, *, native=True, cancelled=None):
        """Preflight не заменяется попаданием в cache завершённого propagate."""
        return self.simulator.validate(payload, native=native, cancelled=cancelled)

    def run(self, payload, *, timeout_seconds=300., cancelled=None):
        """Готовый payload с attitude_modes передаётся backend без изменения команд."""
        return self.simulator.run(payload, timeout_seconds=timeout_seconds, cancelled=cancelled)

    def provenance_inputs(self):
        """Состав обёртки без счётчиков hits/misses, зависящих от хода расчёта."""
        from mission_planner.app.registry import implementation_manifest
        result = {"simulator": implementation_manifest(type(self.simulator))}
        if hasattr(self.simulator, "provenance_inputs"):
            result["inputs"] = self.simulator.provenance_inputs()
        return result

    def _sha(self, path):
        """Хеш больших immutable assets повторяется только после изменения файла."""
        path = Path(path).resolve()
        stat = path.stat()
        stamp = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        saved = self._file_hashes.get(path)
        if saved is None or saved[0] != stamp:
            with path.open('rb') as stream:
                value = hashlib.file_digest(stream, 'sha256').hexdigest()
            self._file_hashes[path] = (stamp, value)
        return self._file_hashes[path][1]

    def _key(self, payload, actions):
        """Те же преобразования входа, что у запуска; имена выходов постоянны."""
        loaded, source_dir = load_payload(payload)
        prepared = with_actions(loaded, actions)
        if any(issue.severity == 'error' for issue in validate_payload(prepared)):
            return None
        self.simulator.ensure_ready(force_check=False)
        prepared, _ = prepare_payload(prepared, source_dir=source_dir,
            run_dir=self.directory / 'canonical-output', files_dir=self.simulator.root / 'Files')
        inputs = list(prepared['filenames']['input'].values())
        inputs.append(prepared.get('simulation', {}).get('orbit_file'))
        inputs += [prepared.get('geometry', {}).get(k) for k in ('vtk_file', 'hdf5_file', 'vtk_coeffs')]
        files = {str(Path(p).resolve()): self._sha(p) for p in inputs if p}
        # Включаем реализацию адаптера: изменение подготовки или классификации
        # результата не должно молча переиспользовать прежний receipt.
        from mission_planner.app.registry import implementation_manifest
        implementation = {'simulator': implementation_manifest(type(self.simulator)),
                          'cache': implementation_manifest(type(self))}
        from mission_planner.plugins.twin.soap_adapter.provenance import installation_assets
        return digest({'format': 2, 'payload': prepared, 'inputs_sha256': files,
            'installation_assets': installation_assets(self.simulator.root, hasher=self._sha),
            'binary_sha256': self._sha(self.simulator.lifecycle.executable),
            'installation': self.simulator.lifecycle.status().get('active'),
            'adapter_sha256': implementation})

    def _read(self, path, key):
        """Повреждённый/неполный cache даёт miss, а не положительный сертификат."""
        try:
            entry = json.loads(path.read_text())
            record = entry['result']
            if entry['key'] != key or not record['ok'] or record['status'] != 'SUCCESS':
                return None
            history = self.simulator.history_dir.resolve()
            run = (history / record['run_id']).resolve()
            if run.parent != history or not run.is_dir():
                return None
            files = entry['artifact_sha256']
            if not {'input', 'result', 'stdout', 'stderr', 'ephemeris', 'telemetry', 'output_info'} <= files.keys():
                return None
            for kind, expected in files.items():
                artifact = Path(record['artifacts'][kind]).resolve()
                if artifact.parent != run or self._sha(artifact) != expected:
                    return None
            return SimulationResult(**{**record, 'status': SimulationStatus(record['status']),
                'issues': tuple(SimulationIssue(**issue) for issue in record['issues'])})
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def run_sequence(self, payload, actions, *, timeout_seconds=300., cancelled=None):
        """Возвращать прежний run_id только после проверки всех закреплённых файлов."""
        actions = tuple(actions)
        self.last_hit = False
        if cancelled is not None and cancelled():
            # Сохраняем штатную семантику отмены исходного simulator.
            return self.simulator.run_sequence(payload, actions, timeout_seconds=timeout_seconds, cancelled=cancelled)
        try:
            key = self._key(payload, actions) if self.enabled else None
        except (OSError, ValueError, KeyError, TypeError):
            key = None  # штатный adapter даст подробную ошибку входа/установки
        path = self.directory / (key + '.json') if key else None
        cached = self._read(path, key) if path and path.is_file() else None
        if cached is not None:
            self.hits += 1
            self.last_hit = True
            return cached
        self.misses += 1
        result = self.simulator.run_sequence(payload, actions, timeout_seconds=timeout_seconds, cancelled=cancelled)
        if path and result.ok and result.status == SimulationStatus.SUCCESS:
            hashes = {kind: self._sha(filename) for kind, filename in result.artifacts.items()
                      if kind != 'run_directory'}
            entry = {'key': key, 'result': result.to_dict(), 'artifact_sha256': hashes}
            temporary = path.with_suffix('.' + uuid4().hex + '.tmp')
            try:
                temporary.write_text(json.dumps(entry, ensure_ascii=False, sort_keys=True))
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
        return result
