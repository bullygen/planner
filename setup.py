"""Сборка C++ физического ядра ресурсов через pybind11."""

from setuptools import setup
from setuptools.command.egg_info import egg_info
from pybind11.setup_helpers import Pybind11Extension, build_ext
from pathlib import Path
import shutil
import runpy

ROOT = Path(__file__).parent
MANIFESTS = Path("external/dependency_manifests")


class BuildMetadata(egg_info):
    """Метаданные сборки лежат в build; декларации зависимостей входят в sdist."""

    def finalize_options(self):
        # pip может передать собственный временный egg_base: сохраняем его выбор.
        if self.egg_base is None:
            self.egg_base = "build/metadata"
            (ROOT / self.egg_base).mkdir(parents=True, exist_ok=True)
        super().finalize_options()

    def find_sources(self):
        super().find_sources()
        self.filelist.extend(str(path) for path in sorted(MANIFESTS.iterdir()) if path.is_file())
        self.filelist.append("scripts/planner/dependencies.py")
        for recipe in ('external/spacecraft/soap_adapter', 'external/astrometry/ariadna'):
            self.filelist.extend(str(path.relative_to(ROOT)) for path in sorted((ROOT / recipe).rglob('*'))
                                 if path.is_file() and not any(part in {'__pycache__', 'build'} or part.endswith('.egg-info')
                                                              for part in path.relative_to(ROOT / recipe).parts))
        self.filelist.append("scripts/planner/check_runtime.py")
        self.filelist.extend(["scripts/__init__.py", "scripts/checks/__init__.py", "scripts/checks/installed.py"])
        self.filelist.append("scripts/planner/build_source.py")
        self.filelist.sort()
        self.filelist.remove_duplicates()
        self.write_file("source manifest", str(Path(self.egg_info) / "SOURCES.txt"),
                        "\n".join(self.filelist.files) + "\n")


# Одна редактируемая декларация в external; её копия входит в установленный wheel,
# чтобы проверка версий работала и без исходного checkout приложения.
package_data = ROOT / "src" / "planner" / "data"
package_data.mkdir(exist_ok=True)
shutil.copyfile(ROOT / MANIFESTS / "sources.lock.json", package_data / "sources.lock.json")
runpy.run_path(str(ROOT / "scripts/planner/build_source.py"))["write_build_source"](ROOT)

setup(ext_modules=[Pybind11Extension("planner.plugins.twin.spacecraft._resource_core", ['src/planner/plugins/twin/spacecraft/native/resource_core.cpp'], cxx_std=17)],
      cmdclass={"build_ext": build_ext, "egg_info": BuildMetadata})
