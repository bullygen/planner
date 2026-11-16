/* Русский клиент: вычисления и проверки принадлежат серверным операциям. */
'use strict';
const extensions=UIExtensions.create();
const $ = id => document.getElementById(id);
const state = {csrf: null, user: null, projectId: null, project: null, fingerprint: null, selected: null, catalogue: null, jobs: [], selectedJob: null, tab: 'overview'};
const labels = {MissionAllocation:'Назначения программы',MissionProgress:'Уточнение миссии',DataProduct:'Данные',CandidateSearchResult:'Результаты поиска',ExperimentIntent:'Научные задачи', ScenarioSnapshot:'Сценарии', ScheduleCandidate:'Расписания', PlanEvaluation:'Результаты эксперимента', TwinRunResult:'Исполнение', SyntheticDataset:'Измерения', ScienceEvaluation:'Научные результаты', OptimizationResult:'Поиск и Парето', EnsembleResult:'Ансамбли', ConstraintSpec:'Ограничения', RoutineDefinition:'Процедуры', PlanNode:'Блоки и иерархия', RunManifest:'Паспорта расчётов', ProjectMetadata:'Описание', PipelineDefinition:'Последовательности расчётов', TrainingRun:'Обучение', ModelRegistryEntry:'Модели',ScenarioGeneratorConfig:'Конфигурации датасетов',TrainingInstances:'Исходные задачи',TeacherPlans:'Обучающие планы',DatasetManifest:'Датасеты',BenchmarkRun:'Сравнения планировщиков'};
const operations = {run_task:'Выполнить шаг сценария',schedule:'Построить расписание', evaluate:'Рассчитать весь эксперимент', optimize:'Исследовать варианты', assess:'Оценить неопределённость', simulate:'Моделировать исполнение', check:'Проверить ограничения', repair:'Исправить расписание', synthesize:'Сформировать измерения', infer:'Получить научную оценку', dataset:'Собрать датасет',dataset_aggregation:'Расширить датасет планами модели', train:'Обучить модель', benchmark:'Сравнить модель',propose:'Построить с обученной моделью',promote_model:'Изменить допуск модели',register_model:'Зарегистрировать экспериментальную модель',generate_training_instances:'Сформировать задачи',solve_teacher:'Рассчитать планы учителя',perturb_plans:'Добавить варианты планов',select_simulation_batch:'Выбрать планы для моделирования',simulate_training:'Рассчитать исполнение L3',run_science_generator:'Рассчитать научные метрики L4',build_dataset:'Сохранить датасет'};
const trainingTypes = ['ScenarioGeneratorConfig','TrainingInstances','TeacherPlans','DatasetManifest','TrainingRun','ModelRegistryEntry','BenchmarkRun'];
Object.assign(operations,{instantiate_routine:'Добавить цель из процедуры'});

function operationInputAllowed(key,o){const descriptor=state.catalogue?.public_operations?.[key];if(!descriptor||!o||key==='run_task'||!descriptor.interfaces.includes('http')||descriptor.side_effect_class==='read')return false;const formats=descriptor.input_format_variants?.[o.type]||descriptor.input_formats;if(formats?.length&&!formats.includes(o.format_id))return false;return descriptor.input_types.includes(o.type)||descriptor.input_types.includes('object');}
function operationAllowed(key,o){if(!extensions.allow('operationAllowed',key,o))return false;if(o?.type!=='PlanNode')return true;if(key==='reference_block')return ['FROZEN','REFERENCE'].includes(o.mode);if(key==='edit_block')return ['FREE','PARAMETERIZED'].includes(o.mode);if(key==='expand_block')return o.mode==='EXPANDABLE'&&o.expansion_allowed;return true;}
Object.assign(operations,{freeze:'Сохранить выбранные действия блоком',reference_block:'Сослаться на версию блока',fork_block:'Создать редактируемую ветвь',edit_block:'Изменить параметры блока',expand_block:'Раскрыть блок',insert_block:'Вставить сохранённый блок',move_block:'Сдвинуть блок целиком',advance_horizon:'Зафиксировать выполненную часть',prepare_optimization:'Создать задачу оптимизации из плана'});
const statuses = {QUEUED:'В очереди',RUNNING:'Выполняется',PAUSED:'Приостановлен',CANCELLED:'Отменён',COMPLETE:'Завершён',FAILED:'Ошибка',FEASIBLE:'Проверен',INFEASIBLE:'Нарушены ограничения',DRAFT:'Требуется проверка',PARTIAL:'Частичный',TIMEOUT:'Исчерпан бюджет'};
const roleNames = {viewer:'Просмотр',planner:'Планирование',admin:'Администратор'};
function node(tag, text, cls) { const n=document.createElement(tag); if(text!==undefined)n.textContent=text; if(cls)n.className=cls; return n; }
function button(text, action, cls) { const b=node('button',text,cls); b.type='button'; b.addEventListener('click',guard(action)); return b; }
function json(value) { return JSON.stringify(value,null,2); }
function notify(message, error=false) { $('notice').hidden=false; $('notice').className='notice'+(error?' error':''); $('notice').textContent=message; }
function guard(fn) { return async event=>{try {await fn(event);}catch(error){notify(error.message,true);}}; }
function bind(id, fn, event='click') { $(id).addEventListener(event,guard(fn)); }
async function api(path, options={}) {
  const method=options.method||'GET'; const headers={...(options.headers||{})};
  if(!['GET','HEAD'].includes(method) && state.csrf) headers['x-csrf-token']=state.csrf;
  if(options.json!==undefined){headers['content-type']='application/json';options.body=json(options.json);delete options.json;}
  const response=await fetch(path,{credentials:'same-origin',...options,headers});
  if(!response.ok){let data;try{data=await response.json();}catch{data={message:'Ошибка сервера '+response.status};} if(response.status===401 && !path.endsWith('/login'))signedOut(); throw new Error((data.message||'Ошибка запроса')+(data.code?' · '+data.code:''));}
  if(options.raw)return response;
  return response.json();
}
function projectURL(suffix='') { if(!state.projectId)throw new Error('Сначала откройте проект.');return '/api/projects/'+encodeURIComponent(state.projectId)+suffix; }
function items(){return Object.values(state.project?.items||{});}
function canWrite(){return state.user && state.user.role!=='viewer';}
function current(){if(!state.selected)throw new Error('Выберите объект в дереве проекта.');return state.selected;}
function getSchedule(){const o=current();const s=o.type==='ScheduleCandidate'?o:o.schedule;if(!s)throw new Error('Выберите расписание или результат его исполнения.');return s;}
function signedOut() {state.csrf=null;state.user=null;$('workspace').hidden=true;$('login').hidden=false;$('password').value='';}
async function signedIn(result){state.csrf=result.csrf_token;state.user=result.user;$('login').hidden=true;$('workspace').hidden=false;$('identity').textContent=result.user.username+' · '+roleNames[result.user.role];const passwordAccess=result.auth_required!==false;$('logout').hidden=!passwordAccess;$('password-settings').hidden=!passwordAccess;$('admin-tab').hidden=!passwordAccess||result.user.role!=='admin';state.catalogue=await api('/api/catalogue');await extensions.load(state.catalogue.web_extensions||[],extensionHost);for(const [key,descriptor] of Object.entries(state.catalogue.public_operations||{}))if(descriptor.interfaces.includes('http')&&descriptor.side_effect_class!=='read')operations[key]=extensions.mapping('operations')[key]||operations[key]||descriptor.description?.split('\n')[0]||key;const examples=$('demo-scenario');examples.replaceChildren();for(const [key,item] of Object.entries(state.catalogue.examples||{})){const option=node('option',item.title);option.value=key;examples.append(option);}if(state.catalogue.default_example)examples.value=state.catalogue.default_example;$('demo').disabled=!examples.children.length;const forms=$('input-form-type');forms.replaceChildren();for(const [key,form] of Object.entries(state.catalogue.input_forms||{})){const option=node('option',form.title);option.value=key;forms.append(option);}const copyOption=node('option','Копия выбранной задачи');copyOption.value='__copy__';forms.append(copyOption);await refreshResourceSettings();$('user-manual').hidden=!state.catalogue.manual_url;$('uncertainty-help').hidden=!state.catalogue.manual_url;if(state.catalogue.manual_url)$('user-manual').href=state.catalogue.manual_url;$('api-reference').hidden=!state.catalogue.reference_url;if(state.catalogue.reference_url)$('api-reference').href=state.catalogue.reference_url;await refreshProjects();await refreshJobs();}
async function refreshProjects(selectId=null){const list=await api('/api/projects');const select=$('project-select');select.replaceChildren(node('option','Выберите проект'));select.firstChild.value='';for(const p of list){const option=node('option',p.title+(p.archived?' · архив':''));option.value=p.id;select.append(option);}const id=selectId||state.projectId;if(id&&list.some(p=>p.id===id)){select.value=id;await openProject(id);}}
async function openProject(id){if(!id)return;const sameProject=id===state.projectId;if(id!==state.projectId&&!discardConfigurationEdits()){$('project-select').value=state.projectId||'';return;}const result=await api('/api/projects/'+encodeURIComponent(id));state.projectId=id;state.project=result.project;state.fingerprint=result.fingerprint;const metadata=state.project.items.metadata;$('project-title').textContent=metadata?.title||id;$('project-kind').textContent=metadata?.archived?'Архив проекта':'Проект: '+id;$('archive-project').textContent=metadata?.archived?'Вернуть из архива':'Архивировать';if(state.selected && state.project.items[state.selected.name])selectObject(state.selected.name,false,sameProject);else clearSelection(sameProject);renderObjects();renderOverview();await refreshJobs();}
function clearSelection(preserveDraft=false){
  state.selected=null;constraintCoverage.reset();
  $('current-object').textContent='Объект не выбран';
  const loaded=configurationEditor.load(null,{preserve:preserveDraft});
  if(loaded)$('editor-title').textContent='Выберите объект в дереве проекта';
  $('operation-attributes').value='{}';
  $('load-payload').disabled=true;
  if(loaded)renderFields(null);else refreshConfigurationHelp();renderOperations();renderPlan();renderScience();extensions.emit('renderSelection',state.selected);renderTraining();
}
function renderObjects(){const list=$('object-list');list.replaceChildren();const search=$('object-search').value.toLowerCase();const groups={};for(const o of items()){if(!o.name.toLowerCase().includes(search))continue;(groups[o.type]??=[]).push(o);}for(const [type,objects] of Object.entries(groups)){list.append(node('div',labels[type]||type,'object-group-title'));for(const o of objects){const b=button('',()=>selectObject(o.name),'object-item'+(state.selected?.name===o.name?' active':''));b.title=o.name;b.append(node('span','◇'),document.createTextNode(o.name));list.append(b);}}$('object-count').textContent=items().length+' объектов';}
function card(label,value,description=''){const c=node('div',undefined,'card');c.append(node('small',label),node('strong',value===null?'—':String(value)),node('p',description));return c;}
// Подсказка относится к выбранной версии; общая инструкция находится в справке.
function renderOverview(){
  const o=state.selected;
  let message='Создайте проект или импортируйте сохранённый.';
  if(state.projectId){
    message=items().some(x=>x.type!=='ProjectMetadata')?'Выберите задачу или результат в дереве слева.':'Добавьте учебный пример или импортируйте проект.';
    if(o){
      const hints={
        ExperimentIntent:'Проверьте цели и ограничения на вкладке «Конфигурация», затем нажмите «Построить расписание».',
        TwinRunResult:o.success?'Откройте «Результаты» для просмотра телеметрии. Чтобы получить измерения, выберите «Сформировать измерения» на вкладке «Конфигурация».':'Откройте «Результаты» и разберите нарушения. Исправьте расписание или исходную конфигурацию, затем повторите расчёт.',
        PlanEvaluation:o.feasible?'Откройте «Результаты» и сравните научные метрики. Расписание доступно на отдельной вкладке.':'Откройте «Расписание» и разберите причины отказа перед повторным расчётом.',
        SyntheticDataset:'На вкладке «Конфигурация» нажмите «Получить научную оценку».',
        ScienceEvaluation:'Откройте «Результаты» и проверьте метрики вместе с единицами и областью применимости.',
        OptimizationResult:'Откройте «Результаты» и сравните метрики рассчитанных вариантов.',
        EnsembleResult:'Откройте «Результаты» и проверьте статистику отказов и неопределённость оценок.',
        ScenarioGeneratorConfig:'На вкладке «Обучение и модели» проверьте параметры и нажмите «Собрать датасет».',
        DatasetManifest:'На вкладке «Обучение и модели» проверьте параметры и нажмите «Обучить модель».',
        ConstraintSpec:'Задайте условие ограничения в expression.source и сохраните новую версию.'
      };
      message=extensions.value('overviewHint',o)||hints[o.type]||'Проверьте выбранный объект на вкладке «Конфигурация». Доступные действия находятся под редактором.';
      if(o.type==='ScheduleCandidate')message=o.status==='FEASIBLE'?'На вкладке «Расписание» нажмите «Моделировать исполнение». После ручной правки повторно проверьте ограничения.':'Откройте «Расписание»: проверьте ограничения или исправьте план перед моделированием.';
    }
  }
  if(!canWrite()&&state.projectId)message='Выберите сохранённое расписание или результат в дереве слева для просмотра.';
  $('next-step').textContent=message;
}

function tab(name){state.tab=name;document.querySelectorAll('.view').forEach(x=>x.hidden=x.id!=='view-'+name);document.querySelectorAll('[data-tab]').forEach(x=>x.classList.toggle('active',x.dataset.tab===name));if(name==='files')refreshFiles().catch(e=>notify(e.message,true));if(name==='admin')refreshUsers().catch(e=>notify(e.message,true));if(name==='training')renderTraining();if(name==='science')loadTelemetry().catch(e=>notify(e.message,true));}
const constraintCoverage = ConstraintCoverage.attach({host: $('constraint-coverage'), context: () => state, request: api});
const configurationEditor = ConfigurationEditor.attach({editor: $('json-editor'), host: $('configuration-changes'),
  saveButton: $('save-config'), catalogue: () => state.catalogue, canWrite,
  changed: () => refreshConfigurationHelp()});
const moduleSelector = ModuleSelector.attach({editor: $('json-editor'), host: $('module-selector'),
  catalogue: () => state.catalogue, canWrite, changed: () => refreshConfigurationHelp()});
const inputFormEditor = InputFormEditor.attach({host: $('input-form'), editor: $('json-editor'),
  catalogue: () => state.catalogue, canWrite, project: () => state.project,
  describeInput: (name, adapter) => api(projectURL('/objects/'+encodeURIComponent(name)+'/tasks/inspect_system_input')+
    (adapter?'?adapter='+encodeURIComponent(adapter):'')),
  changed: () => refreshConfigurationHelp()});
function discardConfigurationEdits() {
  return !(configurationEditor.dirty() || programCalendar.dirty()) || window.confirm('Есть несохранённые изменения программы. Перейти без сохранения?');
}
const programCalendar = ProgramCalendar.attach({host: $('program-calendar'), context: () => state,
  canWrite: () => canWrite() && !configurationEditor.dirty(),
  persist: async (entity, origin) => {
    const result = await api('/api/projects/'+encodeURIComponent(origin.projectId)+'/operations/configure',
      {method:'POST',json:{fingerprint:origin.fingerprint,attributes:{entity}}});
    if(state.projectId===origin.projectId){
      state.project.items[result.result.name]=result.result;
      if(state.fingerprint===origin.fingerprint)state.fingerprint=result.fingerprint;
    }
    return result.result;
  },
  saved: async (entity, origin) => {
    if(state.projectId!==origin.projectId)return;
    if(state.selected?.name===origin.sourceName){selectObject(entity.name,false);tab('plan');}
    else renderObjects();
    notify('Сохранена новая программа. Выполните расчёт для проверки её исполнения.');
  },
  properties: name => {selectObject(name,false);tab('configuration');},
  openSource: name => openProgramCalendar(name),
  calculate: name => runOperation('evaluate_experiment_system',name,{})
});
function openProgramCalendar(name, requestId) {
  if(!discardConfigurationEdits())return;
  selectObject(name,false,false);tab('plan');
  if(requestId)programCalendar.select(requestId);
}
function renderPlan() {
  renderSchedulePlan();
  const program = programCalendar.load(state.selected);
  $('schedule-panel').hidden=program;
}
// Справка использует тот же catalogue, что кнопки MSB; значения JSON не меняет.
const configurationHelpEditors = [
  ConfigurationHelp.attach({editor: $('json-editor'), host: $('configuration-parameter-help'), catalogue: () => state.catalogue}),
  ...['training', 'operation'].map(prefix => ConfigurationHelp.attach({editor: $(prefix === 'training' ? 'training-attributes' : 'operation-attributes'),
    host: $(prefix + '-parameter-help'), catalogue: () => state.catalogue,
    subject: () => state.selected, canWrite, project: () => state.project,
    operations: () => Object.entries(operations).filter(([key]) => operationInputAllowed(key,state.selected) && operationAllowed(key, state.selected))}))
];
function refreshConfigurationHelp() { configurationEditor.refresh(); configurationHelpEditors.forEach(editor => editor.refresh()); moduleSelector.refresh(); inputFormEditor.refresh(); }
function selectObject(name,changeTab=true,preserveDraft=!changeTab){if(changeTab&&!discardConfigurationEdits())return;const preserve=preserveDraft&&name===state.selected?.name;state.selected=state.project.items[name];if(!state.selected)return;constraintCoverage.reset();const o=state.selected;$('load-payload').disabled=false;$('current-object').textContent=(labels[o.type]||o.type)+' / '+o.name;const loaded=configurationEditor.load(o,{preserve});if(loaded){$('editor-title').textContent=o.name;$('advanced-configuration').open=!o.provenance?.input_form;renderFields(o.type);}else refreshConfigurationHelp();renderCandidates(0);renderObjects();renderOperations();renderPlan();renderScience();extensions.emit('renderSelection',state.selected);renderOverview();if(changeTab){const preferred=extensions.value('defaultTab',o);if(preferred)tab(preferred);else if(['ScheduleCandidate','TwinRunResult'].includes(o.type))tab('plan');else if(['PlanEvaluation','ScienceEvaluation','OptimizationResult','EnsembleResult','SyntheticDataset'].includes(o.type))tab('science');else if(trainingTypes.includes(o.type))tab('training');else tab('configuration');}if(trainingTypes.includes(o.type)){const defaults=o.type==='DatasetManifest'?state.catalogue.operation_defaults?.train:{};$('training-attributes').value=json(defaults||{});renderTraining();}}
function renderFields(type){refreshConfigurationHelp();$('constraint-help').hidden=type!=='ConstraintSpec';$('uncertainty-help-section').hidden=!state.catalogue?.manual_url||!['ExperimentIntent','ScenarioSnapshot','EnsembleResult','PipelineDefinition','ScenarioGeneratorConfig'].includes(type);$('type-reference').hidden=!type||!state.catalogue?.reference_url;if(type&&state.catalogue?.reference_url)$('type-reference').href='/reference/'+(state.catalogue.model_modules?.[type]||'mission_planner.domain.models').replaceAll('.','/')+'.html#'+encodeURIComponent(type);$('field-description').textContent=state.catalogue?.descriptions?.[type]||'';$('field-list').replaceChildren();for(const [key,value] of Object.entries(state.catalogue?.fields?.[type]||{})){$('field-list').append(node('dt',key),node('dd',state.catalogue?.field_descriptions?.[type]?.[key]||value));}}
function renderCandidates(page=0){
  const o=state.selected, view=state.catalogue?.data_views?.[o?.format_id];
  const visible=o?.type==='CandidateSearchResult'&&!!view;
  $('candidates-panel').hidden=!visible;
  const rows=$('candidates-rows'), pages=$('candidates-pages'), head=$('candidates-head');
  rows.replaceChildren();pages.replaceChildren();head.replaceChildren();
  if(!visible)return;
  $('candidates-title').textContent=view.title||'Варианты';
  const read=(root,path)=>String(path).split('.').reduce((value,key)=>value&&Object.prototype.hasOwnProperty.call(value,key)?value[key]:undefined,root);
  const candidates=o.candidates||[], size=100, first=page*size;
  $('candidates-count').textContent=candidates.length?`${first+1}–${Math.min(first+size,candidates.length)} из ${candidates.length}. ${view.instruction||''}`:'Варианты не найдены.';
  for(const column of view.columns||[])head.append(node('th',column.label));
  if(view.selection)head.append(node('th','Выбор'));
  for(const row of candidates.slice(first,first+size)){
    const tr=node('tr');
    for(const column of view.columns||[]){const value=read(row,column.path);tr.append(node('td',value==null?'—':typeof value==='number'?formatMetric(value):String(value)));}
    if(view.selection){
      const td=node('td'), choose=button('Выбрать',()=>{
        const args={task:view.selection.task};
        for(const [key,binding] of Object.entries(view.selection.attributes||{}))args[key]=binding.row?read(row,binding.row):binding.object?read(o,binding.object):binding.value;
        $('operation-attributes').value=json(args);refreshConfigurationHelp();$('operation-attributes').closest('details').open=true;$('operation-attributes').focus();
      });
      choose.disabled=!canWrite()||!operationInputAllowed(view.selection.task,o);td.append(choose);tr.append(td);
    }
    rows.append(tr);
  }
  if(page>0)pages.append(button('Предыдущие',()=>renderCandidates(page-1)));
  if(first+size<candidates.length)pages.append(button('Следующие',()=>renderCandidates(page+1)));
}
function renderOperations(){extensions.emit('renderOperations',state.selected);const box=$('operation-buttons');box.replaceChildren();for(const [key,label] of Object.entries(operations)){if(operationInputAllowed(key,state.selected)&&operationAllowed(key,state.selected)){const b=button(label,()=>runOperation(key));b.disabled=!canWrite()||(state.catalogue?.public_operations?.[key]?.permissions.includes('admin')&&state.user.role!=='admin')||(['freeze','advance_horizon'].includes(key)&&state.selected.status!=='FEASIBLE')||extensions.any('operationDisabled',key,state.selected);box.append(b);}}if(!box.children.length)box.append(node('p','Для этого типа нет вычислительных операций.','muted'));}
async function runOperation(operation,objectName=null,attributes=null){attributes=attributes??extensions.value('operationAttributes',operation,objectName?state.project?.items?.[objectName]:state.selected);const descriptor=state.catalogue?.public_operations?.[operation];if(descriptor?.task){attributes={...(attributes??JSON.parse($(state.tab==='training'?'training-attributes':'operation-attributes').value)),task:descriptor.task};}operation=descriptor?.operation||operation;const name=objectName||current().name;const attrs=resourceAttributes(operation,attributes??JSON.parse($(state.tab==='training'?'training-attributes':'operation-attributes').value));const result=await api(projectURL('/operations/'+operation),{method:'POST',json:{object_name:name,fingerprint:state.fingerprint,attributes:attrs}});if(result.job){state.selectedJob=result.job.id;notify('Расчёт добавлен в очередь: '+(operations[operation]||operation));tab('jobs');await refreshJobs();}else{await openProject(state.projectId);selectObject(result.result.name);notify('Создана новая версия: '+result.result.name);}return result;}
async function loadPlot(imageId,kind,objectName){
  const image=$(imageId), projectId=state.projectId, ticket=String(Number(image.dataset.request||0)+1);
  image.dataset.request=ticket;image.hidden=true;
  const currentRequest=()=>image.dataset.request===ticket&&state.projectId===projectId&&state.selected?.name===objectName;
  let url;
  try{
    const field=kind==='resources'?$('plot-field').value:extensions.value('plotField',kind)||'';
    const response=await api(projectURL('/objects/'+encodeURIComponent(objectName)+'/plot/'+kind)+(field?'?field='+encodeURIComponent(field):''),{raw:true});
    const blob=await response.blob();if(!currentRequest())return;
    url=URL.createObjectURL(blob);const decoded=new Image();decoded.src=url;await decoded.decode();
    if(!currentRequest()){URL.revokeObjectURL(url);return;}
    if(image.dataset.url)URL.revokeObjectURL(image.dataset.url);
    image.src=url;image.dataset.url=url;image.dataset.objectName=objectName;image.hidden=false;
  }catch(error){if(url)URL.revokeObjectURL(url);if(currentRequest())throw error;}
}
function planningCapability(schedule, capability){const id=schedule?.scenario?.profile?.scheduler;return !!state.catalogue?.engines?.some(engine=>engine.kind==='scheduler'&&engine.plugin_id===id&&engine.capabilities?.[capability]===true);}
function renderSchedulePlan(){const o=state.selected;const programSource=ProgramCalendar.sourceName(o);const schedule=o?.type==='ScheduleCandidate'?o:o?.schedule;const list=$('plan-actions');list.replaceChildren();$('schedule-plot').hidden=true;$('violations').replaceChildren();extensions.emit('renderPlan',schedule,o);ExecutionSummary.renderConditions($('plan-state-conditions'),o);for(const id of ['check-plan','repair-plan','repair-window'])$(id).disabled=!schedule||!canWrite();$('simulate-plan').disabled=!schedule||!canWrite()||schedule.status!=='FEASIBLE';$('repair-window-details').hidden=!planningCapability(schedule,'local_window');$('plan-instruction').textContent=schedule?'Начало и длительность заданы в секундах от эпохи сценария. После правки нажмите «Проверить ограничения».':'Выберите расписание в дереве проекта или постройте его из научной задачи.';if(!schedule){$('plan-status').textContent='Расписание не выбрано';return;}SoftPreferences.render($('soft-preferences'),schedule);$('plan-status').textContent=statuses[schedule.status]||schedule.status;$('plan-status').className='badge'+(schedule.status==='FEASIBLE'?'':' bad');$('simulate-plan').disabled=!canWrite()||schedule.status!=='FEASIBLE';$('repair-window').disabled=!canWrite()||!planningCapability(schedule,'local_window');$('repair-window-start').value=Math.max(schedule.scenario.config.past_until_s||0,schedule.diagnostics?.search_window_s?.[0]||0,...extensions.values('repairStart',schedule));$('repair-window-end').value=schedule.diagnostics?.search_window_s?.[1]||schedule.scenario.horizon_s;for(const action of schedule.actions){const row=node('tr');row.append(node('td',action.name),node('td',action.target_id));const start=node('input');start.type='number';start.step='any';start.min='0';start.value=action.start_s;start.setAttribute('aria-label','Начало '+action.name);const duration=node('input');duration.type='number';duration.step='any';duration.min='0';duration.value=action.duration_s;duration.setAttribute('aria-label','Длительность '+action.name);const locked=action.locked||action.start_s<(schedule.scenario.config.past_until_s||0);start.disabled=duration.disabled=locked||!canWrite()||!!programSource;const a=node('td'),b=node('td');a.append(start);b.append(duration);row.append(a,b,node('td',action.resources.join(', ')));const edit=node('td');const apply=button(programSource?'Изменить программу':locked?'Зафиксировано':'Применить',()=>{if(programSource){const stamp=schedule.scenario.provenance?.system_program;const mapping={...stamp?.observation_goals,...stamp?.transfer_goals};const id=Object.keys(mapping).find(key=>mapping[key].includes(action.goal_id));openProgramCalendar(programSource,id);}else return runOperation('edit',schedule.name,{changes:[{action_id:action.name,patch:{start_s:Number(start.value),duration_s:Number(duration.value)}}]});});apply.disabled=programSource?(!canWrite()||!state.project?.items?.[programSource]):locked||!canWrite();edit.append(apply);row.append(edit);list.append(row);}for(const v of schedule.violations||[]){$('violations').append(node('div',v.message+' · '+v.code+(v.activity_ids?.length?' · '+v.activity_ids.join(', '):''),'violation'));}loadPlot('schedule-plot','schedule',o.name).catch(e=>notify(e.message,true));}
function formatMetric(v){if(typeof v==='boolean')return v?'Да':'Нет';if(typeof v==='number')return Math.abs(v)>0&&(Math.abs(v)<.001||Math.abs(v)>1e5)?v.toExponential(3):Number(v.toPrecision(5));return v;}


// Общее представление L1→L2: только сохранённые изменения семантических полей.
function renderDecisionChanges(o) {
  const panel=$('decision-changes');panel.replaceChildren();panel.hidden=o.type!=='PlanEvaluation';
  if(panel.hidden)return;
  const audit=o.provenance?.decision_changes;
  if(!audit){panel.append(node('p','Сравнение исходных и реализованных решений для этой оценки не сохранено.'));return;}
  const entries=audit.entries||[];
  panel.append(node('p',`Изменено полей: ${entries.length}. Сравнено: ${audit.compared_fields}. Скалярная мера изменения не определяется.`));
  const table=node('table'),controls=node('div');panel.append(table,controls);let offset=0;
  const draw=()=>{
    table.replaceChildren();controls.replaceChildren();
    const head=node('tr');for(const label of ['Поле','Запрошено','В расписании','Единицы'])head.append(node('th',label));table.append(head);
    for(const entry of entries.slice(offset,offset+100)){
      const row=node('tr');
      for(const value of [JSON.stringify(entry.path),entry.before_present?JSON.stringify(entry.before):'Не задано',entry.after_present?JSON.stringify(entry.after):'Отсутствует',entry.unit||'—'])row.append(node('td',value));
      table.append(row);
    }
    if(offset>0){const prev=node('button','Предыдущие 100');prev.addEventListener('click',()=>{offset-=100;draw();});controls.append(prev);}
    if(offset+100<entries.length){const next=node('button','Следующие 100');next.addEventListener('click',()=>{offset+=100;draw();});controls.append(next);}
  };draw();
}
function renderScience(){const o=state.selected||{},projectId=state.projectId;ExecutionSummary.render($('execution-summary'),o,{select:name=>{if(state.projectId===projectId)selectObject(name);},available:name=>state.projectId===projectId&&!!state.project?.items?.[name]});ExecutionSummary.renderConditions($('science-state-conditions'),o);const science=o.science||o;const metrics=science.metrics||o.objectives||o.summary||{};const units=science.metrics?(science.metric_units||{}):o.objectives?(o.objective_units||{}):(o.summary?.metric_units||{});const box=$('science-metrics');box.replaceChildren();for(const [key,value] of Object.entries(metrics)){if(!extensions.allow('metricVisible',o,key,units))continue;if(['number','boolean','string'].includes(typeof value)||value===null){const label=extensions.value('metricLabel',o,key)||extensions.mapping('metricLabels')[key]||key;box.append(card(units[key]?`${label}, ${units[key]}`:label,formatMetric(value)));}}$('applicability').textContent=(science.applicability||o.applicability||o.summary?.applicability||[]).join(' · ');$('science-json').textContent=json(o);extensions.emit('renderScience',o);renderDecisionChanges(o);$('science-plot').hidden=true;renderPlotChoices(o);state.telemetry=null;state.telemetryObject=null;$('plot-field').replaceChildren();$('telemetry-extrema').replaceChildren();$('telemetry-violations').replaceChildren();$('telemetry-failures').hidden=true;updatePlotControls();}
async function refreshJobs(){
  if(!state.user)return;
  state.jobs=await api('/api/jobs'+(state.projectId?'?project_id='+encodeURIComponent(state.projectId):''));
  $('job-count').textContent=state.jobs.filter(x=>['QUEUED','RUNNING'].includes(x.status)).length;
  const list=$('job-list');list.replaceChildren();
  if(!state.jobs.length)list.append(node('p','Нет расчётов. Выберите задачу и запустите её со вкладки конфигурации.','empty'));
  for(const job of state.jobs){
    const row=node('div',undefined,'job'+(state.selectedJob===job.id?' selected':''));
    row.dataset.jobId=job.id;
    const info=node('div');
    info.append(node('strong',job.object_name || 'Проект'));
    const title=button((operations[job.operation]||job.operation)+' · '+(statuses[job.status]||job.status),()=>{state.selectedJob=job.id;refreshJobs();});
    info.append(title,node('small',job.id.slice(0,12)+' · '+job.owner+' · '+new Date(job.created_at).toLocaleString('ru-RU')));
    info.append(node('small',resourceSummary(job.compute_budget)));
    if(Object.keys(job.progress).length)info.append(node('small',json(job.progress)));
    if(job.error)info.append(node('p',job.error,'error small'));
    const actions=node('div',undefined,'button-row');
    if(job.result_name)actions.append(button('Открыть результат',async()=>{await openProject(job.project_id);selectObject(job.result_name);$('notice').hidden=true;}));
    for(const [action,label] of [['pause','Пауза'],['resume','Продолжить'],['cancel','Отменить']]){
      if((action==='resume'&&job.status==='PAUSED')||(action!=='resume'&&['QUEUED','RUNNING'].includes(job.status))){
        const b=button(label,async()=>{
          const updated=await api('/api/jobs/'+job.id+'/'+action,{method:'POST'});
          notify(updated.status==='RUNNING'?({pause:'Расчёт приостанавливается.',cancel:'Расчёт останавливается.'}[action]):({PAUSED:'Расчёт приостановлен.',CANCELLED:'Расчёт отменён.',QUEUED:'Расчёт добавлен в очередь.'}[updated.status]||statuses[updated.status]));
          await refreshJobs();
        });
        b.disabled=!canWrite();actions.append(b);
      }
    }
    row.append(info,actions);list.append(row);
  }
  renderOverview();extensions.emit('jobsChanged',state.jobs);
}
async function refreshFiles(){if(!state.projectId)return;const files=await api(projectURL('/files'));const list=$('file-list');list.replaceChildren();for(const file of files){const row=node('div',undefined,'file-row');const a=node('a',file.path);a.href=projectURL('/files/'+file.path.split('/').map(encodeURIComponent).join('/'));a.download=file.path.split('/').pop();const del=button('В корзину',async()=>{const result=await api(a.href,{method:'DELETE'});$('restore-token').value=result.restore_token;notify('Файл перемещён в корзину. Код восстановления сохранён ниже.');await refreshFiles();});del.disabled=!canWrite();row.append(a,node('small',(file.size_bytes/1024).toFixed(1)+' КиБ'),del);list.append(row);}if(!files.length)list.append(node('p','Файлов пока нет.','empty'));}
function renderTraining(){refreshConfigurationHelp();const list=$('training-list');list.replaceChildren();for(const item of items().filter(x=>trainingTypes.includes(x.type)))list.append(button((labels[item.type]||item.type)+' / '+item.name,()=>selectObject(item.name)));if(!list.children.length)list.append(node('p','Добавьте конфигурацию датасета через учебный пример на вкладке «Обзор».','empty'));$('training-inspector').textContent=trainingTypes.includes(state.selected?.type)?json(state.selected):'';const box=$('training-operations');box.replaceChildren();const type=state.selected?.type?.toLowerCase();for(const [key,label] of Object.entries(operations)){if(operationInputAllowed(key,state.selected)){const b=button(label,()=>runOperation(key));b.disabled=!canWrite()||(state.catalogue?.public_operations?.[key]?.permissions.includes('admin')&&state.user.role!=='admin');box.append(b);}}extensions.emit('renderTraining',state.selected);}
async function refreshUsers(){if(state.user.role!=='admin')return;const users=await api('/api/admin/users');const list=$('user-list');list.replaceChildren();for(const user of users){const row=node('div',undefined,'file-row');row.append(node('span',user.username+' · '+roleNames[user.role]+(user.active?'':' · отключён')));const roles=node('select');for(const [value,label] of Object.entries(roleNames)){const option=node('option',label);option.value=value;roles.append(option);}roles.value=user.role;const active=node('input');active.type='checkbox';active.checked=!!user.active;active.setAttribute('aria-label','Активна учётная запись '+user.username);row.append(roles,active,button('Сохранить доступ',async()=>{await api('/api/admin/users/'+encodeURIComponent(user.username),{method:'PATCH',json:{role:roles.value,active:active.checked}});await refreshUsers();}));list.append(row);}}
// Все обработчики используют общую обработку ошибок и выводят серверные причины отказа.
bind('login-form',async event=>{event.preventDefault();$('login-error').textContent='';try{await signedIn(await api('/api/session/login',{method:'POST',json:{username:$('username').value,password:$('password').value}}));$('password').value='';}catch(error){$('login-error').textContent=error.message;}},'submit');
bind('logout',async()=>{await api('/api/session/logout',{method:'POST'});signedOut();});
bind('new-project',async()=>{const id=prompt('Имя каталога нового проекта (латинские буквы, цифры, дефис):');if(!id)return;const title=prompt('Название проекта:',id);if(title===null)return;await api('/api/projects',{method:'POST',json:{id,title}});await refreshProjects(id);tab('overview');});
bind('project-select',()=>openProject($('project-select').value),'change');bind('refresh-project',()=>openProject(state.projectId));bind('object-search',renderObjects,'input');
bind('clone-project',async()=>{const id=prompt('Имя копии проекта:');if(!id)return;await api(projectURL('/clone'),{method:'POST',json:{new_id:id}});await refreshProjects(id);});
bind('demo',async()=>{const scenario=document.getElementById('demo-scenario').value;if(!state.projectId){const id='example-'+Date.now();await api('/api/projects',{method:'POST',json:{id,title:state.catalogue.examples[scenario].title}});await refreshProjects(id);}const result=await api(projectURL('/demo'),{method:'POST',json:{fingerprint:state.fingerprint,scenario,seed:42}});await openProject(state.projectId);selectObject(result.result.name);notify(state.catalogue.examples[scenario].instruction);});
bind('goto-import',()=>tab('files'));
bind('verify-project',async()=>{$('integrity-output').textContent=json(await api(projectURL('/verify')));});
bind('export-project',()=>{window.location.href=projectURL('/bundle');});
bind('archive-project',async()=>{await api(projectURL('/archive'),{method:'POST',json:{archived:!state.project.items.metadata.archived,fingerprint:state.fingerprint}});await refreshProjects();});
bind('format-json',()=>{$('json-editor').value=json(JSON.parse($('json-editor').value));refreshConfigurationHelp();});
bind('save-config',async()=>{inputFormEditor.validate();const projectId=state.projectId,submittedText=$('json-editor').value;const entity=configurationEditor.prepareSave(Object.keys(state.project.items),Date.now());const result=await api(projectURL('/operations/configure'),{method:'POST',json:{fingerprint:state.fingerprint,attributes:{entity}}});if(state.projectId===projectId){const unchanged=$('json-editor').value===submittedText;if(unchanged)configurationEditor.load(null);await openProject(projectId);if(unchanged)selectObject(result.result.name);}notify('Сохранена новая версия конфигурации: '+result.result.name);});
function createInput() {
  if (!state.projectId) throw new Error('Сначала создайте или откройте проект.');
  if (!canWrite()) throw new Error('Создание доступно пользователю с правом изменения.');
  if (!discardConfigurationEdits()) return;
  const type=$('new-entity-type').value;
  let data={type,name:'new-'+Date.now()};
  if (type==='ExperimentIntent') {
    const id=$('input-form-type').value, form=state.catalogue.input_forms?.[id];
    if (id==='__copy__') {
      const original=state.selected?.type==='ExperimentIntent'?state.selected:items().find(x=>x.type==='ExperimentIntent');
      if (!original) throw new Error('Выберите существующую задачу для копирования.');
      data={...structuredClone(original),name:data.name};
    } else {
      if (!form) throw new Error('Установленный модуль не объявляет форму нового входа.');
      data=InputFormEditor.draft(form,id);
    }
  } else if (type==='ScenarioGeneratorConfig') {
    const original=items().find(x=>x.type===type);
    if (!original) throw new Error('Добавьте конфигурацию датасета или импортируйте подготовленный вход обучения.');
    data={...structuredClone(original),name:data.name};
  } else if(type==='ConstraintSpec') Object.assign(data,{kind:'hard',expression:{kind:'formula',source:'duration > 0'},owner:state.user.username,evidence_refs:[],approval_state:'draft',units:{duration_s:'s'}});
  else if(type==='RoutineDefinition') Object.assign(data,{kind:'service',parameters_schema:{},preconditions:[],effects:{},owner:state.user.username,evidence_refs:[]});
  else Object.assign(data,{profile:{name:'engines',type:'EngineProfile'},repair_limit:3,fidelity:'F1',steps:{}});
  clearSelection();
  configurationEditor.load(data,{template:true});
  $('editor-title').textContent='Новый объект';
  $('advanced-configuration').open=!data.provenance?.input_form;
  renderFields(data.type);tab('configuration');
}
bind('new-entity',createInput);
bind('new-intent',()=>{$('new-entity-type').value='ExperimentIntent';createInput();});

bind('load-payload',async()=>{if(!discardConfigurationEdits())return;const name=current().name,projectId=state.projectId;const data=await api(projectURL('/objects/'+encodeURIComponent(name)+'?materialize=true'));if(projectId!==state.projectId||name!==state.selected?.name)return;configurationEditor.load(data);refreshConfigurationHelp();notify('Числовые массивы загружены из хранилища.');});
bind('check-plan',()=>runOperation('check',getSchedule().name,{}));bind('repair-plan',()=>runOperation('repair',getSchedule().name,selectedRecoveryFeedback()));bind('simulate-plan',()=>runOperation('simulate',getSchedule().name,{}));bind('repair-window',()=>{const start=Number($('repair-window-start').value),end=Number($('repair-window-end').value);if(!Number.isFinite(start)||!Number.isFinite(end)||start<0||end<=start)throw new Error('Введите начало и конец непустого окна в секундах.');return runOperation('repair',getSchedule().name,{...selectedRecoveryFeedback(),window_s:[start,end]});});
bind('show-plot',async()=>{await preparePlot();await loadPlot('science-plot',$('plot-kind').value,current().name);});
bind('plot-kind',()=>{updatePlotControls();return preparePlot();},'change');
bind('plot-field',()=>{renderTelemetryField();return loadPlot('science-plot','resources',current().name);},'change');bind('refresh-jobs',refreshJobs);
bind('inspect-run',async()=>{if(!state.selectedJob)throw new Error('Выберите расчёт в очереди.');const response=await api('/api/jobs/'+state.selectedJob+'/artifacts/'+$('run-file').value,{raw:true});const text=await response.text();try{$('run-inspector').textContent=json(JSON.parse(text));}catch{$('run-inspector').textContent=text;}});
bind('refresh-files',refreshFiles);bind('upload-file',()=>{if($('upload-file').files[0])$('upload-path').value=$('upload-file').files[0].name;},'change');
bind('upload-button',async()=>{const file=$('upload-file').files[0];if(!file)throw new Error('Выберите файл.');await api(projectURL('/files/'+$('upload-path').value.split('/').map(encodeURIComponent).join('/')),{method:'PUT',body:file});await refreshFiles();notify('Файл сохранён.');});
bind('restore-file',async()=>{await api(projectURL('/restore/'+encodeURIComponent($('restore-token').value)),{method:'POST'});await refreshFiles();notify('Файл восстановлен.');});
bind('import-project',async()=>{const file=$('bundle-file').files[0],id=$('import-id').value;if(!file||!id)throw new Error('Выберите архив и задайте новое имя.');await api('/api/projects/'+encodeURIComponent(id)+'/bundle',{method:'PUT',body:file});await refreshProjects(id);notify('Проект импортирован, контрольные суммы проверены.');});
bind('new-user-form',async event=>{event.preventDefault();const form=event.currentTarget;const data=Object.fromEntries(new FormData(form));await api('/api/admin/users',{method:'POST',json:data});form.reset();await refreshUsers();},'submit');
bind('refresh-audit',async()=>{$('audit').textContent=json(await api('/api/admin/audit'));});
bind('password-form',async event=>{event.preventDefault();const form=event.currentTarget;await api('/api/session/password',{method:'POST',json:{new_password:new FormData(form).get('password')}});form.reset();$('help-dialog').close();signedOut();},'submit');
bind('help-button',()=>$('help-dialog').showModal());bind('close-help',()=>$('help-dialog').close());
document.querySelector('.tabs').addEventListener('click',event=>{const b=event.target.closest('[data-tab]');if(b)tab(b.dataset.tab);});
let polling=false;setInterval(async()=>{if(!state.user||polling)return;polling=true;try{await refreshJobs();}catch(error){notify(error.message,true);}finally{polling=false;}},5000);







// Общий inspector L3. Список сигналов задаётся сохранённым результатом сценария.
function updatePlotControls(){
 const resources=$('plot-kind').value==='resources';
 $('plot-field-label').hidden=!resources;$('telemetry-inspector').hidden=!resources;
 $('plot-field').disabled=!state.telemetry?.fields.length;
 $('show-plot').disabled=!state.selected||(resources&&!state.telemetry?.fields.length);
 if(resources&&!state.telemetry)$('telemetry-instruction').textContent='Выберите проверенное расписание или результат моделирования.';
 extensions.emit('plotControls',$('plot-kind').value);
}
function renderPlotChoices(o){
 const select=$('plot-kind');select.replaceChildren();
 const plots={resources:'Телеметрия',pareto:'Парето-фронт',...extensions.mapping('plots')};
 for(const [key,label] of Object.entries(plots)){if(!extensions.allow('plotAllowed',key,o))continue;const option=node('option',label);option.value=key;select.append(option);}
 const preferred=extensions.value('defaultPlot',o)||(o.type==='OptimizationResult'?'pareto':'resources');
 select.value=Object.hasOwn(plots,preferred)?preferred:'resources';
}
async function preparePlot(){if($('plot-kind').value==='resources')await loadTelemetry();await extensions.emitAsync('preparePlot',$('plot-kind').value);}
async function loadTelemetry(){
  if(state.tab!=='science'||$('plot-kind').value!=='resources'||!state.selected)return;
  const name=state.selected.name,projectId=state.projectId,key=projectId+'/'+name;
  if(state.telemetryObject===key)return;
  const ticket=(state.telemetryRequest||0)+1;state.telemetryRequest=ticket;
  $('telemetry-instruction').textContent='Загрузка доступных величин…';
  const result=await api(projectURL('/objects/'+encodeURIComponent(name)+'/telemetry'));
  if(state.telemetryRequest!==ticket||state.projectId!==projectId||state.selected?.name!==name)return;
  state.telemetry=result;state.telemetryObject=key;
  const select=$('plot-field');select.replaceChildren();
  for(const item of result.fields){const option=node('option',item.label+' · '+(item.unit||'единицы не указаны'));option.value=item.field;select.append(option);}
  if(result.default_field)select.value=result.default_field;
  updatePlotControls();renderTelemetryField();extensions.emit('telemetryLoaded',result);
  const box=$('telemetry-violations');box.replaceChildren();
  $('telemetry-failures').hidden=!result.violations_total;
  $('telemetry-failure-count').textContent='Нарушений: '+result.violations_total;
  for(const v of result.violations){
    const entry=node('div',undefined,'violation');entry.append(node('p',v.message+' · '+v.code));
    if(v.time_range?.length)entry.append(node('p','Время: '+v.time_range.join(' — ')+' с'));
    if(v.activity_ids?.length)entry.append(node('p','Действия: '+v.activity_ids.join(', ')));
    if(v.observed!==null&&v.observed!==undefined)entry.append(node('pre','Значение: '+json(v.observed)));
    if(v.limit!==null&&v.limit!==undefined)entry.append(node('pre','Предел: '+json(v.limit)));
    box.append(entry);
  }
  if(result.violations_total>result.violations.length)box.append(node('p','Показаны первые '+result.violations.length+'. Полный список — в JSON результата.'));
}
function renderTelemetryField(){
  const data=state.telemetry,item=data?.fields.find(f=>f.field===$('plot-field').value);
  $('telemetry-extrema').replaceChildren();$('telemetry-model').textContent='';
  if(!item){$('telemetry-instruction').textContent='Числовой трассы нет. Выберите результат моделирования или проверьте расписание.';return;}
  $('telemetry-instruction').textContent=(data.twin_success===false?'Моделирование завершилось с нарушениями. ':'')+'Эпоха: '+data.epoch_utc+'. Экстремумы относятся к сохранённым отсчётам.';
  for(const group of item.groups){const row=node('tr');row.append(node('td',group.label),node('td',String(group.samples)),node('td',String(formatMetric(group.minimum))),node('td',String(formatMetric(group.minimum_at_s))),node('td',String(formatMetric(group.maximum))),node('td',String(formatMetric(group.maximum_at_s))));if(group.below_zero_samples)row.className='error';$('telemetry-extrema').append(row);}
  const messages=(item.model_status||[]).map(x=>item.status_labels?.[x]||x);if(item.time_note)messages.push(item.time_note);
  if(item.zero_limit)messages.push('Отрицательный запас нарушает предел; нулевая граница отмечена на графике.');
  if(data.rejected_rows)messages.push('Пропущено записей без конечного времени: '+data.rejected_rows+'.');
  $('telemetry-model').textContent=messages.join(' · ');
}







function selectedRecoveryFeedback(){
  const o=state.selected,twin=o?.type==='TwinRunResult'?o:o?.twin;
  if(!twin?.feedback)return {};
  return {feedback:{type:'DynamicConstraintFeedback',name:'selected-execution',
    realized_durations:twin.feedback.realized_durations||{},violations:twin.feedback.violations||[]}};
}

// Публичные услуги оболочки; расширения не меняют ядро и не импортируются из проекта.
const extensionHost={$,state,node,button,bind,card,api,projectURL,formatMetric,canWrite,current,items,runOperation,selectObject,loadPlot,renderTelemetryField,updatePlotControls,operationInputAllowed,statuses,notify,operationLabel:key=>operations[key]||key};
api('/api/session').then(signedIn).catch(()=>signedOut());
