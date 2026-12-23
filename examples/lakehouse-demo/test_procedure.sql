-- Run these checks AFTER running create_procedure.sql in a separate query.

-- Expected: 12 rows.
SELECT COUNT(*) AS LoadedRows FROM [dbo].[mcp_demo_sales];

-- November: Bengaluru 5000.00, Chennai 19000.00, Hyderabad 17000.00.
EXEC [dbo].[GetMonthlySales] @Year = 2026, @Month = 11;

-- November filtered: one row, Hyderabad, 3 orders, 7 units, 17000.00.
EXEC [dbo].[GetMonthlySales] @Year = 2026, @Month = 11, @City = 'Hyderabad';

-- December: Bengaluru 24000.00, Chennai 2500.00, Hyderabad 1500.00.
EXEC [dbo].[GetMonthlySales] @Year = 2026, @Month = 12;

-- Empty-month check: no rows; successful execution.
EXEC [dbo].[GetMonthlySales] @Year = 2026, @Month = 10;

-- Optional validation check: uncomment and run separately; expected SQL error 50001.
-- EXEC [dbo].[GetMonthlySales] @Year = 2026, @Month = 13;
