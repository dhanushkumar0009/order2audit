#!/usr/bin/env sh
# One command to run locally without Docker:  ./run.sh
set -e
python3 -m venv .venv 2>/dev/null || true
. .venv/bin/activate
pip install -q -r requirements.txt
python manage.py migrate --noinput
python manage.py seed_demo
python manage.py runserver 0.0.0.0:8000
