---
name: react-dashboard
description: Conventions for the React + TypeScript frontend - pages, React Query data fetching, auth-aware API client, Tailwind layout, Recharts dashboards, filters, drill-downs, accessibility and tests. Use when working in frontend/.
---

# React & dashboard development

## Structure
- `src/pages/<Area>/<Area>Page.tsx` — one folder per page (8 pages, see `src/navigation.ts`).
- `src/components` shared UI, `src/charts` Recharts wrappers, `src/hooks` data hooks,
  `src/services` API calls, `src/types` API types mirroring backend Pydantic models.
- Navigation and page guards use permissions from `/api/v1/me` (`RequirePermission`). This is UX
  only; every API call must still handle 403.

## Data
- Server state via React Query: `useQuery({ queryKey: ['sales','kpis',filters], queryFn })`.
  Filters are part of the key and are sent to the API — **filtering happens server-side**.
- Use `apiGet` (bearer token, error envelope → `ApiError` with `requestId`).
- KPIs are computed by the backend; the browser only formats. Show each KPI's definition
  (from the API) in a tooltip/info panel.
- Never ship hard-coded or random chart data. Seeded demo data must be labelled in the UI.

## Dashboards
- KPI card, chart, and data-table for every chart (accessibility + verifiability).
- States: loading skeleton, empty, error (with request ID), forbidden.
- Drill-down: clicking a chart element updates URL search params → refetch.
- "Ask about this" sends `{department, filters, date_range, kpi_id, selection}` to the assistant.
- Formatting via `Intl.NumberFormat`/`Intl.DateTimeFormat`; currency/units on axes.

## Quality
Strict TS, oxlint, Prettier. Tests with Vitest + Testing Library (query by role/name), Playwright
for flows. Commands: `npm run lint`, `npm run typecheck`, `npm test`, `npm run test:e2e`.
