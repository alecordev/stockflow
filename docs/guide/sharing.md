# Stories, dashboards and standalone pages

| I want to | Use |
|---|---|
| Explain results to people who will not open the model | A story |
| Let people decide and see what happens | A dashboard on the *Play* page |
| Print or edit the results | *Download* on a run: PDF or Word |
| Send something that works without this platform | A page with sliders, or a downloaded story |
| Continue in another tool | Export to CSV, Parquet, Python, R, Julia, MATLAB, JavaScript or LaTeX |

## Stories

*Stories* in the header, or *Add to a story* on a run. A story is a sequence of blocks: text (Markdown), a chart,
numbers, live sliders, a map or a diagram. Every block except text shows a finished simulation.

- A story uses the model **as it was when the run was made**. Later edits do not change it.
- A run or model that a story shows cannot be deleted. Remove the block first.
- Stories live in the database of this installation; the [backup](../../RUNBOOK.md#data) includes them.
- Text cannot contain HTML, tables or images; links may go to web and mail addresses only.
- There are no logins: everybody who reaches the platform can read and change every story.

## Dashboards

On the *Play* page choose charts, numbers and decisions, then save them under a name. The choice is stored in the
model file (`dashboards`), so it travels with it. The address of the page keeps a choice too.

## Standalone pages

```sh
uv run stockflow export examples/epidemic.yaml html -o epidemic.html
```

One file, about 100 KB, with sliders, scenarios and charts. The model is calculated in the browser; nothing is
loaded from or sent to a server. The same is offered under *Export*, and a story can be downloaded as one file.

- **The file contains the whole model.** Do not send it if the equations are confidential.
- Sliders appear for constants that have a `range` or that a scenario changes.
- Models with agents or processes cannot be exported this way. In a story their sliders become fixed curves.
- Models with noise use other random numbers than the platform, so their curves differ from a stored run.
- Needs a browser from 2024 or later. Checked in Chromium only.
