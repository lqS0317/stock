SHELL := /bin/bash

PYTHON ?= .venv/bin/python
CONFIG ?= config/local.yaml
PYTHONPATH := src

RUN_DIR := data/run
LOG_DIR := data/logs
WEB_PID := $(RUN_DIR)/web.pid
SCANNER_PID := $(RUN_DIR)/scanner.pid
WEB_LOG := $(LOG_DIR)/web.log
SCANNER_LOG := $(LOG_DIR)/scanner.log

.PHONY: help setup install init-env build db-up db-stop db-status \
	start stop restart web-start web-stop scanner-start scanner-stop \
	restart-web restart-scanner restart-service \
	status logs web-logs scanner-logs run-once test

help:
	@echo "用法: make <命令> [CONFIG=config/live.yaml]"
	@echo ""
	@echo "  setup         初始化环境并构建 Docker 镜像"
	@echo "  db-up         启动 PostgreSQL"
	@echo "  db-stop       停止 PostgreSQL（保留数据）"
	@echo "  db-status     查看 PostgreSQL 状态"
	@echo "  start         启动 Web 和扫描器"
	@echo "  stop          停止 Web 和扫描器"
	@echo "  restart       重启 Web 和扫描器"
	@echo "  restart-web   只重建并重启 Web"
	@echo "  restart-scanner 只重建并重启扫描器"
	@echo "  restart-service SERVICE=web|scanner|postgres"
	@echo "  status        查看服务状态"
	@echo "  logs          持续查看 Web 和扫描器日志"
	@echo "  web-logs      持续查看 Web 日志"
	@echo "  scanner-logs  持续查看扫描器日志"
	@echo "  run-once      执行一轮扫描"
	@echo "  test          运行全部测试"

setup: init-env build db-up

install:
	@test -x .venv/bin/python || python3 -m venv .venv
	@.venv/bin/pip install -r requirements.txt

init-env:
	@python3 scripts/init_postgres_env.py

build:
	@docker compose build web scanner

db-up:
	@CONFIG_FILE="$(CONFIG)" docker compose up -d postgres

db-stop:
	@CONFIG_FILE="$(CONFIG)" docker compose stop postgres

db-status:
	@CONFIG_FILE="$(CONFIG)" docker compose ps postgres

start: db-up
	@CONFIG_FILE="$(CONFIG)" docker compose up -d --build web scanner

stop:
	@CONFIG_FILE="$(CONFIG)" docker compose stop scanner web

restart: stop start

restart-web:
	@CONFIG_FILE="$(CONFIG)" docker compose up -d --build --force-recreate --no-deps web

restart-scanner:
	@CONFIG_FILE="$(CONFIG)" docker compose up -d --build --force-recreate --no-deps scanner

restart-service:
	@case "$(SERVICE)" in \
		web|scanner|postgres) ;; \
		*) echo "SERVICE 必须是 web、scanner 或 postgres"; exit 2 ;; \
	esac
	@CONFIG_FILE="$(CONFIG)" docker compose up -d --build --force-recreate --no-deps "$(SERVICE)"

web-start:
	@mkdir -p "$(RUN_DIR)" "$(LOG_DIR)"
	@if [ -f "$(WEB_PID)" ] && kill -0 "$$(cat "$(WEB_PID)")" 2>/dev/null; then \
		echo "Web 已运行，PID=$$(cat "$(WEB_PID)")"; \
	else \
		rm -f "$(WEB_PID)"; \
		nohup env PYTHONPATH="$(PYTHONPATH)" "$(PYTHON)" -m paper_observer.cli serve \
			--config "$(CONFIG)" >>"$(WEB_LOG)" 2>&1 & \
		echo $$! >"$(WEB_PID)"; \
		sleep 1; \
		if kill -0 "$$(cat "$(WEB_PID)")" 2>/dev/null; then \
			echo "Web 已启动，PID=$$(cat "$(WEB_PID)")，日志=$(WEB_LOG)"; \
		else \
			echo "Web 启动失败，请查看 $(WEB_LOG)"; \
			rm -f "$(WEB_PID)"; \
			exit 1; \
		fi; \
	fi

web-stop:
	@if [ -f "$(WEB_PID)" ]; then \
		pid="$$(cat "$(WEB_PID)")"; \
		if kill -0 "$$pid" 2>/dev/null; then \
			kill "$$pid"; \
			for _ in 1 2 3 4 5; do \
				kill -0 "$$pid" 2>/dev/null || break; \
				sleep 1; \
			done; \
			if kill -0 "$$pid" 2>/dev/null; then \
				echo "Web 未能正常停止，PID=$$pid"; \
				exit 1; \
			fi; \
			echo "Web 已停止"; \
		else \
			echo "Web PID 文件已过期"; \
		fi; \
		rm -f "$(WEB_PID)"; \
	else \
		echo "Web 未运行（没有 PID 文件）"; \
	fi

scanner-start:
	@mkdir -p "$(RUN_DIR)" "$(LOG_DIR)"
	@if [ -f "$(SCANNER_PID)" ] && kill -0 "$$(cat "$(SCANNER_PID)")" 2>/dev/null; then \
		echo "扫描器已运行，PID=$$(cat "$(SCANNER_PID)")"; \
	else \
		rm -f "$(SCANNER_PID)"; \
		nohup env PYTHONPATH="$(PYTHONPATH)" "$(PYTHON)" -m paper_observer.cli schedule \
			--config "$(CONFIG)" >>"$(SCANNER_LOG)" 2>&1 & \
		echo $$! >"$(SCANNER_PID)"; \
		sleep 1; \
		if kill -0 "$$(cat "$(SCANNER_PID)")" 2>/dev/null; then \
			echo "扫描器已启动，PID=$$(cat "$(SCANNER_PID)")，日志=$(SCANNER_LOG)"; \
		else \
			echo "扫描器启动失败，请查看 $(SCANNER_LOG)"; \
			rm -f "$(SCANNER_PID)"; \
			exit 1; \
		fi; \
	fi

scanner-stop:
	@if [ -f "$(SCANNER_PID)" ]; then \
		pid="$$(cat "$(SCANNER_PID)")"; \
		if kill -0 "$$pid" 2>/dev/null; then \
			kill "$$pid"; \
			for _ in 1 2 3 4 5; do \
				kill -0 "$$pid" 2>/dev/null || break; \
				sleep 1; \
			done; \
			if kill -0 "$$pid" 2>/dev/null; then \
				echo "扫描器未能正常停止，PID=$$pid"; \
				exit 1; \
			fi; \
			echo "扫描器已停止"; \
		else \
			echo "扫描器 PID 文件已过期"; \
		fi; \
		rm -f "$(SCANNER_PID)"; \
	else \
		echo "扫描器未运行（没有 PID 文件）"; \
	fi

status:
	@CONFIG_FILE="$(CONFIG)" docker compose ps

logs:
	@CONFIG_FILE="$(CONFIG)" docker compose logs -f --tail=100 web scanner

web-logs:
	@CONFIG_FILE="$(CONFIG)" docker compose logs -f --tail=100 web

scanner-logs:
	@CONFIG_FILE="$(CONFIG)" docker compose logs -f --tail=100 scanner

run-once:
	@env PYTHONPATH="$(PYTHONPATH)" "$(PYTHON)" -m paper_observer.cli run-once \
		--config "$(CONFIG)"

test:
	@env PYTHONPATH="$(PYTHONPATH)" "$(PYTHON)" -m pytest -q
