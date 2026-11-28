.PHONY: up down eval gate

up:        ## sobe em production (padrão)
	cp -n .env.example .env 2>/dev/null || true
	docker compose up -d --build --wait

down:
	docker compose down -v

eval:      ## roda a suíte e grava o relatório em evals/reports/
	python3 evals/suite.py

gate:      ## roda a suíte e compara com evals/baselines/v1-baseline.json
	python3 evals/gate.py
