# Frozen three-shot SQL rewrite prompt

Experiment: `qwen35-9b-colab-nf4-three-shot-test-v1`.

This is a readable view of the user-message template. Substitute the full frozen test SQL for
`{{INPUT_SQL}}`; the message ends at `</sql>` without a trailing newline.

```text
Optimize the following SQL for DuckDB execution efficiency.
Preserve its complete results: duplicate rows, NULL behavior, output columns and
types, multiple result sets, and ordering where specified. Do not assume any
schema constraints, indexes, row counts, statistics, or data distribution beyond
what the SQL itself states. Do not change file paths or add limits or filters
that alter the results. Return only the complete rewritten SQL, without Markdown
or explanation. Use only read-only SELECT/WITH or EXPLAIN statements.
Use the three training examples below as demonstrations. You have no tools, execution feedback about the target query, or additional target database context.

Example 1:
Original SQL:
SELECT a.name, t.title, c.nr_order
FROM aka_name a
JOIN cast_info c ON a.person_id = c.person_id
JOIN aka_title t ON c.movie_id = t.movie_id
WHERE t.production_year = 2020
ORDER BY c.nr_order;

Optimized SQL:
WITH filtered_titles AS (
    SELECT movie_id, title
    FROM aka_title
    WHERE production_year = 2020
)
SELECT a.name, t.title, c.nr_order
FROM aka_name a
JOIN cast_info c ON a.person_id = c.person_id
JOIN filtered_titles t ON c.movie_id = t.movie_id
ORDER BY c.nr_order;
Explanation: Place the existing production-year filter in a projected relation before the joins. Keep all join predicates, duplicate multiplicity, output columns and ordering unchanged. This can expose a smaller join input; DuckDB may already perform the same pushdown.

Example 2:
Original SQL:
SELECT
    SUM(l_extendedprice * (1 - l_discount)) AS revenue,
    o_orderstatus
FROM
    lineitem
JOIN
    orders ON lineitem.l_orderkey = orders.o_orderkey
WHERE
    l_shipdate >= '1997-01-01' AND l_shipdate < '1998-01-01'
GROUP BY
    o_orderstatus
ORDER BY
    revenue DESC;
Optimized SQL:
WITH filtered_lineitem AS (
    SELECT *
    FROM lineitem
    WHERE l_shipdate >= '1997-01-01' AND l_shipdate < '1998-01-01'
),
joined_data AS (
    SELECT
        SUM(l_extendedprice * (1 - l_discount)) AS revenue,
        o_orderstatus
    FROM filtered_lineitem
    JOIN orders ON filtered_lineitem.l_orderkey = orders.o_orderkey
    GROUP BY o_orderstatus
)
SELECT
    revenue,
    o_orderstatus
FROM joined_data
ORDER BY revenue DESC;
Explanation: Isolate the existing ship-date restriction before joining and aggregating, retaining the same SUM expression, grouping and ordering. This exposes filtering before aggregation without changing NULL or duplicate behavior; benefits depend on the optimizer and data.

Example 3:
Original SQL:
SELECT COUNT(*) FROM (
	SELECT r.id, s.id
	FROM employees r, employees s
	WHERE r.salary < s.salary AND r.tax > s.tax
) q1;

Optimized SQL:
WITH q1 AS (
    SELECT COUNT(*)
    FROM employees r
    JOIN employees s ON r.salary < s.salary AND r.tax > s.tax
)
SELECT * FROM q1;
Explanation: Count the qualifying inequality-join pairs directly instead of projecting both IDs into a derived table first. Retain both inequalities and COUNT(*) so duplicates and empty-input count behavior are preserved. This can avoid unnecessary intermediate projection.

Now rewrite the target query. Return only its complete SQL.
<sql>
{{INPUT_SQL}}
</sql>
```

The tokenizer applies its chat template with thinking disabled. Only the three
fixed training examples are supplied; there is no target-query execution feedback,
repair loop, schema or plan. Temperature is zero, seed is zero, and each unique
target receives one response. Model revision and NF4 quantization match the vLLM
zero-shot pass.

Examples SHA-256: `40b00d3446f202cf433e8a836cd3e88f35de21e5378335c8e8a9a7eb0df3449d`.

Examples and historical evidence: [few_shot/v1/examples.json](few_shot/v1/examples.json).
Approach and reproduction: [QWEN35_COLAB_FEW_SHOT.md](QWEN35_COLAB_FEW_SHOT.md).

The display above strips trailing spaces inside the training SQL. This JSON string
is the authoritative exact message template, including those spaces and newlines:

```json
"Optimize the following SQL for DuckDB execution efficiency.\nPreserve its complete results: duplicate rows, NULL behavior, output columns and\ntypes, multiple result sets, and ordering where specified. Do not assume any\nschema constraints, indexes, row counts, statistics, or data distribution beyond\nwhat the SQL itself states. Do not change file paths or add limits or filters\nthat alter the results. Return only the complete rewritten SQL, without Markdown\nor explanation. Use only read-only SELECT/WITH or EXPLAIN statements.\nUse the three training examples below as demonstrations. You have no tools, execution feedback about the target query, or additional target database context.\n\nExample 1:\nOriginal SQL:\nSELECT a.name, t.title, c.nr_order\nFROM aka_name a\nJOIN cast_info c ON a.person_id = c.person_id\nJOIN aka_title t ON c.movie_id = t.movie_id\nWHERE t.production_year = 2020\nORDER BY c.nr_order;\n\nOptimized SQL:\nWITH filtered_titles AS (\n    SELECT movie_id, title\n    FROM aka_title\n    WHERE production_year = 2020\n)\nSELECT a.name, t.title, c.nr_order\nFROM aka_name a\nJOIN cast_info c ON a.person_id = c.person_id\nJOIN filtered_titles t ON c.movie_id = t.movie_id\nORDER BY c.nr_order;\nExplanation: Place the existing production-year filter in a projected relation before the joins. Keep all join predicates, duplicate multiplicity, output columns and ordering unchanged. This can expose a smaller join input; DuckDB may already perform the same pushdown.\n\nExample 2:\nOriginal SQL:\nSELECT \n    SUM(l_extendedprice * (1 - l_discount)) AS revenue, \n    o_orderstatus \nFROM \n    lineitem \nJOIN \n    orders ON lineitem.l_orderkey = orders.o_orderkey \nWHERE \n    l_shipdate >= '1997-01-01' AND l_shipdate < '1998-01-01' \nGROUP BY \n    o_orderstatus \nORDER BY \n    revenue DESC;\nOptimized SQL:\nWITH filtered_lineitem AS (\n    SELECT *\n    FROM lineitem\n    WHERE l_shipdate >= '1997-01-01' AND l_shipdate < '1998-01-01'\n),\njoined_data AS (\n    SELECT\n        SUM(l_extendedprice * (1 - l_discount)) AS revenue,\n        o_orderstatus\n    FROM filtered_lineitem\n    JOIN orders ON filtered_lineitem.l_orderkey = orders.o_orderkey\n    GROUP BY o_orderstatus\n)\nSELECT\n    revenue,\n    o_orderstatus\nFROM joined_data\nORDER BY revenue DESC;\nExplanation: Isolate the existing ship-date restriction before joining and aggregating, retaining the same SUM expression, grouping and ordering. This exposes filtering before aggregation without changing NULL or duplicate behavior; benefits depend on the optimizer and data.\n\nExample 3:\nOriginal SQL:\nSELECT COUNT(*) FROM (\n\tSELECT r.id, s.id\n\tFROM employees r, employees s\n\tWHERE r.salary < s.salary AND r.tax > s.tax\n) q1;\n\nOptimized SQL:\nWITH q1 AS (\n    SELECT COUNT(*)\n    FROM employees r\n    JOIN employees s ON r.salary < s.salary AND r.tax > s.tax\n)\nSELECT * FROM q1;\nExplanation: Count the qualifying inequality-join pairs directly instead of projecting both IDs into a derived table first. Retain both inequalities and COUNT(*) so duplicates and empty-input count behavior are preserved. This can avoid unnecessary intermediate projection.\n\nNow rewrite the target query. Return only its complete SQL.\n<sql>\n{{INPUT_SQL}}\n</sql>"
```

Exact template SHA-256: `5bcb5f711321328e19d1d0d7e2b743ddff319434d7dacd4e5bc4e8fd0fbabfe5`.
