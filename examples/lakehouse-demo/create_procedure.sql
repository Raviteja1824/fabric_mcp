-- Run this entire file as one query in your Lakehouse SQL analytics endpoint.
-- First load the Delta table using the supplied Fabric notebook.
-- CREATE intentionally fails if the procedure already exists, preserving its definition.
CREATE PROCEDURE [dbo].[GetMonthlySales]
    @Year int,
    @Month int,
    @City varchar(100) = NULL
AS
BEGIN
    SET NOCOUNT ON;

    IF @Year IS NULL OR @Year < 1 OR @Year > 9998
       OR @Month IS NULL OR @Month < 1 OR @Month > 12
    BEGIN
        THROW 50001, 'Provide Year between 1 and 9998 and Month between 1 and 12.', 1;
    END;

    DECLARE @StartDate date = DATEFROMPARTS(@Year, @Month, 1);
    DECLARE @EndDate date = DATEADD(month, 1, @StartDate);

    SELECT
        City,
        COUNT(*) AS OrderCount,
        SUM(Quantity) AS TotalQuantity,
        CAST(SUM(Quantity * UnitPrice) AS decimal(18, 2)) AS TotalSales
    FROM [dbo].[mcp_demo_sales]
    WHERE OrderDate >= @StartDate
      AND OrderDate < @EndDate
      AND (@City IS NULL OR City = @City)
    GROUP BY City
    ORDER BY City;

    RETURN 0;
END;
