-- Defence in depth for Text-to-SQL: column-level DENY for columns that no role may ever read.
-- The validator and the department catalogs already exclude them; this makes the database reject
-- them as well. Run after 001 (Azure) or 002 (local) as a database owner, e.g.:
--   sqlcmd -S localhost -d AdventureWorks2022 -E -b -i database/migrations/003_deny_never_columns.sql
-- Re-running is safe. Sensitive columns that hr:sensitive:read may aggregate (Rate, Gender,
-- BirthDate, MaritalStatus) stay readable; the HR dashboard uses them.

DENY SELECT ON HumanResources.Employee (NationalIDNumber) TO edi_reader;
DENY SELECT ON Sales.SalesOrderHeader (CreditCardID, CreditCardApprovalCode) TO edi_reader;
DENY SELECT ON Sales.SalesPerson (Bonus, CommissionPct) TO edi_reader;
-- Contact data in views of granted schemas (Person.* itself is not granted).
DENY SELECT ON HumanResources.vEmployee TO edi_reader;
DENY SELECT ON HumanResources.vJobCandidate TO edi_reader;
DENY SELECT ON HumanResources.vJobCandidateEducation TO edi_reader;
DENY SELECT ON HumanResources.vJobCandidateEmployment TO edi_reader;
DENY SELECT ON Sales.vIndividualCustomer TO edi_reader;
DENY SELECT ON Sales.vPersonDemographics TO edi_reader;
DENY SELECT ON Sales.vSalesPerson TO edi_reader;
DENY SELECT ON Sales.vStoreWithContacts TO edi_reader;
DENY SELECT ON Purchasing.vVendorWithContacts TO edi_reader;
GO
