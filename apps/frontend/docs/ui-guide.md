# UI guide

## Models

The first page lists your models and the bundled examples. Each picture is drawn from the model's
structure. Search looks at titles, descriptions and tags; a tag button filters by one tag.

- **New model** opens a small working model in YAML, TOML or JSON. The format can be changed until
  you edit the text.
- **Import** converts an `.mdl` file of Vensim, or differential equations in LaTeX, and lists what
  could not be converted. Nothing is saved until you press *Create model*.
- Examples are read-only. Duplicate one, or edit its source and save it as your own model.

## Model page

**Diagram.** Boxes are stocks, bow ties are flows, circles are auxiliaries, diamonds are constants,
squares are table functions and data series, clouds are the model's boundary. `+` and `−` give the
polarity of an influence; no sign means that it could not be determined. Select a variable to see its
equation and direct neighbours. Under *Loops*, point at a feedback loop to preview it or press it to
keep it highlighted.

**Edit diagram.** Choose a tool and press the canvas, or double-click the canvas and choose a kind.

| Action | How |
|---|---|
| Tools | `V` select, `S` stock, `F` flow, `A` auxiliary, `C` constant, `T` table, `L` influence |
| Flow | Drag from stock to stock, or between a stock and the empty canvas |
| Influence | Drag from the cause to the effect. An empty equation gets the name; otherwise it is listed as a missing input that you insert |
| Rename, equation, unit, description | Properties of the selected variable; a new name is changed in every equation |
| Table function | Drag its points, press the line to add one, or type values |
| Delete | `Delete`; you are asked first if other variables use it |
| Undo, redo, save | `Ctrl+Z`, `Ctrl+Shift+Z`, `Ctrl+S` |

Positions are saved with the model. The grid button arranges the diagram again.

**Time of the model** is shown in the editor while nothing is selected: start, stop, step, unit, and the
calendar date at time 0. With a date, every chart, table and slider shows dates. This needs a unit of
the calendar, from second to year. Equations still count in numbers.

**Add measurements.** Drop a CSV or Excel file, check what each column was taken for, and give every
series a name, a unit and a factor. For a table that lists several places or groups below each other,
choose the column that separates them. Decide what happens to empty cells and to rows with the same
time. The result shows the points and what to check. *Save and calibrate* continues with the new
series; for an example the measurements go into a copy.

**Live.** Charts follow the sliders at once; the faint line is the result before the last change. Models
that are too large for this offer a normal run instead.

**Equations.** All equations, typeset or as text. *Points of balance* finds the states in which every
stock stands still and says what happens after a small push.

*Tipping points* follows the points of balance while one constant changes. Solid lines are stable,
dashed ones unstable; a band shows the range of a lasting oscillation. Marked points say what changes
there, and a vertical line shows the present value. A message tells when the search was stopped early;
a narrower range then helps. Models with random parts have no points of balance.

**Versions.** Every save adds a version. Compare two side by side, or restore one; restoring adds a new
version, so nothing is lost. Examples have no versions.

**Rules** (listed next to *Variables* when a model has some) give constants another value while a condition
holds. The list says in words when each rule starts and ends and what it changes; choosing one marks its
state in the diagram. In *Edit diagram*, rules are listed while nothing is selected. *Add a rule* starts one
that never begins until you write its condition; a constant also has the button *Change it by a rule*.
The state of a rule and the values in force are computed, so selecting them opens the rule.

**Maps** (for models with arrays) shows values at the places of a dimension. Choose what colour, circle area
and arrows show. Type positions, drag the places in the preview, or move them with the arrow keys (`Shift`
for larger steps). *Import from a GeoJSON file* takes outlines: choose the property that holds the names;
matching places move into their area. The file stays in your browser, only simplified outlines are
saved in the model. Saving a map in an example creates a copy.

**Export** gives the model file, a web page with sliders that works without this server, a LaTeX document, or
a program in JavaScript, Python, Julia, MATLAB or R.

**Source.** The text is checked while you type. Press an error to go to its line. `Ctrl+S` saves.

If a newer version of Stockflow refuses a model that an older one accepted, its page shows what is wrong and only the
source. Correct and save it, and the other views return.

**Run settings.**

- *Simulate*: choose one or more scenarios. Changed constants add a scenario named *Custom*.
- *Sensitivity*: use an analysis defined in the model or define one here.
- *Optimize*: maximize, minimize, or fit a variable to a data series.
- *Calibrate*: find the ranges of constants that agree with measurements.
- *Policies*: search for the best compromises between two to four goals.
- *Test*: run the tests of the model and checks that apply to every model.
- *Forecast*: hide the later measurements, calibrate on the earlier ones and compare.
- *Discover*: find the conditions under which an outcome happens.
- *Information*: find which unknown is worth measuring before choosing between scenarios.
- *Constants* and *Time and method* apply to all kinds.

Runs always use the saved model, not unsaved source changes. While something is unsaved, a started run is offered as a
link, and leaving the page asks first. If the model was changed elsewhere in the meantime, a notice says so.

## Runs

A run continues when you leave its page. The header shows runs in progress on every page. The *Runs*
page lists recent runs and can cancel or delete them. Tick two to four runs to compare them: variables
that all of them have are drawn together, with a table of final values. The address keeps the choice.

## Play

*Play* on a model page turns it into a game: decide, advance, see what happens, decide again. Dashed
lines mark your decisions, shaded times are active rules; *One turn back* undoes a turn; *Save as a run* keeps
the game with the other runs. *Dashboard* chooses the charts, numbers,
decisions and length of a turn. The address keeps that choice, so it can be shared.

*Save as a new dashboard* keeps the choice in the model, where everybody can select it at the top of the page;
the game goes on. The first saved dashboard is shown unless the address asks for another, as in
`/models/<id>/play?dashboard=<name>`; choices written in the address come before both. Examples are
saved as a copy.

## Stories

A story explains results to people who will never open a model. *New story*, or *Add to a story* on a finished
simulation or next to one of its charts and maps, starts one. Blocks are text, chart, numbers at the end of
the run, sliders, map and diagram. Move a block by dragging its handle or with the arrow keys on it;
a deleted block can be brought back with *Undo*. Nothing is stored until *Save* (`Ctrl+S`), and leaving with
changes asks first.

Text understands `**bold**`, `*italic*`, `# headings`, lists, `> quotes`, code and links to web and mail
addresses. HTML and tables are shown as they were typed.

A story shows the stored run with the model as it was then, also after the model changed. *Download as a web
page* gives one file that works without this server. A run or model that a story shows cannot be deleted
until it is removed from the story.

## Results

| Action | How |
|---|---|
| Play or pause | Round button, or `Space` |
| Move in time | Slider, arrow keys on the slider, or click in a time chart |
| Zoom a time chart | `Ctrl` + mouse wheel; double-click to reset |
| Zoom the diagram | Buttons, pinch, or `Ctrl` + mouse wheel |
| Hide a series | Press its legend entry |
| Read exact values | *Show table* on any chart |
| Download | *Download* in the header for data and the report (web page, and PDF or Word where the server can write them); the arrow on a chart for that chart |

**Maps** follow the playback. Their colours, circle areas and arrow widths have one scale for the whole run and
all scenarios, so any two moments can be compared. Point at a place or arrow, or move to a place with `Tab`,
to read its values; *Show table* lists all of them over time. **Shaded times** in charts are those in which a rule
was active, in the scenario that the diagram shows.

With several scenarios, each variable gets its own chart and colours stand for scenarios. With one,
colours stand for variables. *Explore variables* draws any variables; different units get separate
charts.

Sensitivity results show the median and the ranges that hold 50% and 90% of the runs, the
distribution of final values, and the rank correlation of each varied constant with the final value.
A variance analysis shows how much each constant causes alone and together with others.
Optimization results show the best constants, the convergence, and the model before and after.

**Loops and causes**, on a finished simulation, answers why. The first chart shows which feedback loops
drive the behaviour over time; the diagram marks the leading loop during playback. Below it, choose a
variable and a time range to see what changed it, and press a cause to continue upstream.

**Calibration** shows for each constant which values agree with the data. A warning appears when the
estimates cannot be trusted yet. **Policy search** shows the compromises; select one to see its values
and run it. **Tests** list what failed, with a button that shows the moment.

**Forecast check** has one chart for each cutoff. Circles are measurements that the model used, diamonds
those that it did not see. *Better than assuming no change* compares its error with that of repeating the
last measurement. Good 90% bands hold about nine of ten hidden points. With fewer than ten hidden points
there is no verdict.

**Discovery** gives the conditions as a sentence. *Coverage* is the share of the runs with the outcome that
meet the conditions; *density* is the share of runs under the conditions that have the outcome. Stricter
conditions raise density and lower coverage. If nothing was found, the page says why.

**Information** shows the best option with what is known now, how often each option would be best, and what
it would be worth to know everything or one constant. No study is worth more than that. A dashed line marks
the value of a constant at which another option becomes the best.

## Theme

The button in the header switches between system, light and dark.
