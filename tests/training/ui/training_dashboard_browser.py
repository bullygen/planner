"""Один headless Firefox с готовой страницей; запускать только через local_check.py.

Аргументы: установленный mission_planner root, каталог свидетельства и бинарник Firefox. Сервер
публикует только wheel и тестовую страницу на loopback, проект/модели не открывает.
"""

import json
import os
import subprocess
import sys
import tempfile
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread


def main(*, fixture='tests/training/ui/training_dashboard_browser.html', screenshot='training-dashboard.png'):
    """Изолированный профиль и конечный deadline; завершение всех дочерних процессов."""
    installed, output, browser = map(lambda text: Path(text).resolve(), sys.argv[1:])
    assert (installed / 'plugins/training/core/ui/training.js').is_file()
    # Snap/desktop launcher может менять профиль окружения и cgroup. Запускаем
    # сам ELF-процесс, который наследует проверенные local_check.py ограничения.
    with browser.open('rb') as stream:
        assert stream.read(4) == b'\x7fELF', 'Нужен бинарник Firefox, не desktop/snap wrapper'
    os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
    output.mkdir(parents=True, exist_ok=True)
    receipt = []
    process_error = None

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            """HTTP access log не нужен: результат проверяется отдельно."""

        def do_GET(self):
            """Только тестовая страница дополняет статические файлы wheel."""
            if self.path == '/fixture.html':
                content = Path(fixture).read_bytes()
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(content)))
                self.end_headers()
                self.wfile.write(content)
            else:
                super().do_GET()

        def do_POST(self):
            """Сохранить короткий результат JS assertions, не принимать артефакты."""
            if self.path != '/receipt' or not 0 < int(self.headers.get('Content-Length', 0)) < 16384:
                self.send_error(400)
                return
            receipt.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
            self.send_response(204)
            self.end_headers()

    with ThreadingHTTPServer(('127.0.0.1', 0), partial(Handler, directory=str(installed))) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory(prefix='aps-browser-profile-') as directory:
                profile = Path(directory)
                (profile/'user.js').write_text('\n'.join([
                    'user_pref("browser.shell.checkDefaultBrowser", false);',
                    'user_pref("browser.startup.homepage_override.mstone", "ignore");',
                    'user_pref("app.update.enabled", false);',
                    'user_pref("datareporting.policy.dataSubmissionEnabled", false);',
                    'user_pref("dom.ipc.processCount", 1);',
                    'user_pref("fission.autostart", false);']))
                with (output/'firefox.log').open('w') as log:
                    try:
                        process = subprocess.run([str(browser), '--no-remote', '--headless', '--profile', directory,
                            '--window-size', '1440,1600', '--screenshot', str(output/screenshot),
                            f'http://127.0.0.1:{server.server_port}/fixture.html'],
                            stdout=log, stderr=subprocess.STDOUT, check=False, timeout=25)
                        if process.returncode:
                            process_error = f'Firefox exit code {process.returncode}'
                    except subprocess.TimeoutExpired:
                        process_error = 'Firefox exceeded the 25 s deadline'
        finally:
            server.shutdown()
            thread.join(timeout=2)
    cg = Path('/sys/fs/cgroup') / next(line[3:] for line in Path('/proc/self/cgroup').read_text().splitlines() if line.startswith('0::')).lstrip('/')
    result = receipt[0] if len(receipt) == 1 else {'passed': False, 'error': 'Browser did not return one assertion report'}
    if process_error:
        result = {**result, 'passed': False, 'process_error': process_error}
    report = {**result, 'cgroup': {field:(cg/field).read_text().strip() for field in ('memory.max','memory.peak','memory.swap.peak','memory.events','pids.events')}}
    (output/'browser.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report, ensure_ascii=False))
    assert result.get('passed'), report
    assert (output/screenshot).stat().st_size > 0


if __name__ == '__main__':
    main()
