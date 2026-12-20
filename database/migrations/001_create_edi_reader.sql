-- Least-privilege, read-only database user for the API (contained user, no server login).
-- Run once per database as the server admin, e.g.:
--   sqlcmd -S <server>.database.windows.net -d AdventureWorks2022 -U ediadmin -P <admin-pw> -N
--          -v ReaderPassword="<generated password>" -i database/migrations/001_create_edi_reader.sql
-- The password is supplied at run time and never stored in the repository.
-- Re-running is safe: the user is created only if missing and grants are idempotent.

IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = N'edi_reader')
    CREATE USER edi_reader WITH PASSWORD = N'$(ReaderPassword)';
ELSE
    ALTER USER edi_reader WITH PASSWORD = N'$(ReaderPassword)';
GO

-- Read access only to the schemas the dashboards and department agents use.
GRANT SELECT ON SCHEMA::Sales TO edi_reader;
GRANT SELECT ON SCHEMA::Production TO edi_reader;
GRANT SELECT ON SCHEMA::Purchasing TO edi_reader;
GRANT SELECT ON SCHEMA::HumanResources TO edi_reader;
GO

-- Never readable by the application (see docs/architecture/security.md data-access matrix).
DENY SELECT ON Sales.CreditCard TO edi_reader;
DENY SELECT ON Sales.PersonCreditCard TO edi_reader;
DENY SELECT ON HumanResources.JobCandidate TO edi_reader;
-- Belt and braces: no writes, no DDL.
ALTER ROLE db_denydatawriter ADD MEMBER edi_reader;
GO
