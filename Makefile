# GlobalMart data warehouse. Typical first run:
#   make setup generate infra history load build forecast dashboard

SHELL := /bin/bash
PYTHON ?= python3.12
VENV := .venv
BIN := $(VENV)/bin
DATA_DIR := data/raw

# .env holds GCP_PROJECT_ID, BQ_LOCATION, DBT_PII_HASH_SALT, ...
-include .env
export

export DBT_PROFILES_DIR := $(CURDIR)/dbt
DBT := $(BIN)/dbt --no-use-colors
DBT_ARGS := --project-dir dbt

# Load raw data as it looked on this date (YYYY-MM-DD). Empty means "everything".
AS_OF ?=

# Quarter-end dates used to replay CRM exports into the customer snapshot.
HISTORY_DATES := 2025-02-28 2025-05-31 2025-08-31 2025-11-30 2026-02-28 2026-05-31 2026-08-31

.PHONY: help setup generate check-data infra load history build test forecast backtest \
	dashboard docs lint parse clean

help:
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  %-12s %s\n", $$1, $$2}'

setup: $(BIN)/activate dbt/profiles.yml ## create the virtualenv and a local dbt profile

$(BIN)/activate: requirements.txt
	$(PYTHON) -m venv $(VENV)
	$(BIN)/pip install --upgrade pip
	$(BIN)/pip install -r requirements.txt
	touch $(BIN)/activate

dbt/profiles.yml:
	cp dbt/profiles.example.yml dbt/profiles.yml

generate: ## write the synthetic source extracts to data/raw and check them
	$(BIN)/python data_generator/generate.py --out $(DATA_DIR)
	$(BIN)/python data_generator/check_output.py --data-dir $(DATA_DIR)

check-data: ## re-run the checks on data/raw without regenerating
	$(BIN)/python data_generator/check_output.py --data-dir $(DATA_DIR)

infra: ## create datasets, service accounts and IAM with terraform
	cd infra && terraform init && terraform apply -var="project_id=$(GCP_PROJECT_ID)" -var="location=$(BQ_LOCATION)"

load: ## load data/raw into the raw dataset (set AS_OF=YYYY-MM-DD for a partial load)
	$(BIN)/python data_generator/load_raw.py --data-dir $(DATA_DIR) $(if $(AS_OF),--as-of $(AS_OF))

history: ## replay quarterly CRM exports so the customer snapshot has real SCD2 history
	$(DBT) seed $(DBT_ARGS)
	@for d in $(HISTORY_DATES); do \
		echo "--- CRM export as of $$d"; \
		$(BIN)/python data_generator/load_raw.py --data-dir $(DATA_DIR) --as-of $$d --tables crm__customers || exit 1; \
		$(DBT) run $(DBT_ARGS) --select stg_crm__customers --quiet || exit 1; \
		$(DBT) snapshot $(DBT_ARGS) || exit 1; \
	done

build: ## dbt seed, snapshot, run and test in dependency order
	$(DBT) build $(DBT_ARGS)

test: ## dbt tests only
	$(DBT) test $(DBT_ARGS)

forecast: ## train the ARIMA_PLUS model and write the 3-month forecast table
	$(BIN)/python ml/run_sql.py ml/forecast_demand.sql

backtest: ## hold out the last 3 months and report forecast error per category
	$(BIN)/python ml/run_sql.py ml/backtest_demand.sql

dashboard: ## start the Streamlit dashboard on localhost:8501
	$(BIN)/streamlit run dashboard/app.py

docs: ## generate and serve dbt docs (lineage graph and model descriptions)
	$(DBT) docs generate $(DBT_ARGS)
	$(DBT) docs serve $(DBT_ARGS)

lint: ## the same checks CI runs, minus terraform
	$(BIN)/sqlfluff lint dbt/models dbt/tests dbt/analyses ml
	$(BIN)/python -m py_compile data_generator/*.py ml/*.py dashboard/*.py

parse: ## dbt parse, which needs no warehouse connection
	$(DBT) parse $(DBT_ARGS)

clean:
	rm -rf dbt/target dbt/logs $(DATA_DIR)
