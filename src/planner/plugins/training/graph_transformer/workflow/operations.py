"""MSB-операции встроенного графового Transformer; общие L5-вызовы наследуются.

Dataset использует scenario factories и зарегистрированные L3/L4. Ни одна
операция обучения не импортирует resource model для antennaarray.
"""

from planner.errors import PlannerError
from planner.operations.workflow import PlannerOperation
from planner.plugins.training.core.operations import Propose as ExternalPropose
from planner.plugins.training.core.operations import Train as ExternalTrain


class GenerateTrainingInstances(PlannerOperation):
    """Создать закреплённые за family/split instances по явной конфигурации."""
    OPERATION = "generate_training_instances"

    def _generate_training_instances_scenariogeneratorconfig(self, obj, attributes):
        from planner.plugins.training.graph_transformer.data.production import generate_instances
        return self.keep(generate_instances(self.planner, obj.config["generation"]))


class SolveTeacher(PlannerOperation):
    """Учитель выбранного прибора с несколькими seeds; штатный адаптер использует GDS."""
    OPERATION = "solve_teacher"

    def _solve_teacher_traininginstances(self, obj, attributes):
        from planner.plugins.training.graph_transformer.data.production import solve_teacher
        return self.keep(solve_teacher(self.planner, obj, restarts=attributes["restarts"],
                                       physical_checks=attributes.get("physical_checks", False)))


class PerturbPlans(PlannerOperation):
    """Сохранить teacher и локальные изменения, включая отрицательные примеры."""
    OPERATION = "perturb_plans"

    def _perturb_plans_teacherplans(self, obj, attributes):
        from planner.plugins.training.graph_transformer.data.production import perturb_plans
        return self.keep(perturb_plans(self.planner, obj, **attributes))


class SelectSimulationBatch(PlannerOperation):
    """Зафиксировать бюджет дорогих физических labels."""
    OPERATION = "select_simulation_batch"

    def _select_simulation_batch_teacherplans(self, obj, attributes):
        from planner.plugins.training.graph_transformer.data.production import select_simulation_batch
        return self.keep(select_simulation_batch(self.planner, obj, **attributes))


class SimulateTraining(PlannerOperation):
    """Сохранить результат L3 и телеметрию, доступные отдельной стадии L4."""
    OPERATION = "simulate_training"

    def _simulate_training_teacherplans(self, obj, attributes):
        from planner.plugins.training.graph_transformer.data.rollouts import simulate_batch
        return self.keep(simulate_batch(self.planner, obj, **attributes))


class RunScienceGenerator(PlannerOperation):
    """Рассчитать L4 из сохранённого L3 без повторения номинального исполнения."""
    OPERATION = 'run_science_generator'

    def _run_science_generator_teacherplans(self, obj, attributes):
        from planner.plugins.training.graph_transformer.data.rollouts import run_science_batch
        return self.keep(run_science_batch(self.planner, obj, **attributes))


class BuildDataset(PlannerOperation):
    """Episodes, prefix/ranking indices и manifest с train-only нормировкой."""
    OPERATION = "build_dataset"

    def _build_dataset_teacherplans(self, obj, attributes):
        from planner.plugins.training.graph_transformer.data.episodes import build_dataset
        return self.keep(build_dataset(self.planner, obj, **attributes))


class Dataset(PlannerOperation):
    """Одна сохраняемая MSB pipeline от family configuration до dataset manifest."""
    OPERATION = "dataset"

    def _dataset_scenariogeneratorconfig(self, obj, attributes):
        from planner.plugins.training.graph_transformer.workflow.pipelines import dataset_pipeline
        result = self.planner.pipeline(dataset_pipeline(obj.config, source=obj))
        return result.output


class Train(ExternalTrain):
    """Обучить модель и сохранить её вместе с настройками и ссылкой на учебные данные."""
    OPERATION = "train"

    def _train_datasetmanifest(self, obj, attributes):
        from planner.plugins.training.graph_transformer.learning.trainer import train_model
        from planner.plugins.training.graph_transformer.workflow.results import attach_training_result
        result = train_model(self.planner, obj, attributes["configuration"])
        return self.keep(attach_training_result(self.planner, result))


class RegisterModel(PlannerOperation):
    """Регистрация только после успешного benchmark; production включается отдельно."""
    OPERATION = "register_model"

    def _register_model_trainingrun(self, obj, attributes):
        from planner.plugins.training.graph_transformer.evaluation.approval import checked_benchmarks
        from planner.plugins.training.graph_transformer.model.model_artifacts import (
            candidate_from_training,
        )
        entry = candidate_from_training(self.planner, obj)
        entry.benchmark = checked_benchmarks(self.planner, entry, attributes)
        return self.keep(entry)


class Propose(ExternalPropose):
    """Запросить learned план L2 или отбор кандидатов L1 с явной областью проверки."""
    OPERATION = "propose"

    def _propose_experimentintent(self, obj, attributes):
        from planner.plugins.training.core.external import is_external
        if 'training_run' in attributes:
            from planner.domain import TrainingRun
            from planner.plugins.training.graph_transformer.inference.engine import infer_schedule
            from planner.plugins.training.graph_transformer.model.model_artifacts import candidate_from_training
            if not obj.scenario.sandbox:
                raise PlannerError('MODEL_NOT_APPROVED','Проверка учебных весов доступна только в sandbox')
            if set(attributes)!={'training_run','configuration'}:
                raise PlannerError('INFERENCE_REQUEST_INVALID','Для учебного предложения укажите training_run и configuration')
            run=attributes['training_run']
            if isinstance(run,str):
                run=self.planner.project.get_item(run)
            if not isinstance(run,TrainingRun):
                raise PlannerError('MODEL_TRAINING_INCOMPLETE','Выберите завершённый TrainingRun')
            entry=candidate_from_training(self.planner,self.planner.materialize(run))
            return self.keep(infer_schedule(self.planner,entry,obj,attributes['configuration']))
        if 'request' in attributes and ('model_entry' in attributes or 'configuration' in attributes):
            raise PlannerError('INFERENCE_REQUEST_INVALID', 'Используйте request либо model_entry/configuration')
        model = attributes.get('model_entry')
        if isinstance(model, str):
            model = self.planner.project.get_item(model)
        if is_external(model):
            return super()._propose_experimentintent(obj, attributes)
        if 'request' in attributes:
            request = attributes['request']
            if isinstance(request, dict) and request.get('schema_version') == 'outer-planner-inference-1.0':
                from planner.plugins.training.graph_transformer.inference.outer_request import (
                    propose_outer_request,
                )
                return self.keep(propose_outer_request(self.planner, request, expected_intent=obj))
            from planner.plugins.training.graph_transformer.inference.inference_request import (
                propose_request,
            )
            return self.keep(propose_request(self.planner, attributes['request'], expected_intent=obj))
        engine = self.planner.registry.get("scheduler", "learned")
        return self.keep(engine.propose(obj, attributes["model_entry"], attributes["configuration"]))


class Benchmark(PlannerOperation):
    """Одинаковые test/OOD instances, GDS baseline и заранее заданные критерии допуска."""
    OPERATION = "benchmark"

    def _benchmark_trainingrun(self, obj, attributes):
        """Сравнить сохранённые веса до регистрации, используя те же L1/L2 engines."""
        from planner.plugins.training.graph_transformer.model.model_artifacts import (
            candidate_from_training,
        )
        entry = candidate_from_training(self.planner, obj)
        return self._benchmark_modelregistryentry(entry, attributes)

    def _benchmark_modelregistryentry(self, obj, attributes):
        from planner.domain import DatasetManifest
        from planner.plugins.training.graph_transformer.evaluation.benchmark import benchmark_model
        # MSB pipeline передаёт результат @dataset как объект; Python/UI также
        # могут выбрать уже сохранённый manifest по имени.
        dataset = attributes["dataset"]
        if isinstance(dataset, str):
            dataset = self.planner.project.get_item(dataset)
        if not isinstance(dataset, DatasetManifest):
            raise PlannerError("DATASET_REQUIRED", "Выберите DatasetManifest")
        from planner.plugins.training.graph_transformer.evaluation.approval import benchmark_role
        if benchmark_role(attributes["configuration"]) == "l1":
            from planner.plugins.training.graph_transformer.evaluation.outer_benchmark import (
                benchmark_outer,
            )
            return self.keep(benchmark_outer(self.planner, obj, dataset, attributes["configuration"]))
        return self.keep(benchmark_model(self.planner, obj, dataset, attributes["configuration"]))


class PromoteModel(PlannerOperation):
    """Записать в реестр модель, которая прошла проверки на контрольных задачах."""
    OPERATION = "promote_model"

    def _promote_model_modelregistryentry(self, obj, attributes):
        from planner.plugins.training.graph_transformer.evaluation.approval import checked_benchmarks
        state = attributes["state"]
        transitions = {"EXPERIMENTAL": {"VALIDATED", "REJECTED"}, "VALIDATED": {"PRODUCTION", "RETIRED", "REJECTED"},
                       "PRODUCTION": {"RETIRED"}, "RETIRED": set(), "REJECTED": set()}
        if state not in transitions[obj.state]:
            raise PlannerError("MODEL_PROMOTION_INVALID", "Недопустимый переход состояния model registry")
        record = {}
        if state in ("VALIDATED", "PRODUCTION"):
            record = checked_benchmarks(self.planner, obj, attributes)
        result = obj.clone()
        result.state, result.benchmark = state, record or obj.benchmark
        result.provenance = {**result.provenance, "parent_entry": obj.name, "transition": [obj.state, state]}
        return self.keep(result)


class CollectModelPlans(PlannerOperation):
    """Создать on-policy trajectories и выбрать часть для measured L3/L4 labels."""
    OPERATION = "collect_model_plans"

    def _collect_model_plans_traininginstances(self, obj, attributes):
        from planner.plugins.training.graph_transformer.model.model_artifacts import resolve_candidate
        from planner.plugins.training.graph_transformer.workflow.aggregation import (
            collect_model_plans,
        )
        entries = [resolve_candidate(self.planner, value) for value in attributes["models"]]
        return self.keep(collect_model_plans(self.planner, obj, entries, attributes["configuration"]))


class MergeDatasets(PlannerOperation):
    """Создать новую dataset revision, сохранив прежние holdout refs."""
    OPERATION = "merge_datasets"

    def _merge_datasets_datasetmanifest(self, obj, attributes):
        from planner.domain import DatasetManifest
        from planner.plugins.training.graph_transformer.workflow.aggregation import merge_datasets
        delta = attributes["delta"]
        if isinstance(delta, str):
            delta = self.planner.project.get_item(delta)
        if not isinstance(delta, DatasetManifest):
            raise PlannerError("DATASET_REQUIRED", "Delta должна быть DatasetManifest")
        return self.keep(merge_datasets(self.planner, obj, delta))


class DatasetAggregation(PlannerOperation):
    """MSB pipeline collect, measured L3/L4, delta dataset, новая revision."""
    OPERATION = "dataset_aggregation"

    def _dataset_aggregation_datasetmanifest(self, obj, attributes):
        from planner.domain import TrainingInstances
        from planner.plugins.training.graph_transformer.workflow.aggregation import (
            validate_aggregation_inputs,
        )
        from planner.plugins.training.graph_transformer.workflow.pipelines import stage_options
        simulation = stage_options("simulation", attributes["simulation"])
        science = stage_options("science", attributes.get("science", {}))
        dataset = stage_options("dataset", attributes.get("dataset", {}))
        instances = self.planner.project.get_item(attributes["instances"])
        if not isinstance(instances, TrainingInstances):
            raise PlannerError("TRAINING_INSTANCES_REQUIRED", "Нужна новая группа train instances")
        validate_aggregation_inputs(self.planner, obj, instances)
        result = self.planner.pipeline({
            "plans": {"operation": "collect_model_plans", "obj": instances, "models": attributes["models"],
                      "configuration": attributes["configuration"]},
            "simulated": {"operation": "simulate_training", "obj": "@plans", "attributes": simulation},
            "evaluated": {"operation": "run_science_generator", "obj": "@simulated", "attributes": science},
            "delta": {"operation": "build_dataset", "obj": "@evaluated", "attributes": dataset},
            "merged": {"operation": "merge_datasets", "obj": obj, "delta": "@delta"},
        })
        return result.output


OPERATIONS = (GenerateTrainingInstances, SolveTeacher, PerturbPlans, SelectSimulationBatch, SimulateTraining, RunScienceGenerator,
              BuildDataset, Dataset, Train, RegisterModel, Propose, Benchmark, PromoteModel,
              CollectModelPlans, MergeDatasets, DatasetAggregation)
