# Database

| Folder | Purpose | Phase |
|---|---|---|
| `adventureworks/` | Restore script for the Microsoft AdventureWorks sample (OLTP). The `.bak` is downloaded from Microsoft's official `sql-server-samples` releases and is git-ignored. `restore-local.ps1` restores it into a local (non-Docker) SQL Server instance | 2 |
| `metadata/` | Department schema metadata, column sensitivity and business glossary used for schema retrieval | 2-3 |
| `migrations/` | Least-privilege logins, curated views and PostgreSQL/pgvector schema migrations | 2, 5 |

AdventureWorks is fictional Microsoft sample data. Dashboards and SQL answers are computed from it; KPI pages state the data source.
