# أوامر المشروع (TOOLING 4). كل أمر يقرأ .env من الجذر (make env ينشئه بقيم عشوائية).
SHELL := /bin/sh
ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
LOAD_ENV := set -a; . $(ROOT)/.env; set +a;
BUILD_ID ?= $(shell git -C $(ROOT) rev-parse --short HEAD 2>/dev/null || echo local)

.PHONY: help env install db-start db-stop dev seed scenario test test-backend test-frontend e2e \
        lint schema schema-check invariants build-frontend build deploy ci

help:
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | sed 's/:.*## /\t/'

env: ## ينشئ .env بقيم عشوائية إن لم يوجد (للتشغيل المحلي)
	@$(ROOT)/scripts/make-env.sh local

install: ## يثبّت اعتماديات الخلفية والواجهة بالإصدارات المثبّتة
	cd backend && uv sync --frozen
	cd frontend && pnpm install --frozen-lockfile

db-start: ## يشغّل PostgreSQL محلياً بلا Docker (.pgdata)
	@$(ROOT)/scripts/db-local.sh start

db-stop: ## يوقف PostgreSQL المحلي
	@$(ROOT)/scripts/db-local.sh stop

dev: ## يشغّل بيئة التطوير على http://localhost:8080
	@$(ROOT)/scripts/dev.sh

seed: ## يزرع قالب الموازنة وشجرة الحسابات وقواعد الاستقطاع ومكوّنات المرتب (يُعاد بلا ضرر)
	$(LOAD_ENV) cd backend && uv run python manage.py seed_budget_template && uv run python manage.py seed_chart && uv run python manage.py seed_deduction_rules && uv run python manage.py seed_payroll_components

# في قاعدة اختبار تُنشأ وتُحذف: القيود لا تُحذف بعد ترحيلها، فلا تُبنى في قاعدة التطوير.
scenario: ## يبني السيناريو المرجعي كاملاً في قاعدة اختبار، ويقارنه بالملحق، ويفحص الثوابت عليه
	$(LOAD_ENV) cd backend && uv run pytest -q tests/closing/test_scenario.py

test: test-backend test-frontend ## اختبارات الخلفية ووحدات الواجهة

test-backend:
	$(LOAD_ENV) cd backend && uv run pytest -q

test-frontend:
	cd frontend && pnpm test

e2e: ## اختبارات الواجهة على ناتج البناء خلف nginx، مجموعات (E2E_JOBS=3 لثلاث معاً)
	$(LOAD_ENV) $(ROOT)/scripts/e2e-groups.sh

lint: ## ruff وقواعد الخلفية الخاصة و ESLint وفحص الأنواع
	cd backend && uv run ruff check . && uv run ruff format --check . && uv run python -m tools.lint_rules
	cd frontend && pnpm lint && pnpm typecheck

schema: ## يولّد openapi.json وأنواع الواجهة
	$(LOAD_ENV) cd backend && uv run python -m tools.schema_check --write
	cd frontend && pnpm schema

schema-check: ## يفشل إن لم يُولَّد المخطط أو الأنواع بعد تغيير في الـ API
	@$(ROOT)/scripts/schema-check.sh

invariants: ## manage.py check_invariants
	$(LOAD_ENV) cd backend && uv run python manage.py check_invariants

build-frontend: ## يبني out/ وعامل الخدمة برقم البناء
	cd frontend && BUILD_ID=$${BUILD_ID:-dev} pnpm build

build: ## يبني صور الإنتاج برقم بناء واحد للواجهة والخلفية
	BUILD_ID=$(BUILD_ID) docker compose build

deploy: ## ينشر على الخادم: بناء، نسخة احتياطية، ترحيل، تشغيل (docs/DEPLOY.md)
	@$(ROOT)/scripts/deploy.sh

ci: ## الفحص المستمر بترتيبه (TOOLING 5)
	$(MAKE) lint
	$(MAKE) schema-check
	$(MAKE) test
	$(MAKE) scenario
	$(LOAD_ENV) $(MAKE) build-frontend
	$(MAKE) e2e
	$(MAKE) invariants
