# HZOS offline workspace targets (base-coding phase; no device actions).
# On Windows: `python -u -X utf8 hzos.py <target>` is the primary interface.

PYTHON ?= python

.PHONY: help doctor validate status catalog shell-apk

help:
	@echo "HZOS offline targets:"
	@echo "  make doctor     - check local tools/reference paths (no headset access)"
	@echo "  make validate   - offline Python/JSON/unit-test validation"
	@echo "  make status     - summarize workstreams and git status"
	@echo "  make catalog    - print OTA catalog summary"
	@echo "  make shell-apk  - build HZOS Shell debug APK offline (if script is present)"

doctor:
	$(PYTHON) -u -X utf8 hzos.py doctor

validate:
	$(PYTHON) -u -X utf8 hzos.py validate

status:
	$(PYTHON) -u -X utf8 hzos.py status

catalog:
	$(PYTHON) -u -X utf8 hzos.py catalog

shell-apk:
	$(PYTHON) -u -X utf8 hzos.py shell-apk
