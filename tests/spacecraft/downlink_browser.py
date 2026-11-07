"""Firefox: новые панели на сохранённых числах, без вычислительных моделей."""
from training.ui.training_dashboard_browser import main

if __name__ == '__main__':
    main(fixture='tests/spacecraft/downlink_browser.html', screenshot='downlink-panels.png')
