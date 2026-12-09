.PHONY: install demo validate validate-all lint test smoke schemas tree

install:
	python -m pip install -e ".[dev]"

demo:
	python -m lawfirm_os_intake demo \
	  --input examples/synthetic/inbound/north-star-messy-intake.json \
	  --practice-profile context/synthetic-profiles/insurance-defense.yaml \
	  --confirmation-template examples/synthetic/confirmations/north-star-messy-intake.confirmation-template.json \
	  --out-dir .lawfirm-os-intake/demo

validate:
	python scripts/validate_repo.py

validate-all:
	python scripts/run_validation_suite.py

lint:
	python -m ruff check --no-cache src tests scripts
	python -m ruff format --check --no-cache src tests scripts

test:
	python scripts/run_full_pytest.py

smoke:
	bash scripts/smoke_demo.sh

schemas:
	python scripts/export_schemas.py

tree:
	find . -maxdepth 3 -type f | sort
