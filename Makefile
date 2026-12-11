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

.PHONY: help setup install init-env db-up db-stop db-status \
	start stop restart web-start web-stop scanner-start scanner-stop \
	status logs web-logs scanner-logs run-once test

help:
	@echo "用法: make <命令> [CONFIG=config/live.yaml]"
	@echo ""
	@echo "  setup         创建虚拟环境、安装依赖、初始化 PostgreSQL"
	@echo "  db-up         启动 PostgreSQL"
	@echo "  db-stop       停止 PostgreSQL（保留数据）"
	@echo "  db-status     查看 PostgreSQL 状态"
	@echo "  start         启动 Web 和扫描器"
	@echo "  stop          停止 Web 和扫描器"
	@echo "  restart       重启 Web 和扫描器"
	@echo "  status        查看服务状态"
	@echo "  logs          持续查看 Web 和扫描器日志"
	@echo "  web-logs      持续查看 Web 日志"
	@echo "  scanner-logs  持续查看扫描器日志"
	@echo "  run-once      执行一轮扫描"
	@echo "  test          运行全部测试"

setup: install init-env db-up

install:
	@test -x .venv/bin/python || python3 -m venv .venv
	@.venv/bin/pip install -r requirements.txt

init-env:
	@$(PYTHON) scripts/init_postgres_env.py

db-up:
	@docker compose up -d postgres

db-stop:
	@docker compose stop postgres

db-status:
	@docker compose ps postgres

start: web-start scanner-start

stop: scanner-stop web-stop

restart: stop start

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
	@printf "PostgreSQL: "; \
	if docker compose ps --status running postgres 2>/dev/null | grep -q postgres; then \
		echo "运行中"; \
	else \
		echo "未运行"; \
	fi
	@printf "Web: "; \
	if [ -f "$(WEB_PID)" ] && kill -0 "$$(cat "$(WEB_PID)")" 2>/dev/null; then \
		echo "运行中 PID=$$(cat "$(WEB_PID)")"; \
	else \
		echo "未运行"; \
	fi
	@printf "扫描器: "; \
	if [ -f "$(SCANNER_PID)" ] && kill -0 "$$(cat "$(SCANNER_PID)")" 2>/dev/null; then \
		echo "运行中 PID=$$(cat "$(SCANNER_PID)")"; \
	else \
		echo "未运行"; \
	fi

logs:
	@mkdir -p "$(LOG_DIR)"
	@touch "$(WEB_LOG)" "$(SCANNER_LOG)"
	@tail -n 100 -F "$(WEB_LOG)" "$(SCANNER_LOG)"

web-logs:
	@mkdir -p "$(LOG_DIR)"
	@touch "$(WEB_LOG)"
	@tail -n 100 -F "$(WEB_LOG)"

scanner-logs:
	@mkdir -p "$(LOG_DIR)"
	@touch "$(SCANNER_LOG)"
	@tail -n 100 -F "$(SCANNER_LOG)"

run-once:
	@env PYTHONPATH="$(PYTHONPATH)" "$(PYTHON)" -m paper_observer.cli run-once \
		--config "$(CONFIG)"

test:
	@env PYTHONPATH="$(PYTHONPATH)" "$(PYTHON)" -m pytest -q
