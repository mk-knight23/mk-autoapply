.PHONY: install start dashboard test lint audit suppressed

install:
	.venv/bin/python -m pip install -r requirements.txt
	.venv/bin/python -m playwright install chromium

start:
	.venv/bin/python scripts/start_chrome.py

dashboard:
	.venv/bin/python scripts/web/web_server.py

test:
	.venv/bin/python -m unittest discover -s tests

lint:
	.venv/bin/python -m compileall -q core scripts tests
	cd web && npm run lint

audit:
	.venv/bin/python scripts/ops/suppressed_report.py
