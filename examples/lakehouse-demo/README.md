# Test the MCP with a Fabric Lakehouse

This demo contains 12 fictional sales orders across three cities in November and December 2026. Prices and totals are INR. Each row is one order with one product. It creates a Delta table named `mcp_demo_sales` and a read-only SQL procedure named `dbo.GetMonthlySales`.

## 1. Load the sample table

1. Import `load_sample_data.ipynb` as a notebook into your Fabric workspace.
2. Attach your **test lakehouse** and set it as the notebook's **default lakehouse**. Use the normal PySpark runtime.
3. Run the notebook. It includes the contents of `sales.csv`, so you do not need to upload the CSV separately.
4. Confirm that `mcp_demo_sales` appears under **Tables** with 12 rows.

The notebook specifies SQL-compatible types explicitly: integer, date, string and decimal. It creates a managed Delta table, preserving exact decimal prices. It stops if the table already exists; it does not overwrite or append duplicate records. If you already loaded this demo, skip the write cell and inspect the existing table.

`sales.csv` is also supplied for manual upload if you prefer. Uploading it to **Files** alone does not create a queryable Delta table; convert/load it into **Tables**. The notebook is the simplest reproducible route.

## 2. Create the stored procedure

1. Open the test lakehouse's **SQL analytics endpoint**.
2. Wait for the table to appear as `dbo.mcp_demo_sales`. If needed, refresh the endpoint's metadata; a newly created Spark table can take time to appear.
3. Open a new SQL query, paste the entire contents of `create_procedure.sql`, and run it as one batch. Run the creation statement separately from the test queries.
4. Run the queries in `test_procedure.sql`.

The SQL file uses `CREATE PROCEDURE`, so an existing procedure with the same name is preserved and creation fails. If this is your own earlier demo procedure, inspect it before deliberately choosing `ALTER PROCEDURE` to update it. If your table is in a different schema, update the table reference in the procedure to match the SQL endpoint explorer.

Load the table through Spark/the lakehouse, and create the procedure through the SQL endpoint. The SQL endpoint can read the Delta table but cannot insert these rows into it.

## 3. Check the expected result

```sql
EXEC dbo.GetMonthlySales @Year = 2026, @Month = 11;
```

| City | OrderCount | TotalQuantity | TotalSales |
|---|---:|---:|---:|
| Bengaluru | 3 | 5 | 5000.00 |
| Chennai | 3 | 5 | 19000.00 |
| Hyderabad | 3 | 7 | 17000.00 |

November totals across the three rows: **9 orders, 17 units, ₹41,000.00**.

The optional city filter narrows the result:

```sql
EXEC dbo.GetMonthlySales @Year = 2026, @Month = 11, @City = 'Hyderabad';
```

Expected: Hyderabad, 3 orders, 7 units, ₹17,000.00. Omitting `City` or passing NULL returns all cities for that month. A month without orders returns an empty result set.

## 4. Run it through the MCP

In the MCP project's `.env`, add this name to the existing allowlist, preserving any other procedure names:

```dotenv
ALLOWED_PROCEDURES=["dbo.GetMonthlySales"]
```

Set `FABRIC_WORKSPACE_ID` and `FABRIC_SQL_ITEM_ID` for the test lakehouse SQL analytics endpoint used by the official Fabric SQL MCP. Restart the MCP process after changing its environment. For Container Apps, update/redeploy the app configuration; editing a local `.env` does not update a running cloud revision.

The service principal needs Fabric item access and SQL permissions. An administrator can adapt these grants in the test SQL endpoint:

```sql
GRANT EXECUTE ON OBJECT::[dbo].[GetMonthlySales] TO [your-service-principal-name];
GRANT VIEW DEFINITION ON OBJECT::[dbo].[GetMonthlySales] TO [your-service-principal-name];
```

If table access is not covered by ownership chaining or existing permissions, the administrator can grant this specific demo table:

```sql
GRANT SELECT ON OBJECT::[dbo].[mcp_demo_sales] TO [your-service-principal-name];
```

First use `list_procedures`, then `describe_procedure` for schema `dbo` and procedure `GetMonthlySales`. The parameters should be `@Year int`, `@Month int`, and `@City varchar(100)`. The catalog may not identify the default for `@City`; the procedure definition sets it to NULL.

Call `execute_procedure` with `mcp-call.json`, or ask your connected client:

> Run dbo.GetMonthlySales for November 2026 and show sales by city.

The official MCP response is preserved under `upstream_result`. Look for the same three rows. If the official server returns the gateway's final completion marker, the wrapper also reports `return_code: 0` and `execution_complete: true`. Otherwise completion is unconfirmed; do not automatically rerun the procedure. Upstream result formatting and row limits apply.

## Validation status

The CSV values and expected aggregates were checked locally, and the generated notebook's Python syntax was checked. The notebook and SQL procedure have not been executed in your Fabric workspace. The gateway now uses the official Fabric SQL MCP; run the staged checks in the project README before the demo execution.
