"""Общие MSB-вызовы внешнего L5, без зависимости от конкретной архитектуры."""
from planner.errors import PlannerError
from planner.operations.workflow import PlannerOperation
from planner.plugins.training.core.external import is_external, selected_trainer


class Train(PlannerOperation):
    """Обучить выбранную внешнюю архитектуру; состояние сохраняет её общий context."""
    OPERATION = 'train'

    def _train_experimentintent(self, obj, attributes):
        engine = selected_trainer(self.planner, obj, attributes.get('module'))
        inputs = {key:attributes[key] for key in ('training_data','initial_model') if key in attributes}
        return self.keep(engine.train(self.planner, obj, parameters=attributes.get('parameters'),
                                      resume=attributes.get('resume', False), **inputs))


class Propose(PlannerOperation):
    """Применить сохранённую внешнюю модель с независимой проверкой выбранными L2/L3."""
    OPERATION = 'propose'

    def _propose_experimentintent(self, obj, attributes):
        if 'request' in attributes or 'configuration' in attributes:
            raise PlannerError('INFERENCE_REQUEST_INVALID', 'Внешней модели передаются model_entry и sandbox')
        model = attributes.get('model_entry')
        if isinstance(model, str):
            model = self.planner.project.get_item(model)
        if not is_external(model):
            raise PlannerError('EXTERNAL_MODEL_REQUIRED', 'Нужна сохранённая внешняя модель')
        name = model.config['external_module'] if hasattr(model, 'config') else model.contract['module']
        engine = selected_trainer(self.planner, obj, name)
        return self.keep(engine.propose(self.planner, obj, model, sandbox=attributes.get('sandbox', False)))
