"""L4 / training §20: явная семантика меток, задаваемая научным плагином.

Стоимость L4 не делает proxy измеренным научным исходом. Состав полей и их
достоверность выбирает конкретный science engine, без распознавания имён.
"""


def declare(result, dataset, *, producer, kind, information=(), quality=(), overrides=None,
            quality_kind=None, information_kind=None, information_metrics=(), quality_metrics=()):
    """Приписать результату источники; большие inference-массивы не копируются."""
    result.provenance['schedule_hash'] = dataset.schedule_hash
    result.provenance['training_labels'] = {
        'schema_version': 'science-label-sources-1.0',
        'metrics': {name: {'producer': producer, 'quantity': name,
                          'unit': result.metric_units.get(name), 'fidelity': result.fidelity,
                          'label_kind': (overrides or {}).get(name, kind)} for name in result.metrics},
        'information': {name: {'path': ['inference', name], 'label_kind': information_kind or kind}
                        for name in information if name in result.inference},
        'quality': {name: {'path': ['inference', name], 'label_kind': quality_kind or kind}
                    for name in quality if name in result.inference}}
    for group, names in (('information', information_metrics), ('quality', quality_metrics)):
        result.provenance['training_labels'][group].update({
            name: {'path': ['metrics', name], 'label_kind': result.provenance['training_labels']['metrics'][name]['label_kind']}
            for name in names if name in result.metrics})
    return result
