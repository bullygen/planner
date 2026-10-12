#!/usr/bin/env bash
set -euo pipefail

apt-get update
apt-get install -y build-essential cmake git pkg-config libjsoncpp-dev libhdf5-dev
