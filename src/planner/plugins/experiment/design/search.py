"""L1 меняет исходный опыт, затем заново вызывает подготовку и настоящие L2–L4.

В памяти находится один вариант. Его проект, включая результаты отдельных
двойников, сохраняется на диске; основной проект получает только итог поиска.
"""

import json
from copy import deepcopy
from pathlib import Path

from planner import MissionPlanner
from planner.runtime.provenance import evaluation_input_manifest
from planner.runtime.system.programs import compile_system_program
from planner.domain import (
    EngineProfile,
    ExperimentIntent,
    Goals,
    MissionProject,
    PlanEvaluation,
    ScenarioSnapshot,
    ScheduleCandidate,
)
from planner.errors import PlannerError
from planner.plugins.experiment.experiment_system import system_product
from planner.plugins.experiment.design.bindings import (
    bind_system,
    read_bound_system,
    restore_model,
)
from planner.plugins.experiment.design.variables import (
    DESIGN_KEY,
    DESIGN_SCENARIO,
    normalize_variables,
    path_value,
    variant_definition,
)
from planner.storage.local_project_store import atomic_json, digest


class SystemDesignEvaluator:
    """Изолированный перевод объявленного вектора параметров в физический опыт.

    ``bound`` — закреплённый состав, ``variables`` — численные поля/участники.
    Подготовка исходного опыта проверяется до запуска поиска. Ошибки установки
    библиотек и отсутствующие файлы не превращаются в недопустимые точки.
    """

    def __init__(self, planner, bound, variables, directory, *, engine="nsga", repair_limit=3):
        if type(repair_limit) is not int or not 0 <= repair_limit <= 100:
            raise PlannerError("REPAIR_LIMIT_INVALID", "Бюджет исправления должен быть целым в [0,100]")
        self.planner, self.directory, self.repair_limit = planner, Path(directory), repair_limit
        self.directory.mkdir(parents=True, exist_ok=True)
        self.bound = planner.materialize(bound)
        data = read_bound_system(self.bound, require_complete=True)
        self.system = data["system"]
        from planner.runtime.system.workflow import read_workflow
        self.workflow = read_workflow(planner, data)
        self.sources = {name: restore_model(planner, data, name)[0] for name in data["inputs"]}
        self.snapshots = {name: source.to_dict() for name, source in self.sources.items()}
        self.variables = normalize_variables(self.system, self.snapshots, variables)
        baseline = compile_system_program(planner, self.bound)
        self.joint_input = baseline if self.system.get('joint_science') else None
        self.fixed_inputs = self._input_manifest(self.sources)
        values = {}
        for spec in self.variables:
            if spec["kind"] == "participant":
                value = True
            else:
                target = spec["targets"][0]
                value = path_value(
                    self.snapshots[target["input_ref"]] if target.get("input_ref") else self.system,
                    target["path"],
                )
            # Исходный опыт может находиться вне исследуемого диапазона.
            values[spec["name"]] = max(spec["bounds"][0], min(spec["bounds"][1], value))
        self.identity = digest(
            {
                "binding": self.bound.provenance["binding_hash"],
                "variables": self.variables,
                "repair_limit": repair_limit,
            }
        )
        scenario = ScenarioSnapshot(
            name="system-design",
            scenario=DESIGN_SCENARIO,
            epoch_utc=self.system["epoch_utc"],
            horizon_s=self.system["horizon_s"],
            time_quantum_s=baseline.scenario.time_quantum_s,
            seed=baseline.seed,
            sandbox=baseline.scenario.sandbox,
            profile=EngineProfile(name="system-design", outer=engine, scheduler="", twin=""),
            config={
                "objectives": deepcopy(baseline.scenario.config.get("objectives", [])),
                DESIGN_KEY: {
                    "identity": self.identity,
                    "variables": deepcopy(self.variables),
                    "values": values,
                },
            },
        )
        self.intent = ExperimentIntent(
            name="system-design", scenario=scenario, seed=baseline.seed, goals=Goals(name="uncompiled")
        )
        self.expected_scenario = scenario.to_dict()
        self.decisions = [
            {"kind": "system_parameter", "name": spec["name"], "bounds": spec["bounds"], "type": "float"}
            for spec in self.variables
        ]

    def _proposal(self, intent):
        expected, actual = self.expected_scenario, intent.scenario.to_dict()
        try:
            values = deepcopy(actual["config"][DESIGN_KEY]["values"])
            actual["config"][DESIGN_KEY]["values"] = expected["config"][DESIGN_KEY]["values"]
        except (KeyError, TypeError) as error:
            raise PlannerError("SYSTEM_DESIGN_CHANGED", "Потеряна декларация поиска") from error
        if (
            actual != expected
            or intent.goals.get_items()
            or intent.blocks
            or intent.initial_schedule is not None
            or intent.seed != expected["seed"]
            or intent.decisions
        ):
            raise PlannerError(
                "SYSTEM_DESIGN_CHANGED", "L1 может менять только объявленные values исходного опыта"
            )
        return variant_definition(self.system, self.snapshots, self.variables, values)

    def evaluation_inputs(self, intent):
        """Проверить внешние файлы физических входов и при повторном чтении cache."""
        _, snapshots, _ = self._proposal(intent)
        if self._input_manifest(self.sources) != self.fixed_inputs:
            raise PlannerError(
                "EVALUATION_INPUT_CHANGED", "Внешние входы исходного опыта изменились во время поиска"
            )
        return self._input_manifest(
            {name: type(self.sources[name]).from_dict(value) for name, value in snapshots.items()}
        )

    def _input_manifest(self, sources):
        plugins = self.planner.registry.application_plugins()
        inputs = {
            name: evaluation_input_manifest(source, plugins=plugins)
            for name, source in sources.items()
            if isinstance(source, ExperimentIntent)
        }
        if self.joint_input is not None:
            return {'native_inputs':inputs, 'joint_science':evaluation_input_manifest(self.joint_input,plugins=plugins)}
        return inputs

    def __call__(self, intent):
        """Вычислить один вариант и записать полное происхождение его результата."""
        if self.planner.control:
            self.planner.control()
        external_inputs = self.evaluation_inputs(intent)
        definition, snapshots, values = self._proposal(intent)
        candidate_id = digest({"design": self.identity, "values": values})
        project = MissionProject(name=self.planner.project.name)
        for name, snapshot in snapshots.items():
            project.add_item(type(self.sources[name]).from_dict(snapshot))
        if self.workflow is not None:
            project.add_item(self.workflow.clone())
        child = MissionPlanner(
            project,
            registry=self.planner.registry,
            artifact_store=self.planner.artifact_store,
            model_inputs=deepcopy(self.planner.engine_context.model_inputs),
            simulator_work_directory=self.planner.engine_context.simulator_work_directory,
            payload_threshold_bytes=self.planner.payload_threshold_bytes,
            run_directory=self.directory / candidate_id,
            control=self.planner.control,
            progress=self.planner.progress,
            routine_registry=self.planner.routines,
        )
        bound = None
        try:
            product = system_product("design-" + candidate_id[:20], definition)
            bound = bind_system(child, product)
            program = compile_system_program(child, bound)
        except PlannerError as error:
            # Только явно известные ошибки комбинации. Сбой компилятора,
            # неподдерживаемая модель и потерянная зависимость прерывают поиск.
            if error.code not in {
                "0428_EXPERIMENT_SYSTEM_INVALID",
                "1366_SYSTEM_BINDING_CLOCK_MISMATCH",
                "1423_SYSTEM_PROGRAM_CLOCK_MISMATCH",
                "1368_SYSTEM_BINDING_IDENTITY_CONFLICT",
            }:
                raise
            result = PlanEvaluation(
                name="uncompiled-" + candidate_id[:20],
                feasible=False,
                schedule=ScheduleCandidate(
                    name="uncompiled-" + candidate_id[:20],
                    scenario=intent.scenario,
                    goals=Goals(name="uncompiled"),
                    status="INFEASIBLE",
                ),
                provenance={"rejection": {"stage": "composition", **error.to_dict()}},
            )
        else:
            project.add_item(product)
            project.add_item(bound)
            project.add_item(program)
            result = child.evaluate(program, repair_limit=self.repair_limit)
            from planner.runtime.system.workflow import process_result
            data = read_bound_system(child.materialize(bound), require_complete=True)
            result = child.materialize(process_result(child, data, result)).clone()
        finally:
            child.close()
        result.provenance[DESIGN_KEY] = {
            "identity": self.identity,
            "candidate_id": candidate_id,
            "values": values,
        }
        if self.evaluation_inputs(intent) != external_inputs:
            raise PlannerError("EVALUATION_INPUT_CHANGED", "Внешние входы изменились во время оценки состава")
        payload = {
            "system": definition,
            "inputs": snapshots,
            "values": values,
            "bindings": bound.to_dict() if bound is not None else None,
            "project": project.to_dict(),
            "evaluation": result.to_dict(),
        }
        sha = digest(payload)
        atomic_json(self.directory / "candidates" / (sha + ".json"), payload)
        atomic_json(self.directory / "schedules" / (digest(result.schedule.name) + ".json"), {"sha256": sha})
        return result

    def candidate(self, point):
        """Разрешить точку фронта только в действительно выполненную оценку."""
        path = self.directory / "schedules" / (digest(point["schedule"]) + ".json")
        if not path.is_file():
            raise PlannerError("SYSTEM_DESIGN_UNEVALUATED", "L1 вернул вариант без выполненной оценки")
        sha = json.loads(path.read_text())["sha256"]
        source = self.directory / "candidates" / (sha + ".json")
        return source, checked_candidate(source.read_bytes(), point, sha), sha


def checked_candidate(raw, point, sha):
    """Проверить сохранённую оценку перед публикацией или выбором варианта."""
    payload = json.loads(raw)
    evaluation = payload["evaluation"]
    if (digest(payload) != sha or not evaluation["feasible"]
            or evaluation["schedule"]["name"] != point["schedule"]
            or evaluation["objectives"] != point["objectives"]
            or evaluation["objective_units"] != point["objective_units"]):
        raise PlannerError("SYSTEM_DESIGN_RESULT_CHANGED", "Точка не совпадает с сохранённой физической оценкой")
    return payload
