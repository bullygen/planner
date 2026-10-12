"""MSB операции общей иерархии планов."""

from mission_planner.domain import PlanNode
from mission_planner.domain import hierarchy, plans
from mission_planner.errors import PlannerError
from mission_planner.operations.workflow import PlannerOperation


class ReferenceBlock(PlannerOperation):
    """Создать ссылку на сохранённую immutable версию блока."""
    OPERATION = "reference_block"

    def _reference_block_plannode(self, obj, attributes):
        """Снимок и hash остаются доступны после переносов проекта."""
        return self.keep(hierarchy.reference_node(obj, name=attributes.get("name", "reference")))


class ForkBlock(PlannerOperation):
    """Создать редактируемую ветвь без переноса статуса физической проверки."""
    OPERATION = "fork_block"

    def _fork_block_plannode(self, obj, attributes):
        """Режим и разрешённые параметры входят в новую версию."""
        return self.keep(hierarchy.fork_node(obj, name=attributes.get("name", "fork"),
            mode=attributes.get("mode", "FREE"), allowed_parameters=attributes.get("allowed_parameters"),
            parameter_bounds=attributes.get("parameter_bounds")))


class EditBlock(PlannerOperation):
    """Изменить FREE/PARAMETERIZED узел, соблюдая вложенные режимы."""
    OPERATION = "edit_block"

    def _edit_block_plannode(self, obj, attributes):
        """Пути используют стабильные ID действий и дочерних узлов."""
        return self.keep(hierarchy.edit_node(obj, attributes["changes"], name=attributes.get("name", "edited-block")))


class ExpandBlock(PlannerOperation):
    """Явно раскрыть разрешённый macro для последующего изменения структуры."""
    OPERATION = "expand_block"

    def _expand_block_plannode(self, obj, attributes):
        """expansion_allowed проверяется в самом узле, не в произвольном запросе."""
        return self.keep(hierarchy.expand_node(obj, name=attributes.get("name", "expanded")))


class InsertBlock(PlannerOperation):
    """Вставить сохранённый блок в новую версию расписания."""
    OPERATION = "insert_block"

    def _insert_block_schedulecandidate(self, obj, attributes):
        """block_name выбирает существующий объект проекта, не доверенный JSON receipt."""
        block = self.planner.project.get_item(attributes["block_name"])
        if not isinstance(block, PlanNode):
            raise PlannerError("BLOCK_TYPE", "Нужен узел плановой иерархии")
        return self.keep(plans.insert_block(obj, block, attributes["start_s"], attributes.get("state", {}),
            name="inserted", placement_id=attributes.get("placement_id"), goal_mapping=attributes.get("goal_mapping"),
            recheck=attributes.get("recheck", False)))


class MoveBlock(PlannerOperation):
    """Сдвинуть размещённый блок целиком внутри его разрешённого окна."""
    OPERATION = "move_block"

    def _move_block_schedulecandidate(self, obj, attributes):
        """Старый plan и внутренний content hash остаются неизменны."""
        return self.keep(plans.move_block(obj, attributes["placement_id"], attributes["start_s"],
                                         attributes.get("state", {}), name="moved"))


class AdvanceHorizon(PlannerOperation):
    """Зафиксировать прошлое для следующего causal repair."""
    OPERATION = "advance_horizon"

    def _advance_horizon_schedulecandidate(self, obj, attributes):
        """Начавшиеся действия сохраняются полностью, включая ещё не оконченное."""
        return self.keep(plans.advance_horizon(obj, attributes["past_until_s"], name="rolling"))


class PrepareOptimization(PlannerOperation):
    """Создать задачу L1 из расписания без копирования его больших трасс."""
    OPERATION = 'prepare_optimization'

    def _prepare_optimization_schedulecandidate(self, obj, attributes):
        """Само построение/оптимизация — отдельное действие с явными variables."""
        return self.keep(plans.intent_from_schedule(obj, name=attributes.get('name', 'optimization-input'),
                                                   seed=attributes.get('seed')))


OPERATIONS = (ReferenceBlock, ForkBlock, EditBlock, ExpandBlock, InsertBlock, MoveBlock, AdvanceHorizon, PrepareOptimization)
