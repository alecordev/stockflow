# Calibration and forecast checks

A model with enough constants can fit almost any past. A forecast check asks the harder question: **if it had
only known the early measurements, would it have predicted the later ones?**

```yaml
calibration:
  weekly_counts:
    observations: [{variable: weekly_cases, data: reported, error: lognormal}]
    parameters:
      infection_probability: {min: 0.01, max: 0.05}
forecasts:
  next_weeks: {calibration: weekly_counts, cutoffs: [2024-10-07, 2024-10-14], horizon: 14}
```

For each cutoff the model is calibrated on the data up to it, simulated for the next 14 days, and compared
with what was measured then.

```sh
uv run stockflow forecast examples/outbreak-response.yaml
```

## Read the result

| Score | Meaning |
|---|---|
| rmse | Typical error, in the unit of the variable |
| skill | Better than repeating the last measurement? 1 is perfect, 0 no better, negative worse |
| share in the 50% and 90% band | Should be near 50% and 90%. Far fewer: the model is too sure of itself |

Read the warnings above the scores: they say when a check is easier than a real forecast, for example because an input
contains values that nobody could have known.

The example gives a skill of 0.89 with all points inside the 90% band, but that rests on **four points**. The
interface gives no verdict below ten hidden points; neighbouring points are not independent either, so even
ten say less than they seem to. Use several cutoffs and as many measurements as you have.

The data of the example are synthetic and come from the model itself. A real model will do worse.
