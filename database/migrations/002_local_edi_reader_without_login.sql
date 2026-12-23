-- Local development: least-privilege database user for Text-to-SQL impersonation.
-- On a local SQL Server the API usually connects with Windows authentication as dbo. Generated
-- SQL must not run with those rights, so the SQL agents execute every query as this user
-- (EDI_TEXT_TO_SQL__EXECUTE_AS_USER=edi_reader -> EXECUTE AS USER ... REVERT).
-- A user WITHOUT LOGIN cannot sign in; it only exists for impersonation.
-- Azure SQL uses 001_create_edi_reader.sql (contained user with password) instead.
-- Run once as a database owner, e.g.:
--   sqlcmd -S localhost -d AdventureWorks2022 -E -i database/migrations/002_local_edi_reader_without_login.sql
-- Re-running is safe.

IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = N'edi_reader')
    CREATE USER edi_reader WITHOUT LOGIN;
GO

GRANT SELECT ON SCHEMA::Sales TO edi_reader;
GRANT SELECT ON SCHEMA::Production TO edi_reader;
GRANT SELECT ON SCHEMA::Purchasing TO edi_reader;
GRANT SELECT ON SCHEMA::HumanResources TO edi_reader;
GO

DENY SELECT ON Sales.CreditCard TO edi_reader;
DENY SELECT ON Sales.PersonCreditCard TO edi_reader;
DENY SELECT ON HumanResources.JobCandidate TO edi_reader;
ALTER ROLE db_denydatawriter ADD MEMBER edi_reader;
GO
