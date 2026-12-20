"""L1 меняет исходный опыт, затем заново вызывает подготовку и настоящие L2–L4.

В памяти находится один вариант. Его проект, включая результаты отдельных
двойников, сохраняется на диске; основной проект получает только итог поиска.
"""

import json
from copy import deepcopy
from pathlib import Path

from planner.runtime.extensions import collect_evaluation_inputs
from planner.runtime.system.programs import compile_system_program
from planner.domain import (
    EngineProfile,
    ExperimentIntent,
    Goals,
    MissionProject,
    PlanEvaluation,
    ModelSnapshot,
    ScheduleCandidate,
)
from planner.errors import PlannerError
from planner.ports.schema import checked_repair_limit
from planner.plugins.experiment.experiment_system import system_product
from planner.plugins.experiment.design.bindings import (
    bind_system,
    read_bound_system,
    restore_model,
)
from planner.plugins.experiment.design.variables import (
    DESIGN_KEY,
    DESIGN_DOMAIN,
    normalize_variables,
    parameter_target,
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
        self.repair_limit = checked_repair_limit(repair_limit)
        self.planner, self.directory = planner, Path(directory)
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
        self.fixed_inputs = self._input_manifest(self.sources, planner.registry.application_plugins())
        values = {}
        for spec in self.variables:
            if spec["kind"] == "participant":
                value = True
            else:
                _, value = parameter_target(self.system, self.snapshots, spec["targets"][0])
            # Исходный опыт может находиться вне исследуемого диапазона.
            values[spec["name"]] = max(spec["bounds"][0], min(spec["bounds"][1], value))
        self.identity = digest(
            {
                "binding": self.bound.provenance["binding_hash"],
                "variables": self.variables,
                "repair_limit": repair_limit,
            }
        )
        model_state = ModelSnapshot(
            name="system-design",
            domain=DESIGN_DOMAIN,
            epoch_utc=self.system["epoch_utc"],
            horizon_s=self.system["horizon_s"],
            time_quantum_s=baseline.snapshot.time_quantum_s,
            seed=baseline.seed,
            sandbox=baseline.snapshot.sandbox,
            profile=EngineProfile(name="system-design", outer=engine, scheduler="", twin=""),
            config={
                "objectives": deepcopy(baseline.snapshot.config.get("objectives", [])),
                DESIGN_KEY: {
                    "identity": self.identity,
                    "variables": deepcopy(self.variables),
                    "values": values,
                },
            },
        )
        self.intent = ExperimentIntent(
            name="system-design", snapshot=model_state, seed=baseline.seed, goals=Goals(name="uncompiled")
        )
        self.expected_snapshot = model_state.to_dict()
        self.decisions = [
            {"kind": "system_parameter", "name": spec["name"], "bounds": spec["bounds"], "type": "float"}
            for spec in self.variables
        ]

    def _proposal(self, intent):
        expected, actual = self.expected_snapshot, intent.snapshot.to_dict()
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
        return self._prepared_inputs(self._proposal(intent)[1])[1]

    def _prepared_inputs(self, snapshots):
        plugins = self.planner.registry.application_plugins()
        if self._input_manifest(self.sources, plugins) != self.fixed_inputs:
            raise PlannerError(
                "EVALUATION_INPUT_CHANGED", "Внешние входы исходного опыта изменились во время поиска"
            )
        sources = {name: type(self.sources[name]).from_dict(value) for name, value in snapshots.items()}
        return sources, self._input_manifest(sources, plugins)

    def _input_manifest(self, sources, plugins):
        inputs = {
            name: collect_evaluation_inputs(source, plugins)
            for name, source in sources.items()
            if isinstance(source, ExperimentIntent)
        }
        if self.joint_input is not None:
            return {'native_inputs':inputs, 'joint_science':collect_evaluation_inputs(self.joint_input, plugins)}
        return inputs

    def __call__(self, intent):
        """Вычислить один вариант и записать полное происхождение его результата."""
        if self.planner.control:
            self.planner.control()
        definition, snapshots, values = self._proposal(intent)
        sources, external_inputs = self._prepared_inputs(snapshots)
        candidate_id = digest({"design": self.identity, "values": values})
        project = MissionProject(name=self.planner.project.name)
        for source in sources.values():
            project.add_item(source)
        if self.workflow is not None:
            project.add_item(self.workflow.clone())
        child = self.planner.child_planner(
            project, self.directory / candidate_id,
            model_inputs=deepcopy(self.planner.engine_context.model_inputs),
            simulator_work_directory=self.planner.engine_context.simulator_work_directory,
            routine_registry=self.planner.routines,
        )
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
                    snapshot=intent.snapshot,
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
        if self._prepared_inputs(snapshots)[1] != external_inputs:
            raise PlannerError("EVALUATION_INPUT_CHANGED", "Внешние входы изменились во время оценки состава")
        if not result.feasible:
            return result
        payload = {"project": project.to_dict(), "binding_name": bound.name, "evaluation_name": result.name,
                   "design": result.provenance[DESIGN_KEY]}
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
        return source, checked_candidate(self.planner, source.read_bytes(), point, sha), sha


def checked_candidate(planner, raw, point, sha):
    """Проверить сохранённую оценку перед публикацией или выбором варианта."""
    if digest(raw) != sha:
        raise PlannerError("SYSTEM_DESIGN_RESULT_CHANGED", "Нарушена целостность сохранённой оценки")
    try:
        payload = json.loads(raw)
        project = MissionProject.from_dict(payload["project"])
        evaluation = planner.materialize(project.get_item(payload["evaluation_name"]))
        binding = planner.materialize(project.get_item(payload["binding_name"]))
        matches = (evaluation.feasible and evaluation.schedule.name == point["schedule"]
                   and evaluation.objectives == point["objectives"] and evaluation.objective_units == point["objective_units"]
                   and isinstance(payload["design"]["values"], dict))
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise PlannerError("SYSTEM_DESIGN_RESULT_CHANGED", "Нарушена структура сохранённой оценки") from error
    if not matches:
        raise PlannerError("SYSTEM_DESIGN_RESULT_CHANGED", "Точка не совпадает с сохранённой физической оценкой")
    saved = evaluation.to_dict()
    saved["provenance"][DESIGN_KEY] = payload["design"]
    return {"project": payload["project"], "bindings": binding.to_dict(), "evaluation": saved,
            "values": payload["design"]["values"]}
