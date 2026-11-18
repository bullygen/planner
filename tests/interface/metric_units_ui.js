/* Карточки L1/L3/L4 показывают единицы результата; DOM и расчёты не запускаются. */
'use strict';
const GLib = imports.gi.GLib, ByteArray = imports.byteArray;
const text = ByteArray.toString(GLib.file_get_contents('src/app/backend/aps_app/ui/app.js')[1]);
new Function(text);
const start = text.indexOf('function renderScience()');
const render = text.slice(start, text.indexOf('\n', start));
function cards(selected) {
    const entries = [], nodes = new Map();
    const $ = id => {
        if (!nodes.has(id)) nodes.set(id, {replaceChildren() {}, append(value) {
            if (id === 'science-metrics') entries.push(value);
        }});
        return nodes.get(id);
    };
    new Function('$', 'state', 'card', 'scienceMetricLabels', 'formatMetric', 'json', 'updatePlotControls',
        render + ';renderScience();')($, {selected}, (label, value) => ({label, value}), {}, value => value,
                                    JSON.stringify, () => {});
    return entries;
}
function check(actual, expected) {
    if (JSON.stringify(actual) !== JSON.stringify(expected)) throw new Error(JSON.stringify(actual));
}
check(cards({metrics: {custom: 2}, metric_units: {custom: 'Jy'}}), [{label: 'custom, Jy', value: 2}]);
check(cards({objectives: {exposure: 3}, objective_units: {exposure: 'h'}}), [{label: 'exposure, h', value: 3}]);
check(cards({summary: {success_probability: .9, metric_units: {success_probability: '1'}}}),
      [{label: 'success_probability, 1', value: .9}]);
check(cards({metrics: {custom: 2}}), [{label: 'custom', value: 2}]);
print('metric_units_ui: 4 cases passed');
