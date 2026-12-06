PYTHON ?= python3
PYTHONPATH := src

.PHONY: run test benchmark docker-run

run:
	PYTHONPATH=$(PYTHONPATH) $(PYTHON) -m bond_engine run

test:
	PYTHONPATH=$(PYTHONPATH) $(PYTHON) -m unittest discover -s tests -v

benchmark:
	PYTHONPATH=$(PYTHONPATH) $(PYTHON) -m bond_engine benchmark --count 2000 --workers 4

docker-run:
	docker build -t yubi-bond-engine . && docker run --rm yubi-bond-engine
