"""Map the public Python package to its single source directory."""
from setuptools import find_packages, setup

setup(packages=['aps_app', *['aps_app.' + name for name in find_packages('backend')]])
