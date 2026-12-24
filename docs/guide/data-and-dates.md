# Dates and measured data

## Dates

Give the model the date at time 0 and a calendar unit. Charts, tables, sliders and exports then show dates:

```yaml
time: {origin: 2024-09-02, stop: 240, step: 0.125, unit: day}
```

The model still counts in numbers, so nothing changes in the results. In the interface: *Edit diagram*, select
nothing, *Time of the model*. Details: [model format](../model-format.md#dates).

## Import a table

In the interface: *Add measurements* on the page of a model. On the command line:

```sh
uv run stockflow import-data model.yaml cases.csv --time week --series cases=reported_cases -o new.yaml
```

This reads the column `week` as time and stores the column `cases` as the data series `reported_cases`. Without
`-o` it writes a new file; your model is not overwritten unless you name it.

Accepted are CSV, TSV and text files with commas, semicolons or tabs, and Excel workbooks (`.xlsx`, `.xlsm`).
Macros and formulas are never executed; a formula counts with the value that Excel saved.

| Question | What happens |
|---|---|
| Titles above the table, a row of units, notes below it | Left out |
| `12%`, `(5)`, `1.234,50 €` | 0.12, -5 and 1234.5. What was guessed is shown as a warning, before the import too |
| A row "Total" among dates | Refused, with the number of the row: remove it |
| Decimal commas | Recognised (`12,5` with semicolons between columns) |
| Dates such as `02.09.2024` | Read with the day first when they contain points, with a warning. `2024-09-02` is never ambiguous |
| Several places below each other in one table | Choose the column that separates them (`--split`) |
| Other units | Give each series a factor in the interface or the API |
| Empty cells | Skipped. The interface can treat them as zero or refuse them |
| Two rows with the same time | Refused. The interface can take the mean, sum, first or last |
| The model has no date at time 0 | Give one with `--origin`, and `--unit` if it has no unit |

Limits: 10 MB for one file on the platform (`STOCKFLOW_MAX_UPLOAD_BYTES`), 4,000,000 cells, 100,000 points in one
import. A large import takes about 0.1 ms per point.

Comments in a model file survive. Importing a series again under the same name replaces it.

Next: [calibrate and check](forecasts.md).
