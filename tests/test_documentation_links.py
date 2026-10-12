"""Ссылки автономной справки: маленькие HTML fixtures, без импорта приложения."""

from pathlib import Path
import runpy

import pytest


resolve_links = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/build_docs.py"))[
    "resolve_reference_links"
]


def page(root, name, body):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    return path


def test_russian_fragments_percent_encoding_and_local_anchor(tmp_path):
    target = page(tmp_path, "manual/guide.html", '<h2 id="расчет-фаилов">Раздел</h2>'
                  '<a href="#расчёт-файлов">Здесь</a>')
    index = page(tmp_path, "index.html", '<a href="manual/guide.html?view=1&amp;lang=ru#расчёт-файлов">А</a>'
                 '<a href="manual/guide.html#%D1%80%D0%B0%D1%81%D1%87%D1%91%D1%82-%D1%84%D0%B0%D0%B9%D0%BB%D0%BE%D0%B2">Б</a>'
                 '<a href="https://example.invalid/missing#no">Внешний сайт</a>'
                 '<a href="/">Проект</a>')
    result = resolve_links(tmp_path)
    assert result["html_pages"] == 2 and len(result["resolved_renderer_links"]) == 3
    assert '?view=1&amp;lang=ru#расчет-фаилов' in index.read_text()
    assert 'href="#расчет-фаилов"' in target.read_text()
    assert not resolve_links(tmp_path)["resolved_renderer_links"]


def test_existing_anchor_is_preserved_and_api_uses_documented_class(tmp_path):
    guide = page(tmp_path, "manual/guide.html", '<h2 id="й">Й</h2><h2 id="и">И</h2><a href="#й">Й</a>')
    api = page(tmp_path, "api.html", '<section id="Extension"><code><a href="#Extension.OPTION">OPTION</a></code></section>')
    assert len(resolve_links(tmp_path)["resolved_renderer_links"]) == 1
    assert 'href="#й"' in guide.read_text()
    assert 'href="#Extension"' in api.read_text()


@pytest.mark.parametrize("link", [
    '<a href="missing.html">Нет файла</a>',
    '<a href="manual/guide.html#расчёт-несуществующий">Нет раздела</a>',
    '<a href="#нет-раздела">Нет местного раздела</a>',
    '<img src="missing.png">',
    '<script src="/absolute.js"></script>',
    '<a href="../outside.html">Вне поставки</a>',
])
def test_bad_targets_fail_build_with_source_and_destination(tmp_path, link):
    root = tmp_path / "docs"
    page(root, "index.html", link)
    page(root, "manual/guide.html", '<h2 id="расчет">Расчёт</h2>')
    page(tmp_path, "outside.html", "Не экспортирован")
    with pytest.raises(RuntimeError, match="index.html:"):
        resolve_links(root)


def test_fragment_on_non_html_asset_and_named_anchor(tmp_path):
    page(tmp_path, "manual/guide.html", '<a name="legacy"></a><a href="#legacy">Старый адрес</a>'
         '<a href="../paper.pdf#page=2">PDF</a>')
    (tmp_path / "paper.pdf").write_bytes(b"fixture")
    assert resolve_links(tmp_path)["html_pages"] == 1
