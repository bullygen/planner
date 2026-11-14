"""Контракты всех уровней APS и сохраняемый корень проекта.

Времена внутри горизонта — SI-секунды от явно заданной UTC эпохи. Геометрические
векторы обязаны нести frame в конфигурации. MSB отвечает за типы, сериализацию,
fingerprint и rollback инвариантов; вычислительные массивы лежат в ArtifactRef.
"""

import math
import re
from datetime import datetime
from typing import Any, Literal, Optional

from msb_arch import BaseContainer, BaseEntity, Project, invariant


class Entity(BaseEntity):
    """Общая provenance и проверка обязательных полей поверх MSB."""

    provenance: dict[str, Any] = {}
    """Происхождение входов/результата: версии, источники, seed и статус подтверждения моделей."""
    payload_refs: dict[str, "ArtifactRef"] = {}
    """Ссылки на вынесенные большие поля. Для чтения данных используйте planner.materialize()."""
    required_fields = ()

    @invariant("Обязательные поля не могут быть пустыми")
    def _required(self):
        """MSB допускает None; доменный контракт сужает это для нужных полей."""
        return all(getattr(self, key) is not None for key in self.required_fields)


class TimeWindow(Entity):
    """Полуоткрытый интервал [start_s, end_s) внутри горизонта."""

    start_s: float
    """Начало, SI-секунды от эпохи сценария; внутри шаблона блока — от начала узла."""
    end_s: float
    """Исключённая правая граница окна, SI-секунды от эпохи сценария."""
    required_fields = ("start_s", "end_s")

    @invariant("Границы должны быть конечны и упорядочены")
    def _ordered(self):
        """Пустые и отрицательные временные окна запрещены."""
        return all(math.isfinite(v) for v in (self.start_s, self.end_s)) and 0 <= self.start_s < self.end_s


class ArtifactRef(Entity):
    """Ссылка на большой immutable файл, проверяемый по SHA-256."""

    relative_path: str
    """Путь immutable артефакта внутри проекта; абсолютные пути и выход за корень запрещены."""
    sha256: str
    """SHA-256 содержимого файла, 64 шестнадцатеричных символа; проверяется при чтении."""
    size_bytes: int
    """Размер содержимого файла в байтах."""
    media_type: str = "application/json"
    """MIME тип файла, например application/json или application/octet-stream."""
    role: str = "data"
    """Роль артефакта в данном расчёте: вход, веса, метрики, телеметрия и другие явные категории."""
    required_fields = ("relative_path", "sha256", "size_bytes")

    @invariant("Некорректный hash или размер артефакта")
    def _identity(self):
        """Проверить форму hash; containment проверяет хранилище."""
        return bool(re.fullmatch(r"[a-f0-9]{64}", self.sha256)) and self.size_bytes >= 0


class EngineSpec(Entity):
    """Установленный вычислительный plug-in и его версия контракта."""

    kind: Literal["outer", "scheduler", "twin", "observation", "science", "training"]
    """Уровень/роль движка: outer, scheduler, twin, observation, science или training."""
    plugin_id: str
    """ID установленного разрешённого плагина; это не Python путь из пользовательского проекта."""
    plugin_version: str
    """Версия реализации выбранного плагина."""
    implementation_digest: str
    """SHA-256 модуля, объявленных helper/native файлов и версий зависимостей плагина."""
    contract_version: str = "1.0"
    """Версия программного контракта взаимодействия уровней; registry проверяет совместимость."""
    capabilities: dict[str, Any] = {}
    """Явно объявленные возможности движка; отсутствие capability не означает её поддержку."""
    scenarios: list[str] = []
    """Сценарии, для которых разрешён этот движок. Registry отвергает несовместимый профиль."""
    config: dict[str, Any] = {}
    """Параметры конкретного движка или этапа; содержимое сохраняется в версии объекта."""
    required_fields = ("kind", "plugin_id", "plugin_version", "implementation_digest")


class EngineProfile(Entity):
    """Ссылки на разрешённые движки; project не задаёт Python entrypoint."""

    outer: str = "nsga"
    """ID движка поиска L1, например nsga или learned."""
    scheduler: str = "gds"
    """ID планировщика L2, например gds или learned."""
    twin: str = ""
    """ID выбранной модели исполнения L3."""
    observation: str = ""
    """ID выбранного генератора измерений L4."""
    science: str = ""
    """ID выбранного научного оценивателя L4."""
    config: dict[str, Any] = {}
    """Параметры конкретного движка или этапа; содержимое сохраняется в версии объекта."""


class ScenarioSnapshot(Entity):
    """Вход расчёта; новая рабочая конфигурация создаёт новый snapshot."""

    scenario: str
    """Идентификатор предметной области установленного плагина; список приборов не зашит в ядро."""
    epoch_utc: str
    """Исходная эпоха в ISO 8601 с явным UTC смещением, например 2026-10-09T00:00:00Z."""
    horizon_s: float
    """Полная длительность горизонта в SI-секундах от epoch_utc."""
    time_quantum_s: float
    """Квант временной сетки GDS в секундах; начала действий должны совпадать с сеткой."""
    frame: str = ""
    """Идентификатор системы координат; допустимость определяет физическая модель."""
    time_scale: Literal["UTC"] = "UTC"
    """Шкала исходной эпохи; данный контракт принимает UTC."""
    goal_reference_fields: dict[str, Literal["one", "many"]] = {}
    """Поля parameters со ссылками на одну цель или список целей; прочие строки не перепривязываются."""
    config: dict[str, Any] = {}
    """Физические входы, каталог, ограничения, objective definitions и параметры сценарных L1–L4 модулей."""
    profile: EngineProfile
    """Набор ID движков L1, L2, L3 и двух стадий L4."""
    seed: int = 42
    """Целочисленный seed воспроизводимого генератора случайных чисел."""
    sandbox: bool = True
    """Разрешает исследовательские входы. false включает production guards; само по себе не сертифицирует данные."""
    required_fields = ("scenario", "epoch_utc", "horizon_s", "time_quantum_s", "profile", "config")

    @invariant("Нужен идентификатор сценария")
    def _scenario_identifier(self):
        """Транспортное имя; поддержку проверяют выбранные EngineSpec.scenarios."""
        return isinstance(self.scenario, str) and bool(re.fullmatch(r"[a-z][a-z0-9_.-]{0,127}", self.scenario))

    @invariant("Нужна UTC эпоха и положительная конечная временная сетка")
    def _time(self):
        """Нулевые горизонты, naive timestamps и неявные единицы отвергаются."""
        try:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|\+00:00)", self.epoch_utc):
                return False
            epoch = datetime.fromisoformat(self.epoch_utc.replace("Z", "+00:00"))
            valid_epoch = epoch.utcoffset() is not None and epoch.utcoffset().total_seconds() == 0
            return valid_epoch and 0 < self.time_quantum_s <= self.horizon_s < math.inf
        except (ValueError, TypeError, AttributeError):
            return False


class ObservationGoal(Entity):
    """Цель, окна и допустимые режимы; target хранится отдельно в каталоге."""

    target_id: str
    """ID научной цели/источника в каталоге данного сценария."""
    kind: str
    """Декларативный вид действия/правила, который должен поддерживать выбранный сценарный модуль."""
    duration_s: float
    """Положительная длительность в SI-секундах. У цели — минимально требуемая экспозиция."""
    windows: list[TimeWindow] = []
    """Разрешённые временные окна. Действие должно целиком помещаться в одно из них."""
    resources: list[str] = []
    """ID эксклюзивных ресурсов: станции или аппарат; пересечения проверяются L2."""
    priority: float = 1.0
    """Неотрицательный приоритет цели для solver; не заменяет научную метрику L4."""
    optional: bool = False
    """Разрешает solver пропустить цель. false требует её исполнения для формальной допустимости."""
    parameters: dict[str, Any] = {}
    """Сценарные физические параметры действия с явными единицами и mapping к L3/L4."""
    required_fields = ("target_id", "kind", "duration_s")

    @invariant("Длительность положительна, приоритет неотрицателен")
    def _bounds(self):
        """Не допускать NaN и неопределённую длительность в сетку GDS."""
        return 0 < self.duration_s < math.inf and 0 <= self.priority < math.inf


class Goals(BaseContainer[ObservationGoal]):
    """Именованная коллекция целей с валидацией и lookup MSB."""


class ConstraintSpec(Entity):
    """Формальное правило с owner, evidence и состоянием утверждения."""

    kind: Literal["hard", "soft", "simulator_dependent"]
    """hard — обязательное правило, soft — предпочтение, simulator_dependent — проверка физическим двойником."""
    expression: dict[str, Any]
    """Hard: декларативные временные правила и формулы. Soft: formula/suitability с goal_ids либо precedence, с явными безразмерными предпочтениями; произвольный Python не исполняется."""
    owner: str = ""
    """Ответственный за инженерное правило или процедуру."""
    evidence_refs: list[str] = []
    """Ссылки на спецификацию, измерение или источник, подтверждающий правило/процедуру."""
    approval_state: Literal["draft", "reviewed", "released"] = "draft"
    """Статус согласования: draft, reviewed, released; production требует released."""
    units: dict[str, str] = {}
    """Явные единицы переменных ограничения."""
    violation_codes: list[str] = []
    """Коды нарушений L3, для которых это правило служит формализацией. Связь не заменяет checker или проверку физической модели."""
    version: int = 1
    """Номер сохраняемой версии определения."""
    required_fields = ("kind", "expression")


class RoutineDefinition(Entity):
    """Декларативная операция с предикатами, эффектами и mapping адаптера."""

    kind: str
    """Декларативный вид действия/правила, который должен поддерживать выбранный сценарный модуль."""
    version: str = "1.0"
    """Версия определения процедуры; применённая версия сохраняется в новом снимке задачи."""
    compiler_id: str | None = None
    """ID установленного сценарного обработчика, превращающего процедуру в цель L2; не путь Python."""
    scenarios: list[str] = []
    """Сценарии применения этой процедуры; проверяются вместе с областью установленного обработчика."""
    parameters_schema: dict[str, Any] = {}
    """JSON Schema Draft 2020-12 параметров вызова, без сетевых ссылок. Дополнительно проверяется контракт обработчика."""
    nominal_duration_model: str | None = None
    """ID поддерживаемой обработчиком модели номинальной длительности; неизвестный ID — ошибка."""
    resource_effect_model: str | None = None
    """ID физической модели ресурсов, применяемой установленным обработчиком/L3, без неявного default."""
    state_effect_model: str | None = None
    """ID модели изменения состояния, которой принадлежит исполнение процедуры."""
    preconditions: list[str] = []
    """Предикаты, которые необходимо проверить до исполнения процедуры."""
    effects: dict[str, Any] = {}
    """Сценарные параметры выбранных моделей эффектов; их формат проверяет обработчик, результат подтверждает L3."""
    abort_conditions: list[str] = []
    """Ссылки на условия прерывания. Обработчик обязан реализовать их либо явно отклонить."""
    simulator_action: str | None = None
    """Имя действия адаптера симулятора, реализующего процедуру."""
    science_hook: str | None = None
    """Имя обработчика генерации научных измерений, если процедура их производит."""
    owner: str = ""
    """Ответственный за инженерное правило или процедуру."""
    evidence_refs: list[str] = []
    """Ссылки на спецификацию, измерение или источник, подтверждающий правило/процедуру."""
    required_fields = ("kind",)


class ConstraintCoverageReport(Entity):
    """Постраничный отчёт о полноте правил; сам по себе не подтверждает допустимость плана."""

    context_ref: str | None = None
    """Имя выбранной задачи, сценария или результата; None означает только библиотеку проекта."""
    scenario_hash: str | None = None
    """Hash полного выбранного снимка, включая горизонт, профиль и конфигурацию."""
    counts: dict[str, int] = {}
    """Полное число записей каждой категории независимо от размера страницы."""
    items: dict[str, list[dict[str, Any]]] = {}
    """Страница каждой категории: правило/процедура, причина и ссылки на исходные объекты."""
    offset: int = 0
    """Смещение страницы внутри каждой категории."""
    page_size: int = 100
    """Максимум записей одной категории в ответе; от 1 до 200."""
    evidence_scope: str = "saved_project_results"
    """Отчёт читает сохранённые метаданные. Новый запуск L2/L3 и загрузка вынесенных массивов не выполняются."""


class ExperimentIntent(Entity):
    """Решение L1 до исполнения ограничений L2."""

    scenario: ScenarioSnapshot
    """Immutable снимок физических входов, временной системы и профиля движков."""
    goals: Goals
    """Именованная MSB коллекция научных/служебных целей с окнами и ресурсами."""
    decisions: dict[str, Any] = {}
    """Решения L1, например предпочтительные начала; ограничения всё равно исполняются L2."""
    seed: int = 42
    """Целочисленный seed воспроизводимого генератора случайных чисел."""
    initial_schedule: Optional["ScheduleCandidate"] = None
    """Исходное приближение расписания для GDS repair; не считается проверенным решением."""
    blocks: list["BlockPlacement"] = []
    """Размещённые версии иерархических блоков и их соответствие глобальным действиям/целям."""
    required_fields = ("scenario", "goals")


class Action(Entity):
    """Размещённое действие и физические параметры его исполнения."""

    goal_id: str
    """ID цели, которую исполняет действие; неизвестные и повторные исполнения проверяет L2."""
    kind: str
    """Декларативный вид действия/правила, который должен поддерживать выбранный сценарный модуль."""
    target_id: str
    """ID научной цели/источника в каталоге данного сценария."""
    start_s: float
    """Начало, SI-секунды от эпохи сценария; внутри шаблона блока — от начала узла."""
    duration_s: float
    """Положительная длительность в SI-секундах. У цели — минимально требуемая экспозиция."""
    resources: list[str] = []
    """ID эксклюзивных ресурсов: станции или аппарат; пересечения проверяются L2."""
    parameters: dict[str, Any] = {}
    """Сценарные физические параметры действия с явными единицами и mapping к L3/L4."""
    locked: bool = False
    """Защита полной записи действия от ручной правки и GDS repair."""
    block_id: str | None = None
    """ID размещения блока, которому принадлежит действие; None для самостоятельного действия."""
    required_fields = ("goal_id", "kind", "target_id", "start_s", "duration_s")

    @invariant("Действие имеет конечное время и положительную длительность")
    def _time(self):
        """Полуоткрытые интервалы позволяют касание концов без overlap."""
        return 0 <= self.start_s < math.inf and 0 < self.duration_s < math.inf

    def get_end_s(self) -> float:
        """Конец в SI-секундах относительно эпохи snapshot."""
        return self.start_s + self.duration_s


class Violation(Entity):
    """Нарушение, пригодное для объяснения и обратной связи L3 → L2."""

    code: str
    """Стабильный машинный код причины нарушения/неподтверждённого состояния."""
    message: str
    """Краткое объяснение причины для пользователя."""
    activity_ids: list[str] = []
    """Имена действий, затронутых нарушением."""
    time_range: list[float] = []
    """Временной интервал нарушения в секундах от эпохи сценария."""
    observed: Any = None
    """Измеренное/вычисленное значение нарушенной величины; None означает отсутствие значения."""
    limit: Any = None
    """Применённый предел или диапазон с единицами соответствующего физического поля."""
    severity: Literal["hard", "soft", "unknown"] = "hard"
    """hard — обязательное ограничение; soft — предпочтение; unknown — недостаточно подтверждения."""
    causal_tags: list[str] = []
    """Ссылки на причинный ресурс/подсистему для диагностики и repair."""
    required_fields = ("code", "message")


class ScheduleCandidate(Entity):
    """Версия расписания; подтверждение связано с hash его содержания."""

    scenario: ScenarioSnapshot
    """Снимок сценария, для которого построено это расписание."""
    actions: list[Action] = []
    """Полные записи размещённых действий; относительные времена используются только внутри PlanNode."""
    goals: Goals
    """Именованная MSB коллекция научных/служебных целей с окнами и ресурсами."""
    status: Literal["DRAFT", "FEASIBLE", "INFEASIBLE", "PARTIAL", "TIMEOUT"] = "DRAFT"
    """Статус версии расписания. После правки DRAFT, после проверки FEASIBLE/INFEASIBLE; TIMEOUT не доказывает неразрешимость."""
    violations: list[Violation] = []
    """Структурированные причины отказа проверки; сохраняются и для неуспешных планов."""
    checked_hash: str | None = None
    """Hash содержания подтверждённой версии. Любая правка делает старое подтверждение недействительным."""
    parent_ref: str | None = None
    """Имя исходной версии расписания, из которой получена эта версия."""
    repaired_decisions: dict[str, Any] = {}
    """Реализованные значения решений после L2; возвращаются в L1 вместо непочиненного генома."""
    diagnostics: dict[str, Any] = {}
    """Состояние solver, stop reason, сегменты и уровень выполненной проверки."""
    state_trace: list[dict[str, Any]] = []
    """Причинная последовательность состояний, рассчитанная при проверке текущей версии."""
    blocks: list["BlockPlacement"] = []
    """Размещённые версии иерархических блоков и их соответствие глобальным действиям/целям."""
    required_fields = ("scenario", "goals")


class BlockContract(Entity):
    """Область состояний, в которой допускается повторное использование блока."""

    pre_state_envelope: dict[str, list[float]] = {}
    """Допустимые значения состояния на входе: имя поля → [min, max]. Проверяются по фактической границе L3."""
    post_state_envelope: dict[str, list[float]] = {}
    """Допустимые значения состояния на выходе блока в тех же единицах, что телеметрия L3."""
    start_windows: list[TimeWindow] = []
    """Окна начала блока на общей временной оси сценария; правая граница исключена."""
    validated_config_hashes: list[str] = []
    """Hashes конфигураций, для которых разрешён повторный контракт; вычисляются configuration_hash(scenario)."""
    resource_envelopes: dict[str, Any] = {}
    """Имя ресурсного поля → [min, max] на интервале блока. Проверяются по сетке ресурсной модели и границам."""
    science_contract: dict[str, Any] = {}
    """Сохранённые научные требования/сводка блока. Произвольный словарь не является исполняемой формулой L4."""
    duration: dict[str, Any] = {}
    """Номинальная длительность блока в секундах и явно полученные quantiles; один прогон не создаёт квантили."""
    min_margin_summary: dict[str, Any] = {}
    """Сводка полученных минимальных запасов с их физическими единицами и областью проверки."""
    allowed_external_transitions: list[str] = []
    """Допустимые kind ближайших внешних действий до и после узла на каждом уровне. При совпадении границы проверяются все соседи; пустой список не ограничивает виды."""

    @invariant("Envelope должен содержать конечные упорядоченные границы")
    def _envelopes(self):
        """Единицы задаются именами полей/контекстом; NaN не является допуском."""
        return all(len(bounds) == 2 and all(math.isfinite(v) for v in bounds) and bounds[0] <= bounds[1]
                   for envelope in (self.pre_state_envelope, self.post_state_envelope)
                   for bounds in envelope.values())

    @invariant("Длительности контракта должны быть конечными и неотрицательными")
    def _duration(self):
        """Квантили задаются явно; контракт не выводит их из одиночного прогона."""
        if not self.duration:
            return True
        if set(self.duration) - {"nominal", "quantiles"}:
            return False
        return all(isinstance(v, (int, float)) and 0 <= v < math.inf
                   for v in [self.duration.get("nominal", 0), *self.duration.get("quantiles", {}).values()])


class PlanNode(Entity):
    """Mission → Campaign → Session → Block → Routine → Action."""

    level: Literal["mission", "campaign", "session", "block", "routine", "action"]
    """Уровень mission/campaign/session/block/routine/action; уровни потомков должны быть ниже родителя."""
    mode: Literal["FREE", "FROZEN", "PARAMETERIZED", "REFERENCE", "EXPANDABLE"] = "FREE"
    """Режим изменения: FREE, FROZEN, PARAMETERIZED, REFERENCE или EXPANDABLE."""
    children: list["PlanNode"] = []
    """Вложенные узлы с собственными ID, offset, bounds, constraints и режимом."""
    actions: list[Action] = []
    """Полные записи размещённых действий; относительные времена используются только внутри PlanNode."""
    contract: BlockContract | None = None
    """Условия применения данного блока; после fork/edit прежняя физическая проверка не наследуется."""
    reference: str | None = None
    """Имя immutable версии сохранённого блока; копия содержимого и hash сохраняются вместе со ссылкой."""
    allowed_parameters: list[str] = []
    """Разрешённые пути PARAMETERIZED узла, например actions/scan-0/duration_s."""
    expansion_allowed: bool = False
    """Явное разрешение раскрыть EXPANDABLE узел через отдельную операцию expand_block."""
    offset_s: float = 0.0
    """Смещение дочернего узла от начала родителя в секундах; размещение корня задаёт BlockPlacement.start_s."""
    bounds: list[TimeWindow] = []
    """Окна размещения целого узла в системе времени родителя; для корня — на временной оси сценария."""
    constraints: list[ConstraintSpec] = []
    """Локальные правила для действий и потомков узла; поддерживаются precedence и formula."""
    parameter_bounds: dict[str, Any] = {}
    """Область каждого разрешённого параметра: minimum/maximum или enum; без неё правка запрещена."""
    reference_hash: str | None = None
    """Hash точного содержимого ссылочной версии; изменение снимка нарушает REFERENCE."""
    goals: Goals | None = None
    """Именованная MSB коллекция научных/служебных целей с окнами и ресурсами."""
    routine_definitions: dict[str, Any] = {}
    """Снимки определений процедур целей этого дерева. Переносятся вместе с блоком; конфликт версий по одному имени запрещён."""
    required_fields = ("level",)

    @invariant("Смещение узла должно быть конечным и неотрицательным")
    def _offset(self):
        """Дочерние времена задаются относительно начала родительского узла."""
        return 0 <= self.offset_s < math.inf


class BlockPlacement(Entity):
    """Версия узла и явное соответствие его действий/целей глобальному плану."""

    node: PlanNode
    """Полный снимок версии размещённого узла иерархии."""
    start_s: float
    """Начало, SI-секунды от эпохи сценария; внутри шаблона блока — от начала узла."""
    action_map: dict[str, str]
    """Относительное имя действия в шаблоне → глобальное имя действия расписания."""
    goal_map: dict[str, str]
    """ID цели шаблона → ID цели глобального расписания."""
    created_goal_ids: list[str] = []
    """Глобальные ID целей, созданных insert_block. Только их окна перемещаются вместе с блоком; имена не определяют владение."""
    pre_state: dict[str, Any] = {}
    """Заявленное состояние для раннего precondition guard; оно не заменяет измеренную телеметрию L3."""
    configuration_revalidation: dict[str, Any] = {}
    """Результат полного L3 при смене конфигурации: hash контекста, дерева, размещения и телеметрии; исходный контракт не изменяется."""
    required_fields = ("node", "start_s", "action_map", "goal_map")

    @invariant("Старт блока должен быть конечным и неотрицательным")
    def _start(self):
        """Старт отсчитывается от UTC эпохи сценария в SI-секундах."""
        return 0 <= self.start_s < math.inf


class DynamicConstraintFeedback(Entity):
    """Длительности, трассы и запреты следующей итерации repair."""

    violations: list[Violation] = []
    """Структурированные причины отказа проверки; сохраняются и для неуспешных планов."""
    realized_durations: dict[str, float] = {}
    """ID цели → измеренная необходимая длительность в секундах для следующего repair."""
    resource_profiles: list[dict[str, Any]] = []
    """Измеренные/рассчитанные причинные профили ресурсов для обратной связи L3 → L2."""
    suggested_cuts: list[dict[str, Any]] = []
    """Предлагаемые запреты следующей итерации; поддержка конкретного вида зависит от scheduler."""


class TwinRunResult(Entity):
    """Исполненные действия, masks и модельная область достоверности L3."""

    schedule: ScheduleCandidate
    """Конкретная версия расписания и его исходный сценарий."""
    success: bool
    """Подтверждение L3 в пределах объявленной модели; false сохраняет причины и доступные измерения."""
    executed_actions: list[Action] = []
    """Только действия, исполнение которых подтвердил L3; по ним L4 получает measurement masks."""
    final_state: dict[str, Any] = {}
    """Последнее подтверждённое состояние модели; не является внутренним checkpoint вычислителя."""
    feedback: DynamicConstraintFeedback
    """Нарушения, длительности и ресурсные профили для причинного repair L2."""
    telemetry: list[dict[str, Any]] = []
    """Измеренные выходы L3 с временными отметками и физическими единицами полей."""
    telemetry_units: dict[str, str] = {}
    """Единицы полей telemetry, объявленные twin; отсутствие единицы запрещает использование поля как цели L1."""
    metrics: dict[str, Any] = {}
    """Сводные измерения выбранного плагина; неизвестное значение сохраняется как null."""
    metric_units: dict[str, str] = {}
    """Единицы сводных измерений; domain не задаёт названий и предметных формул."""
    artifacts: list[ArtifactRef] = []
    """Ссылки на immutable большие данные этого этапа с SHA-256 и размером."""
    fidelity: str = "F1"
    """Метка уровня модели/оценки; её изменение само по себе не заменяет алгоритм расчёта."""
    applicability: list[str] = []
    """Область применимости, допущения и явно немоделируемые эффекты."""
    required_fields = ("schedule", "success", "feedback")


class SyntheticDataset(Entity):
    """Данные только успешно исполненных L3 действий, covariance и design matrix."""

    scenario: ScenarioSnapshot
    """Контекст и научная конфигурация генерации синтетических измерений."""
    schedule_hash: str
    """SHA-256 содержания расписания, к которому относится результат."""
    records: list[dict[str, Any]] = []
    """Записи измерений или парных оценок данного этапа; большие списки могут быть вынесены в artifact."""
    arrays: dict[str, Any] = {}
    """Массивы измерений, covariance, design/measurement operator с единицами из контракта L4."""
    artifacts: list[ArtifactRef] = []
    """Ссылки на immutable большие данные этого этапа с SHA-256 и размером."""
    fidelity: str = "synthetic"
    """Метка уровня модели/оценки; её изменение само по себе не заменяет алгоритм расчёта."""
    required_fields = ("scenario", "schedule_hash")


class ScienceEvaluation(Entity):
    """Научная оценка с явным отличием proxy от физического inference."""

    metrics: dict[str, Any] = {}
    """Именованные физические/статистические метрики данного этапа; отсутствующее значение не подменяется нулём."""
    metric_units: dict[str, str] = {}
    """Единицы числовых метрик от научного plugin; безразмерные величины обозначаются 1."""
    inference: dict[str, Any] = {}
    """Результат оценивания параметров или изображения, covariance и диагностические показатели."""
    fidelity: str = "proxy"
    """Метка уровня модели/оценки; её изменение само по себе не заменяет алгоритм расчёта."""
    applicability: list[str] = []
    """Область применимости, допущения и явно немоделируемые эффекты."""


class PlanEvaluation(Entity):
    """Единый ответ L1: допустимость, истинные objectives и provenance."""

    schedule: ScheduleCandidate
    """Конкретная версия расписания и его исходный сценарий."""
    feasible: bool
    """Допустимость результата в выполненной цепочке; конкретный check_level и возможности twin записаны отдельно."""
    objectives: dict[str, float] = {}
    """Вектор объявленных L1 целей в запрошенных совместимых единицах, без скрытой скаляризации."""
    objective_units: dict[str, str] = {}
    """Единицы сохранённого вектора objectives; L1 проверяет их и у стороннего evaluator."""
    objective_uncertainty: dict[str, Any] = {}
    """Интервалы/ковариации целей, если соответствующая оценка неопределённости выполнена."""
    science: ScienceEvaluation | None = None
    """Результат L4 после подтверждённых наблюдений; None при недоступной научной оценке."""
    robustness: dict[str, Any] = {}
    """Результаты проверки устойчивости/отказов; пустой словарь не означает подтверждённую надёжность."""
    twin: TwinRunResult | None = None
    """Результат физического исполнения L3, если стадия выполнена."""
    required_fields = ("schedule", "feasible")


class PipelineDefinition(Entity):
    """Сохранённая последовательность операций над данными опыта."""

    profile: EngineProfile
    """Описание профиля; фактические вызовы задаются steps и входами операций."""
    repair_limit: int = 3
    """Сохраняемая настройка; шаги получают свой бюджет исправлений явно."""
    fidelity: str = "F1"
    """Метка уровня модели/оценки; её изменение само по себе не заменяет алгоритм расчёта."""
    steps: dict[str, Any] = {}
    """Именованные MSB шаги: operation, obj и параметры; ссылки @step разрешает MSB."""
    required_fields = ("profile",)


class OptimizationResult(Entity):
    """Сохраняемый Pareto/extrema/sensitivity результат с внешними checkpoint refs."""

    mode: Literal["pareto", "extrema", "sensitivity"]
    """pareto — компромиссный фронт, extrema — отдельные максимумы/минимумы, sensitivity — изменения метрик по конфигурациям."""
    results: dict[str, Any] = {}
    """Результаты выбранного режима outer search вместе с историями и checkpoint ссылками."""
    artifacts: list[ArtifactRef] = []
    """Ссылки на immutable большие данные этого этапа с SHA-256 и размером."""
    required_fields = ("mode",)


class EnsembleResult(Entity):
    """Оценка MC или заданных recovery cases; метод явно указан в summary."""

    schedule_hash: str
    """SHA-256 содержания расписания, к которому относится результат."""
    configuration: dict[str, Any] = {}
    """Полная сохраняемая конфигурация данного этапа и его бюджета."""
    summary: dict[str, Any] = {}
    """Агрегированные вероятности, интервалы и протокол расчёта по сохранённым samples."""
    samples: list[dict[str, Any]] = []
    """Реализации MC либо альтернативные события с весами, repair и научной оценкой."""
    artifacts: list[ArtifactRef] = []
    """Ссылки на immutable большие данные этого этапа с SHA-256 и размером."""
    required_fields = ("schedule_hash",)


class RunManifest(Entity):
    """Внешние зависимости воспроизведения в дополнение к MSB journal."""

    state: Literal["CREATED", "VALIDATING", "SEARCHING", "EVALUATING", "REPAIRING", "FINALIZING", "COMPLETE", "FAILED", "CANCELLED", "PAUSED"] = "CREATED"
    """Сохраняемое состояние вычислительного этапа; смысл конкретных значений задан классом."""
    project_fingerprint: str
    """Fingerprint immutable снимка MSB проекта на момент постановки задачи."""
    scenario_hash: str
    """Hash конкретного исходного объекта/сценария этого запуска."""
    versions: dict[str, Any] = {}
    """Точные версии пакетов, исходных модулей, Git locks и native binaries для воспроизведения."""
    seeds: dict[str, int] = {}
    """Явные seeds отдельных стохастических стадий."""
    artifacts: list[ArtifactRef] = []
    """Ссылки на immutable большие данные этого этапа с SHA-256 и размером."""
    pipeline: dict[str, Any] = {}
    """Объявленная операция или последовательность операций вместе с параметрами."""
    journal_sha256: str | None = None
    """SHA-256 сохранённого журнала MSB после завершения/остановки."""
    started_at: str
    """Время начала запуска в UTC ISO 8601."""
    finished_at: str | None = None
    """Время завершения или остановки в UTC; None для незавершённого запуска."""
    parent_run_id: str | None = None
    """ID предшествующего запуска, если эта версия продолжает или уточняет его."""
    required_fields = ("project_fingerprint", "scenario_hash", "started_at")


class TrainingRun(Entity):
    """Конфигурация обучения, hashes датасета, метрики и checkpoint artifacts."""

    config: dict[str, Any] = {}
    """Архитектура, стадии/losses, optimizer, устройство, seeds и budgets обучения; см. TRAINING.md."""
    dataset_manifest: dict[str, Any] = {}
    """Точная версия обучающего датасета, включая split, normalization и refs."""
    metrics: dict[str, Any] = {}
    """Именованные физические/статистические метрики данного этапа; отсутствующее значение не подменяется нулём."""
    artifacts: list[ArtifactRef] = []
    """Ссылки на immutable большие данные этого этапа с SHA-256 и размером."""
    state: str = "CREATED"
    """Сохраняемое состояние вычислительного этапа; смысл конкретных значений задан классом."""


class ScenarioGeneratorConfig(Entity):
    """Вход MSB training pipeline: семейства задач, sampling, teacher и budgets."""

    config: dict[str, Any]
    """Семейства train/validation/test/OOD, генерация, teacher restarts, perturbations, sampling, L3/L4 budgets и manifest settings; см. TRAINING.md."""
    required_fields = ("config",)


class TrainingInstances(Entity):
    """Instances хранятся один раз; episodes ссылаются на instance_id."""

    instances: list[dict[str, Any]] = []
    """Конфигурации задач с family/split/instance ID; основное хранилище может быть JSONL artifact."""
    configuration: dict[str, Any] = {}
    """Полная сохраняемая конфигурация данного этапа и его бюджета."""
    artifacts: list[ArtifactRef] = []
    """Ссылки на immutable большие данные этого этапа с SHA-256 и размером."""


class TeacherPlans(Entity):
    """Несколько teacher restarts и perturbations без копий общего instance."""

    instances_ref: ArtifactRef
    """Immutable ссылка на общий индекс instances; планы не копируют всю задачу."""
    configuration: dict[str, Any] = {}
    """Полная сохраняемая конфигурация данного этапа и его бюджета."""
    artifacts: list[ArtifactRef] = []
    """Ссылки на immutable большие данные этого этапа с SHA-256 и размером."""
    required_fields = ("instances_ref",)


class DatasetManifest(Entity):
    """Manifest и immutable refs episode/prefix/ranking, split по семействам."""

    manifest: dict[str, Any] = {}
    """Hashes и refs episodes/prefixes/ranking, counts, splits, normalization, schemas и версии."""
    artifacts: list[ArtifactRef] = []
    """Ссылки на immutable большие данные этого этапа с SHA-256 и размером."""


class BenchmarkRun(Entity):
    """Парные test/OOD instances для сравнения классических и learned L1/L2."""

    model_hash: str
    """Hash контракта конкретной обученной модели, участвующей в benchmark."""
    dataset_hash: str
    """Hash manifest конкретного набора данных для paired benchmark."""
    configuration: dict[str, Any] = {}
    """Полная сохраняемая конфигурация данного этапа и его бюджета."""
    metrics: dict[str, Any] = {}
    """Именованные физические/статистические метрики данного этапа; отсутствующее значение не подменяется нулём."""
    records: list[dict[str, Any]] = []
    """Записи измерений или парных оценок данного этапа; большие списки могут быть вынесены в artifact."""
    artifacts: list[ArtifactRef] = []
    """Ссылки на immutable большие данные этого этапа с SHA-256 и размером."""
    required_fields = ("model_hash", "dataset_hash")


class ModelRegistryEntry(Entity):
    """Состояние модели меняется отдельной проверяемой операцией promotion."""

    state: Literal["EXPERIMENTAL", "VALIDATED", "PRODUCTION", "RETIRED", "REJECTED"] = "EXPERIMENTAL"
    """EXPERIMENTAL, VALIDATED, PRODUCTION, RETIRED или REJECTED; допуск меняет отдельная проверяемая операция."""
    contract: dict[str, Any] = {}
    """Hash весов, architecture, feature/action schemas, normalization, поддерживаемые сценарии, OOD policy и validation requirements."""
    benchmark: dict[str, Any] = {}
    """Независимые свидетельства benchmark.roles.l1/l2; проверяются веса, версии и параметры поиска."""
    artifacts: list[ArtifactRef] = []
    """Ссылки на immutable большие данные этого этапа с SHA-256 и размером."""


class ProjectMetadata(Entity):
    """Метаданные проекта не смешиваются с секретами сервера."""

    title: str = "Научный эксперимент"
    """Отображаемое название проекта."""
    archived: bool = False
    """Проект архивирован; его данные сохраняются для чтения/экспорта."""
    description: str = ""
    """Пользовательское описание проекта и исходных данных."""


class MissionProject(Project):
    """Единый сохраняемый доменный корень; наследует save/load MSB."""

    def create_item(self, item_code="metadata", isactive=True):
        """Создать метаданные для нового проекта через factory Project."""
        self.add_item(ProjectMetadata(name=item_code, isactive=isactive))


DOMAIN_TYPES = [value for value in tuple(globals().values()) if isinstance(value, type)
                and issubclass(value, (Entity, Goals, MissionProject))]
