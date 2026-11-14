"""Общая форма сохранённой обработки: пары установленных модулей L4."""

from copy import deepcopy

from mission_planner.app.input_forms import InputForm
from mission_planner.domain import EngineProfile, PipelineDefinition
from mission_planner.plugins.science_channels import validate_channels


def analysis_workflow(name, channels, *, seed=None):
    """Создать стандартную последовательность MSB для результата конструктора."""
    validate_channels(channels)
    attributes = {'operation':'run_task', 'obj':'@execution', 'task':'analyze_execution_channels',
                  'channels':deepcopy(channels)}
    if seed is not None:
        if type(seed) is not int or seed < 0:
            raise ValueError('seed должен быть неотрицательным целым')
        attributes['seed'] = seed
    return PipelineDefinition(name=name, profile=EngineProfile(name='processing', outer='', scheduler=''),
                              fidelity='workflow', repair_limit=0, steps={'analysis':attributes},
                              provenance={'step_titles':{'analysis':'Обработка данных'}})


def _validate(entity):
    validate_channels(entity['steps']['analysis']['channels'])


def _validate_context(entity, planner):
    if planner is None:
        from mission_planner.errors import PlannerError
        raise PlannerError('INPUT_FORM_CONTEXT_REQUIRED', 'Для выбора модулей нужен проект')
    for channel in entity['steps']['analysis']['channels']:
        for kind in ('observation','science'):
            planner.registry.get(kind, channel[kind])


def processing_input_form():
    """Редактируются сами шаги, без второй копии конфигурации обработки."""
    text = {'type':'string', 'minLength':1, 'pattern':r'\S'}
    channel = {'type':'object', 'title':'Канал обработки', 'x-inline':True, 'additionalProperties':False,
        'required':['channel_id','observation','science'], 'properties':{
            'channel_id':{**text, 'title':'Название канала'},
            'observation':{**text, 'title':'Получение данных', 'x-engine-kind':'observation'},
            'science':{**text, 'title':'Обработка данных', 'x-engine-kind':'science'},
        }}
    step = {'type':'object', 'title':'Обработка после исполнения', 'x-inline':True, 'additionalProperties':False,
        'required':['operation','obj','task','channels'], 'properties':{
            'operation':{'const':'run_task', 'x-hidden':True},
            'obj':{'const':'@execution', 'x-hidden':True},
            'task':{'const':'analyze_execution_channels', 'x-hidden':True},
            'channels':{'type':'array','title':'Каналы обработки','minItems':1,
                        'x-unique-key':'channel_id','items':channel},
            'seed':{'type':'integer','minimum':0,'title':'Отдельное зерно обработки',
                    'description':'Без этого поля используется зерно рассчитанного опыта.'},
        }}
    draft = analysis_workflow('processing-draft', [{'channel_id':'Основной','observation':'ariadna_nominal','science':'workflow_science'}]).to_dict()
    draft['name'] = ''
    schema = {'type':'object','title':'Обработка результата опыта', 'required':['type','name','profile','steps'],
        'description':'Выберите генератор и обработчик. Номинальные модули проверяют только прохождение workflow.',
        'properties':{
            'type':{'const':'PipelineDefinition','x-hidden':True},
            'name':{**text,'title':'Имя версии обработки'},
            'profile':{'const':deepcopy(draft['profile']),'x-hidden':True},
            'repair_limit':{'const':0,'x-hidden':True},'fidelity':{'const':'workflow','x-hidden':True},
            'steps':{'type':'object','title':'Последовательность', 'x-inline':True, 'required':['analysis'],
                     'additionalProperties':False,'properties':{'analysis':step}},
        }}
    return InputForm(title='Обработка результата опыта',schema=schema,draft=draft,
                     validate=_validate,validate_context=_validate_context)
