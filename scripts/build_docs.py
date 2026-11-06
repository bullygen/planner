"""Собрать автономный API справочник установленного пакета через pdoc.

Перед запуском: python -m pip install -r external/dependency_manifests/requirements-docs.lock.
HTML строится из docstrings/annotations модулей, без выполнения сценарных main.
Статический справочник не требует сети после сборки.
"""

import argparse
import hashlib
import html
import os
import re
import runpy
import subprocess
import sys
import unicodedata
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit


class DocumentLinks(HTMLParser):
    """Индекс адресов и ссылок одной страницы без исполнения её JavaScript."""

    def __init__(self):
        super().__init__()
        self.anchors = set()
        self.links = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        for key in ("id", "name") if tag == "a" else ("id",):
            if values.get(key):
                self.anchors.add(values[key])
        for key in ("href", "src"):
            if values.get(key):
                self.links.append(values[key])


def resolve_reference_links(output):
    """Согласовать адреса рендерера и проверить все локальные файлы/разделы.

    Markdown2 раскладывает Unicode и удаляет диакритику из header ids, включая
    «й» и «ё». Исходные ссылки сохраняют русский текст; меняем только HTML href
    и только при наличии соответствующего заголовка. Ссылка pdoc на скрытый
    унаследованный член ведёт к документированному классу, где описан контракт.
    Неизвестные файлы/разделы прерывают сборку; внешние сайты не запрашиваются.
    """
    output = output.resolve()
    pages = {}
    for path in sorted(output.rglob("*.html")):
        parser = DocumentLinks()
        parser.feed(path.read_text())
        pages[path] = parser.anchors
    errors = []
    repaired = []
    for path in pages:
        def repair(match):
            uri = html.unescape(match.group(1))
            ref = urlsplit(uri)
            if ref.scheme or ref.netloc or ref.path.startswith("/") or not ref.fragment:
                return match.group(0)
            target = (path.parent / unquote(ref.path)).resolve() if ref.path else path
            anchors = pages.get(target, set())
            fragment = unquote(ref.fragment)
            if fragment in anchors:
                return match.group(0)
            replacement = None
            if target.is_relative_to(output / "manual"):
                normalized = "".join(char for char in unicodedata.normalize("NFKD", fragment)
                                     if not unicodedata.combining(char))
                if normalized in anchors:
                    replacement = normalized
            elif not ref.path and "." in fragment:
                # pdoc не создаёт anchor для некоторых атрибутов внешнего base.
                parent = fragment.rsplit(".", 1)[0]
                if parent in anchors:
                    replacement = parent
            if replacement is None:
                return match.group(0)
            href = urlunsplit(ref._replace(fragment=replacement))
            repaired.append((str(path.relative_to(output)), uri, href))
            return 'href="' + html.escape(href, quote=True) + '"'

        body = path.read_text()
        updated = re.sub(r'href="([^"]*)"', repair, body)
        if updated != body:
            path.write_text(updated)
        parser = DocumentLinks()
        parser.feed(updated)
        for uri in parser.links:
            ref = urlsplit(uri)
            if ref.scheme or ref.netloc or uri == "/":
                continue
            target = (path.parent / unquote(ref.path)).resolve() if ref.path else path
            reason = None
            if not target.is_relative_to(output) or not target.is_file():
                reason = "файл отсутствует в справочнике"
            elif ref.fragment and target in pages and unquote(ref.fragment) not in pages[target]:
                reason = "раздел отсутствует"
            if reason:
                errors.append(f"{path.relative_to(output)}: {uri} — {reason}")
    if errors:
        raise RuntimeError("Нерабочие ссылки справочника:\n" + "\n".join(errors))
    return {"html_pages": len(pages), "resolved_renderer_links": repaired}


def build_guides(*, output, repository):
    """Справочные Markdown и запускаемые tutorials доступны через тот же offline route.

Обрабатываются только поставленные исходники; файлы проектов/секреты/внешние
ссылки не загружаются. Relative links ведут на экспортированную документацию.
"""
    from pdoc import markdown2
    sources = [repository / "README.md", *sorted((repository / "docs").rglob("*.md")),
               *sorted((repository / "tutorials").rglob("*.py")),
               *sorted((repository / "tutorials").rglob("*.md"))]
    sources += [repository / name for name in (
        "external/README.md",
        "deploy/container-install.sh", "deploy/container-start.sh", "deploy/container_install.py", "deploy/container_service.py",
        "scripts/dependencies.py", "scripts/check_runtime.py")]
    sources = [p.resolve() for p in sources if p.is_file() and not p.is_symlink()]
    targets = {p: output / "manual" / p.relative_to(repository).with_suffix(".html") for p in sources}
    styles = output / "manual" / "guide.css"
    styles.parent.mkdir(parents=True, exist_ok=True)
    styles.write_text("body{font:16px/1.6 system-ui,sans-serif;color:#18283a;background:#fff;max-width:1100px;margin:32px auto;padding:0 24px}"
        "a{color:#205c96}nav{display:flex;gap:24px}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f3f6f9;padding:16px;border-radius:6px}"
        "code{font-family:ui-monospace,monospace}table{display:block;overflow:auto;border-collapse:collapse}td,th{border:1px solid #d2dce5;padding:8px;text-align:left}"
        ".align-right{text-align:right}.align-center{text-align:center}.align-left{text-align:left}")
    for source, target in targets.items():
        text = source.read_text()
        if source.suffix == ".md":
            body = markdown2.markdown(text, safe_mode="escape", extras=["fenced-code-blocks", "tables", "header-ids"])
            body = re.sub(r'style="text-align:(left|right|center);"', r'class="align-\1"', body)
            title = next((line.lstrip("# ") for line in text.splitlines() if line.startswith("# ")), source.name)
        else:
            title = str(source.relative_to(repository))
            body = f"<h1>{html.escape(title)}</h1><pre><code>{html.escape(text)}</code></pre>"

        def link(match):
            uri = html.unescape(match.group(1))
            parsed = urlsplit(uri)
            if parsed.scheme or parsed.netloc or not parsed.path:
                return match.group(0)
            referred = (source.parent / unquote(parsed.path)).resolve()
            if referred not in targets:
                # Ссылки руководства на Python-код ведут к автоматически
                # собранным сигнатурам, а не к несуществующей копии исходника.
                for package_root in (repository / 'src', repository / 'external/spacecraft/soap_adapter/src'):
                    if referred.is_relative_to(package_root) and referred.suffix == '.py':
                        module = referred.relative_to(package_root).with_suffix('')
                        if module.name == '__init__':
                            module = module.parent
                        api_page = output / module.with_suffix('.html')
                        if api_page.is_file():
                            relative = os.path.relpath(api_page, target.parent)
                            if parsed.fragment:
                                relative += '#' + parsed.fragment
                            return f'<a href="{html.escape(relative, quote=True)}">{match.group(2)}</a>'
                # Не обещать скачивание отсутствующих deployment/scientific inputs.
                return f'<span title="Файл в исходном репозитории: {html.escape(uri, quote=True)}">{match.group(2)}</span>'
            relative = os.path.relpath(targets[referred], target.parent)
            if parsed.fragment:
                relative += "#" + parsed.fragment
            return f'<a href="{html.escape(relative, quote=True)}">{match.group(2)}</a>'

        body = re.sub(r'<a href="([^"]+)"[^>]*>(.*?)</a>', link, body, flags=re.S)
        target.parent.mkdir(parents=True, exist_ok=True)
        home = os.path.relpath(targets[(repository / "docs/README.md").resolve()], target.parent)
        api = os.path.relpath(output / "index.html", target.parent)
        style = os.path.relpath(styles, target.parent)
        target.write_text(f'<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
                          f'<title>{html.escape(title)}</title><link rel="stylesheet" href="{style}"></head><body>'
                          f'<nav><a href="/">Вернуться к проекту</a><a href="{home}">Инструкции</a><a href="{api}">Python API</a></nav><main>{body}</main></body></html>')


def externalize_assets(output):
    """Вынести встроенные CSS/JS pdoc в локальные файлы для строгой CSP веб-сервиса."""
    assets = output / "_assets"
    assets.mkdir(exist_ok=True)
    for path in output.rglob("*.html"):
        html = path.read_text().replace('lang="en"', 'lang="ru"')
        for before, after in {
            'placeholder="Search..."': 'placeholder="Поиск…"', 'aria-label="search"': 'aria-label="Поиск"',
            '>Submodules<': '>Подмодули<', '>API Documentation<': '>Документация API<',
            'Module Index': 'Модули', ' API documentation</title>': ' — справочник API</title>',
            'Searching...': 'Поиск…', 'Cannot fetch search index.': 'Не удалось загрузить поисковый индекс.',
            '<h3>Error: ': '<h3>Ошибка: ', 'No search results for ': 'Нет результатов для ',
            '${results.length} search result${results.length > 1 ? "s" : ""} for ': 'Результатов: ${results.length}. Запрос: ',
        }.items():
            html = html.replace(before, after)
        html = re.sub(r'<a class="attribution".*?</a>', '', html, flags=re.S)
        def replace(match):
            """Content addressing дедуплицирует общие стили без inline/внешних CDN."""
            tag, content = match.group(1), match.group(2)
            extension = ".css" if tag == "style" else ".js"
            target = assets / (hashlib.sha256(content.encode()).hexdigest() + extension)
            target.write_text(content)
            relative = os.path.relpath(target, path.parent)
            return (f'<link rel="stylesheet" href="{relative}">' if tag == "style"
                    else f'<script src="{relative}"></script>')
        html = re.sub(r"<(style|script)>(.*?)</\1>", replace, html, flags=re.S)
        if re.search(r"<style\b|<script(?!\s+src=)|\sstyle=|\son\w+=", html):
            raise RuntimeError(f"Неподдерживаемый inline элемент pdoc: {path}")
        path.write_text(html)


def main():
    """По умолчанию generated HTML лежит в игнорируемом build/api, не рядом с исходниками."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("build/api"))
    args = parser.parse_args()
    repository = Path(__file__).resolve().parents[1]
    runpy.run_path(str(repository / 'scripts/check_documentation.py'))['check'](repository)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    environment = dict(os.environ, MPLCONFIGDIR=os.environ.get("MPLCONFIGDIR", "/tmp/aps-docs-matplotlib"))
    # SOAP задаёт узкий __all__; опциональную cache-обёртку документируем
    # явно, не меняя импортируемый интерфейс и installation fingerprint.
    subprocess.run([sys.executable, "-m", "pdoc", "mission_planner", "soap_adapter",
                    "!.*__main__", "--docformat", "google", "--no-show-source", "-o", str(output)],
                   check=True, env=environment)
    build_guides(output=output, repository=repository)
    externalize_assets(output)
    links = resolve_reference_links(output)
    print(f"Проверены файлы и разделы {links['html_pages']} страниц; "
          f"согласованы адреса рендерера: {len(links['resolved_renderer_links'])}")
    print(output / "index.html")


if __name__ == "__main__":
    main()
