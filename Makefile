PYTHON ?= python3.15

.PHONY: test openapi check-openapi
test:
	$(PYTHON) -m pytest -q

openapi:
	$(PYTHON) -m scripts.export_openapi

check-openapi:
	$(PYTHON) -m scripts.export_openapi --check
