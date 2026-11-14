"""Веб-представления трёх штатных сценариев; подключаются доверенным пакетом."""
from pathlib import Path
from mission_planner.app.extensions import WebExtension

def extensions():
    """Публиковать только перечисленные файлы; JSON пользователя не выбирает код."""
    root = Path(__file__).with_name("ui")
    spacecraft = root.parent / 'spacecraft/ui'
    antenna = root.parent / 'antenna/ui'
    optimization = root.parent / 'optimization/ui'
    result = []
    result.append(WebExtension(name='processing', module='processing.js',
        assets={name: root / name for name in ('processing.js','processing.html')},
        fragments={'science-details':'processing.html'}))
    result.append(WebExtension(name='optimization', module='results.js',
        assets={name: optimization / name for name in ('results.js', 'results.html')},
        fragments={'science-details': 'results.html'}))
    result.append(WebExtension(name='downlink', module='downlink.js',
        assets={name: spacecraft / name for name in ('downlink.js', 'downlink-details.html', 'downlink-plot-help.html', 'downlink-summary.html')},
        fragments={'telemetry-details': 'downlink-details.html', 'plot-controls': 'downlink-plot-help.html',
                   'science-details': 'downlink-summary.html'}))
    result.append(WebExtension(name='failure_comparison', module='failure-comparison.js',
        assets={name: root / name for name in ('failure-comparison.js', 'failure-comparison.html')},
        fragments={'science-details': 'failure-comparison.html'}))
    result.append(WebExtension(name='training', module='training.js',
        assets={name: root / name for name in ('training.js', 'training-details.html')},
        fragments={'training-details': 'training-details.html'}))
    result.append(WebExtension(name='antenna', module='antenna.js',
        assets={name: antenna / name for name in ('antenna.js', 'antenna-operation-help.html', 'antenna-science-details.html', 'antenna-plot-controls.html', 'antenna-plan-details.html')},
        fragments={'operation-help': 'antenna-operation-help.html', 'science-details': 'antenna-science-details.html', 'plot-controls': 'antenna-plot-controls.html', 'plan-details': 'antenna-plan-details.html'}))
    result.append(WebExtension(name='spacecraft', module='spacecraft.js',
        assets={name: spacecraft / name for name in ('spacecraft.js', 'spacecraft-operation-help.html', 'spacecraft-plan-details.html', 'spacecraft-telemetry-details.html', 'spacecraft-tabs.html', 'spacecraft-views.html')},
        fragments={'operation-help': 'spacecraft-operation-help.html', 'plan-details': 'spacecraft-plan-details.html', 'telemetry-details': 'spacecraft-telemetry-details.html', 'tabs': 'spacecraft-tabs.html', 'views': 'spacecraft-views.html'}))
    result.append(WebExtension(name='svlbi', module='svlbi.js',
        assets={name: root / name for name in ('svlbi.js', 'svlbi-operation-help.html', 'svlbi-plan-details.html', 'svlbi-science-details.html')},
        fragments={'operation-help': 'svlbi-operation-help.html', 'plan-details': 'svlbi-plan-details.html', 'science-details': 'svlbi-science-details.html'}))
    return tuple(result)
