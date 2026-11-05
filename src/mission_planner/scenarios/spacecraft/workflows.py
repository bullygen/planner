"""CLI environment of spacecraft and composed SOAP-based workflows."""

import os
from pathlib import Path


def configure_parser(parser):
    parser.add_argument('--soap-root', type=Path, help='Каталог установленного и проверенного SoapAdapter runtime')


def prepare_environment(arguments):
    if arguments.soap_root:
        os.environ['MISSION_PLANNER_SOAP_ROOT'] = str(arguments.soap_root.resolve())
