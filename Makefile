# One target per step. Scraping is not here: run `npm start` inside scraper/.
# Override settings on the command line, e.g. `make env PYTHON_VERSION=3.11`.

ENV_NAME       ?= digication-rag
PYTHON_VERSION ?= 3.12

# Runs a command inside the env without needing `conda activate` first.
# --no-capture-output streams output live instead of printing it all at the end.
RUN := conda run --no-capture-output -n $(ENV_NAME)

PY  := $(RUN) python -m

.PHONY: help env install check remove-env db db-stats reset-db clean-data model-check ingest embed all search

help: ## List targets
	@grep -E '^[a-zA-Z_-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  make %-12s %s\n", $$1, $$2}'

env: ## Create the conda env (Python only, from conda-forge)
	conda create -y -n $(ENV_NAME) -c conda-forge python=$(PYTHON_VERSION)

install: ## Install requirements.txt into the env
	$(RUN) python -m pip install --upgrade pip
	$(RUN) python -m pip install -r requirements.txt

check: ## Confirm Python, sqlite-vec and torch/MPS work in the env
	$(RUN) python -c "import sys; print('python', sys.version.split()[0])"
	$(RUN) python -c "import sqlite3, sqlite_vec; db = sqlite3.connect(':memory:'); db.enable_load_extension(True); sqlite_vec.load(db); print('sqlite', sqlite3.sqlite_version, '| sqlite-vec', db.execute('select vec_version()').fetchone()[0])"
	$(RUN) python -c "import torch; print('torch', torch.__version__, '| mps available:', torch.backends.mps.is_available())"

remove-env: ## Delete the conda env
	conda env remove -y -n $(ENV_NAME)

# --- Cleaning (output/ → output-to-ingest/) ---

clean-data: ## Split scraped modules into question + answer: output/<slug>/ → output-to-ingest/<slug>/cleaned.json (PROGRAM=<slug> for one)
	$(PY) rag.clean $(PROGRAM)

# --- Embedding model ---

model-check: ## Download (first time) and test the embedding model set in .env
	$(PY) rag.embedder check

# --- Database (data/rag.db) ---

db: ## Create data/rag.db and its tables (safe to re-run)
	$(PY) rag.db init

db-stats: ## Show row counts and settings of data/rag.db
	@$(PY) rag.db stats

reset-db: ## Delete data/rag.db (asks first)
	@printf 'Delete the database (all ingested data and embeddings)? [y/N] '; \
	read ans; [ "$$ans" = y ] || [ "$$ans" = Y ] || { echo 'Cancelled.'; exit 1; }
	$(PY) rag.db reset

ingest: ## Load output-to-ingest/<slug>/cleaned.json into data/rag.db, replacing earlier loads (PROGRAM=<slug> for one)
	$(PY) rag.ingest $(PROGRAM)

embed: ## Embed chunks that have no vector yet (REBUILD=1 to re-embed everything)
	$(PY) rag.embed $(if $(REBUILD),--rebuild)

search: ## Search chunks: Q="..." [MODE=hybrid|keyword|vector] [QUESTION=7] [PROGRAM=<slug>] [K=8] [FULL=1]
	@test -n "$(Q)" || { echo 'Usage: make search Q="your question"'; exit 1; }
	$(PY) rag.search "$(Q)" --mode $(or $(MODE),hybrid) $(if $(K),--k $(K)) $(if $(QUESTION),--question $(QUESTION)) $(if $(PROGRAM),--program $(PROGRAM)) $(if $(FULL),--full)

all: db ingest embed ## Build everything from output-to-ingest/: db → ingest → embed
