.PHONY: setup test eval demo mcp mcp-smoke api data schemas
setup:
	pip install -e ".[api,dev]"
test:
	python -m pytest -q
eval:
	keystone eval --cases 150
demo:
	keystone demo --out out
mcp:
	keystone mcp
mcp-smoke:
	python scripts/mcp_smoke_test.py
api:
	keystone api
data:
	python scripts/generate_history.py && python scripts/make_pdfs.py
schemas:
	keystone schemas
