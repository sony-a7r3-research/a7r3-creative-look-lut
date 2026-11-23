PYTHON ?= python3
PYTHONPATH_ENV := PYTHONPATH="$(CURDIR)/src"

.PHONY: all test verify-offline verify-avcam clean

all: test

test:
	$(PYTHONPATH_ENV) $(PYTHON) -m unittest discover -s tests -v
	$(PYTHONPATH_ENV) $(PYTHON) scripts/verify_lut_format.py --offline

verify-offline:
	$(PYTHONPATH_ENV) $(PYTHON) scripts/verify_lut_format.py --offline

verify-avcam:
	@if [ -z "$(A7R3_FW_ROOT)" ] && [ -z "$(AV_CAM)" ]; then \
		echo "Set A7R3_FW_ROOT=/path/to/verified-3.10 or AV_CAM=/path/to/av-cam.bin"; \
		exit 2; \
	fi
	@if [ -n "$(AV_CAM)" ]; then \
		$(PYTHONPATH_ENV) $(PYTHON) scripts/verify_lut_format.py --av-cam "$(AV_CAM)"; \
	else \
		$(PYTHONPATH_ENV) $(PYTHON) scripts/verify_lut_format.py --fw-root "$(A7R3_FW_ROOT)"; \
	fi

clean:
	find . -name "__pycache__" -type d -prune -exec rm -rf {} +
	find . -name "*.pyc" -o -name "*.pyo" -delete
	rm -rf build dist src/*.egg-info .pytest_cache
