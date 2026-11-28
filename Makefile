.PHONY: up up-dev down eval gate unit

up:        ## sobe em production (padrão)
	cp -n .env.example .env 2>/dev/null || true
	docker compose up -d --build --wait

up-dev:    ## sobe em development (captura as mensagens enviadas ao modelo nos traces)
	cp -n .env.example .env 2>/dev/null || true
	APP_ENV=development docker compose up -d --build --wait

down:
	docker compose down -v

eval:      ## roda a suíte e grava o relatório em evals/reports/
	python3 evals/suite.py

gate:      ## roda a suíte e compara com evals/baselines/v1-baseline.json
	python3 evals/gate.py

unit:      ## testes unitários das camadas de contexto e saída do INC-05 e do prefixo do prompt (INC-04)
	docker compose run --rm --no-deps -v ./app/tests:/srv/tests app python -m unittest discover -s tests -v
