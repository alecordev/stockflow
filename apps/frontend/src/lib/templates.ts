import type { SourceFormat } from "./api";

/** Starting documents for a new model: a cooling cup, the smallest model with a feedback loop. */
export const TEMPLATES: Record<SourceFormat, string> = {
  yaml: `version: 1
name: cooling-cup
title: Cooling cup
description: A hot drink approaches room temperature.
tags: [physics]

time: {start: 0, stop: 60, step: 0.25, unit: minute, method: rk4}

constants:
  room_temperature: {value: 20, unit: celsius, range: [0, 40, 1]}
  cooling_time: {value: 15, unit: minute, range: [5, 60, 1]}

stocks:
  temperature: {initial: 90, outflows: [heat_loss], unit: celsius}

flows:
  heat_loss: {equation: (temperature - room_temperature) / cooling_time, unit: celsius/minute}

charts:
  - {title: Temperature, kind: line, y: [temperature]}
  - {title: Heat loss, kind: line, y: [heat_loss]}
`,
  toml: `version = 1
name = "cooling-cup"
title = "Cooling cup"
description = "A hot drink approaches room temperature."
tags = ["physics"]

[time]
start = 0
stop = 60
step = 0.25
unit = "minute"
method = "rk4"

[constants]
room_temperature = {value = 20, unit = "celsius", range = [0, 40, 1]}
cooling_time = {value = 15, unit = "minute", range = [5, 60, 1]}

[stocks]
temperature = {initial = 90, outflows = ["heat_loss"], unit = "celsius"}

[flows]
heat_loss = {equation = "(temperature - room_temperature) / cooling_time", unit = "celsius/minute"}

[[charts]]
title = "Temperature"
kind = "line"
y = ["temperature"]

[[charts]]
title = "Heat loss"
kind = "line"
y = ["heat_loss"]
`,
  json: `{
  "version": 1,
  "name": "cooling-cup",
  "title": "Cooling cup",
  "description": "A hot drink approaches room temperature.",
  "tags": ["physics"],
  "time": {"start": 0, "stop": 60, "step": 0.25, "unit": "minute", "method": "rk4"},
  "constants": {
    "room_temperature": {"value": 20, "unit": "celsius", "range": [0, 40, 1]},
    "cooling_time": {"value": 15, "unit": "minute", "range": [5, 60, 1]}
  },
  "stocks": {
    "temperature": {"initial": 90, "outflows": ["heat_loss"], "unit": "celsius"}
  },
  "flows": {
    "heat_loss": {
      "equation": "(temperature - room_temperature) / cooling_time",
      "unit": "celsius/minute"
    }
  },
  "charts": [
    {"title": "Temperature", "kind": "line", "y": ["temperature"]},
    {"title": "Heat loss", "kind": "line", "y": ["heat_loss"]}
  ]
}
`,
};
