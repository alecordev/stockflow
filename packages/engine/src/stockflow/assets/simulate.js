// The numerical methods are those of the Stockflow engine: test inputs, noise and discrete memory
// are constant within a step, and the adaptive methods take inner steps as accuracy requires.
const pi = Math.PI;

/** An error of arithmetic. IEEE numbers would continue with Infinity or NaN and could hide it. */
class Fault extends Error {}
const ZERO = "division by zero (zidz or xidz handle zero denominators)";
const LARGE = "the value grew too large";
const DOMAIN = "a function got a value outside its domain";
const fail = (reason) => {
  throw new Fault(reason);
};

const div = (a, b) => (b === 0 ? fail(ZERO) : a / b);
const finite = (x, from) =>
  Number.isFinite(x) || !Number.isFinite(from) ? x : fail(Number.isNaN(x) ? DOMAIN : LARGE);
const exp = (x) => finite(Math.exp(x), x);
const sqrt = (x) => (x < 0 ? fail(DOMAIN) : Math.sqrt(x));
const log = (x) => (x <= 0 ? fail(DOMAIN) : Math.log(x));
const log10 = (x) => (x <= 0 ? fail(DOMAIN) : Math.log10(x));
const asin = (x) => (x < -1 || x > 1 ? fail(DOMAIN) : Math.asin(x));
const acos = (x) => (x < -1 || x > 1 ? fail(DOMAIN) : Math.acos(x));
const whole = (x) => (Number.isFinite(x) ? x : fail(Number.isNaN(x) ? DOMAIN : LARGE));
const floor = (x) => Math.floor(whole(x));
const trunc = (x) => Math.trunc(whole(x));
function pow(a, b) {
  if (a === 1 || b === 0) return 1;
  if (a === 0 && b < 0) fail(DOMAIN);
  return finite(Math.pow(a, b), a + b);
}
/** The result has the sign of the divisor. */
function mod(a, b) {
  if (b === 0) fail(ZERO);
  const rest = a % b;
  return rest !== 0 && rest < 0 !== b < 0 ? rest + b : rest;
}
const quantum = (x, unit) => (unit > 0 ? unit * trunc(x / unit) : x);
const zidz = (a, b) => (Math.abs(b) > 1e-6 ? a / b : 0);
const xidz = (a, b, x) => (Math.abs(b) > 1e-6 ? a / b : x);
const pulse = (middle, step, start, width) =>
  start < middle && middle < start + Math.max(width, step) ? 1 : 0;
function pulse_train(middle, step, start, width, period, end) {
  if (!(start < middle && middle < end)) return 0;
  return period <= 0 || mod(middle - start, period) < Math.max(width, step) ? 1 : 0;
}
const ramp = (time, slope, start, end) => slope * Math.max(0, Math.min(time, end) - start);

/** Table function; holds its ends unless mode is "extrapolate". */
function interpolate(xs, ys, mode) {
  const last = xs.length - 1;
  return (x) => {
    if (last === 0) return ys[0];
    if (Number.isNaN(x)) return x;
    let low = 0;
    let high = last + 1; // the first place with a larger x
    while (low < high) {
      const middle = (low + high) >> 1;
      if (x < xs[middle]) high = middle;
      else low = middle + 1;
    }
    let i = low - 1;
    if (mode === "hold") return ys[Math.min(Math.max(i, 0), last)];
    if (mode !== "extrapolate") {
      if (i < 0) return ys[0];
      if (i >= last) return ys[last];
    }
    i = Math.min(Math.max(i, 0), last - 1);
    const width = xs[i + 1] - xs[i];
    return width ? ys[i] + ((ys[i + 1] - ys[i]) * (x - xs[i])) / width : ys[i];
  };
}

/** Random numbers (sfc32) that depend on the seed and the number of the source only. */
function source(seed, index, kind) {
  let mix = (seed ^ Math.imul(index + 1, 0x9e3779b9) ^ Math.floor(seed / 4294967296)) | 0;
  const word = () => {
    mix = (mix + 0x9e3779b9) | 0;
    let z = mix;
    z = Math.imul(z ^ (z >>> 16), 0x21f0aaad);
    z = Math.imul(z ^ (z >>> 15), 0x735a2d97);
    return z ^ (z >>> 15);
  };
  let [a, b, c, count] = [word(), word(), word(), 1];
  const bits = () => {
    const out = (((a + b) | 0) + count) | 0;
    count = (count + 1) | 0;
    a = b ^ (b >>> 9);
    b = (c + (c << 3)) | 0;
    c = (((c << 21) | (c >>> 11)) + out) | 0;
    return out >>> 0;
  };
  for (let i = 0; i < 12; i += 1) bits();
  const uniform = () => ((bits() >>> 5) * 67108864 + (bits() >>> 6)) / 9007199254740992;
  if (kind === "uniform") return uniform;
  return () => Math.sqrt(-2 * Math.log(1 - uniform())) * Math.cos(2 * Math.PI * uniform());
}

const [RTOL, ATOL, MAX_INNER] = [1e-6, 1e-9, 10000];

/** Largest error relative to the tolerance; values that are not finite are reported elsewhere. */
function distance(change, a, b) {
  let worst = 0;
  for (let i = 0; i < a.length; i += 1) {
    const ratio = Math.abs(change[i]) / (ATOL + RTOL * Math.max(Math.abs(a[i]), Math.abs(b[i])));
    if (Number.isFinite(ratio) && ratio > worst) worst = ratio;
  }
  return worst;
}

const floats = (count, size) => Array.from({ length: count }, () => new Float64Array(size));

/** Each method changes `y` in place from `t` to `t + dt`; `f(t, y, out)` writes the slopes. */
const METHODS = {
  euler(size) {
    const [k] = floats(1, size);
    return (f, t, y, dt) => {
      f(t, y, k);
      for (let i = 0; i < size; i += 1) y[i] += dt * k[i];
    };
  },
  heun(size) {
    const [k1, k2, point] = floats(3, size);
    return (f, t, y, dt) => {
      f(t, y, k1);
      for (let i = 0; i < size; i += 1) point[i] = y[i] + dt * k1[i];
      f(t + dt, point, k2);
      for (let i = 0; i < size; i += 1) y[i] += 0.5 * dt * (k1[i] + k2[i]);
    };
  },
  rk4(size) {
    const [k1, k2, k3, k4, point] = floats(5, size);
    return (f, t, y, dt) => {
      const half = 0.5 * dt;
      f(t, y, k1);
      for (let i = 0; i < size; i += 1) point[i] = y[i] + half * k1[i];
      f(t + half, point, k2);
      for (let i = 0; i < size; i += 1) point[i] = y[i] + half * k2[i];
      f(t + half, point, k3);
      for (let i = 0; i < size; i += 1) point[i] = y[i] + dt * k3[i];
      f(t + dt, point, k4);
      for (let i = 0; i < size; i += 1) {
        y[i] += (dt / 6) * (k1[i] + 2 * (k2[i] + k3[i]) + k4[i]);
      }
    };
  },
  /** Dormand and Prince: order 5 with error control. */
  rk45(size) {
    const C = [0, 1 / 5, 3 / 10, 4 / 5, 8 / 9, 1, 1];
    const A = [
      [],
      [1 / 5],
      [3 / 40, 9 / 40],
      [44 / 45, -56 / 15, 32 / 9],
      [19372 / 6561, -25360 / 2187, 64448 / 6561, -212 / 729],
      [9017 / 3168, -355 / 33, 46732 / 5247, 49 / 176, -5103 / 18656],
      [35 / 384, 0, 500 / 1113, 125 / 192, -2187 / 6784, 11 / 84],
    ];
    const E = [71 / 57600, 0, -71 / 16695, 71 / 1920, -17253 / 339200, 22 / 525, -1 / 40];
    const stages = floats(7, size);
    const [point, change] = floats(2, size);
    /** Stages after the first, the solution and its error. */
    const trial = (f, t, y, h) => {
      for (let s = 1; s < 7; s += 1) {
        for (let i = 0; i < size; i += 1) {
          let total = 0;
          for (let j = 0; j < s; j += 1) total += A[s][j] * stages[j][i];
          point[i] = y[i] + h * total;
        }
        f(t + C[s] * h, point, stages[s]);
      }
      for (let i = 0; i < size; i += 1) {
        let total = 0;
        for (let s = 0; s < 7; s += 1) total += E[s] * stages[s][i];
        change[i] = h * total;
      }
    };
    let limit = Infinity;
    return (f, t, y, dt) => {
      let done = 0;
      let failure = null; // of the last trial
      for (let turn = 0; turn < MAX_INNER; turn += 1) {
        const h = Math.min(limit, dt - done);
        if (h <= dt * 1e-12) {
          if (failure) throw failure; // the model fails here with any step
          break; // not the end of the step, which is found below
        }
        f(t + done, y, stages[0]); // accepted values: an error here is real
        try {
          trial(f, t + done, y, h);
          failure = null;
        } catch (error) {
          if (!(error instanceof Fault)) throw error;
          failure = error;
        }
        if (failure || !change.every(Number.isFinite) || !point.every(Number.isFinite)) {
          limit = h / 4;
          continue;
        }
        const error = distance(change, y, point); // `point` holds the fifth-order solution
        const grow = error > 0 ? Math.min(5, Math.max(0.2, 0.9 * error ** -0.2)) : 5;
        if (error <= 1) {
          done += h;
          y.set(point);
        }
        // A step cut short by the end of the model step says nothing about the limit.
        limit = error > 1 ? h * grow : Math.max(limit, h * grow);
        if (done >= dt * (1 - 1e-12)) return;
      }
      throw new Error(
        `rk45 needs more than 10,000 inner steps near time ${short(t + done)}: ` +
          "the model may be diverging, or stiff: then use the method stiff",
      );
    };
  },
  /** SDIRK4 of Hairer and Wanner: implicit, order 4, L-stable. Newton's method solves a stage. */
  stiff(size) {
    const GAMMA = 0.25;
    const A = [
      [1 / 4, 0, 0, 0, 0],
      [1 / 2, 1 / 4, 0, 0, 0],
      [17 / 50, -1 / 25, 1 / 4, 0, 0],
      [371 / 1360, -137 / 2720, 15 / 544, 1 / 4, 0],
      [25 / 24, -49 / 48, 125 / 16, -85 / 12, 1 / 4],
    ];
    const C = [1 / 4, 3 / 4, 11 / 20, 1 / 2, 1];
    const E = [25 / 24 - 59 / 48, -49 / 48 + 17 / 96, 125 / 16 - 225 / 32, 0, 1 / 4];
    const stages = floats(5, size);
    const [z, base, point, change, slope, moved] = floats(6, size);
    const jacobian = floats(size, size);
    const matrix = floats(size, size);
    let limit = Infinity;

    const linearize = (f, t, y) => {
      f(t, y, base);
      moved.set(y);
      for (let j = 0; j < size; j += 1) {
        moved[j] = y[j] + 1.5e-8 * Math.max(Math.abs(y[j]), 1e-5);
        const delta = moved[j] - y[j];
        f(t, moved, slope);
        moved[j] = y[j];
        for (let i = 0; i < size; i += 1) jacobian[i][j] = (slope[i] - base[i]) / delta;
      }
    };
    /** Rows are exchanged as references, so `matrix[k]` is always the pivot row. */
    const order = new Int32Array(size);
    const factorize = (h) => {
      for (let i = 0; i < size; i += 1) {
        for (let j = 0; j < size; j += 1) matrix[i][j] = -h * GAMMA * jacobian[i][j];
        matrix[i][i] += 1;
        order[i] = i;
      }
      for (let k = 0; k < size; k += 1) {
        let p = k;
        for (let i = k + 1; i < size; i += 1) {
          if (Math.abs(matrix[i][k]) > Math.abs(matrix[p][k])) p = i;
        }
        [matrix[k], matrix[p]] = [matrix[p], matrix[k]];
        [order[k], order[p]] = [order[p], order[k]];
        const pivot = matrix[k];
        if (pivot[k] === 0) pivot[k] = 1e-300;
        for (let i = k + 1; i < size; i += 1) {
          const row = matrix[i];
          if (row[k] === 0) continue;
          const factor = (row[k] /= pivot[k]);
          for (let j = k + 1; j < size; j += 1) row[j] -= factor * pivot[j];
        }
      }
    };
    const work = new Float64Array(size);
    const solve = (b) => {
      for (let i = 0; i < size; i += 1) {
        let total = b[order[i]];
        for (let j = 0; j < i; j += 1) total -= matrix[i][j] * work[j];
        work[i] = total;
      }
      for (let i = size - 1; i >= 0; i -= 1) {
        let total = work[i];
        for (let j = i + 1; j < size; j += 1) total -= matrix[i][j] * work[j];
        work[i] = total / matrix[i][i];
      }
      b.set(work);
    };
    /** Number of iterations, or -1 when they do not converge or leave the domain. */
    const newton = (f, t, y, h) => {
      for (let turn = 0; turn < 8; turn += 1) {
        for (let i = 0; i < size; i += 1) point[i] = base[i] + z[i];
        try {
          f(t, point, slope);
        } catch (error) {
          if (error instanceof Fault) return -1; // an error at a trial value is none of the model
          throw error;
        }
        for (let i = 0; i < size; i += 1) change[i] = h * GAMMA * slope[i] - z[i];
        solve(change);
        for (let i = 0; i < size; i += 1) {
          z[i] += change[i];
          point[i] = base[i] + z[i];
        }
        if (!change.every(Number.isFinite)) return -1;
        if (distance(change, y, point) < 1e-3) return turn;
      }
      return -1;
    };

    return (f, t, y, dt) => {
      let [done, fresh] = [0, false];
      for (let count = 0; count < MAX_INNER; count += 1) {
        const h = Math.min(limit, dt - done);
        if (h <= dt * 1e-12) break;
        const now = t + done;
        if (!fresh) linearize(f, now, y);
        fresh = true;
        factorize(h);
        let [slow, solved] = [false, true];
        for (let s = 0; s < 5 && solved; s += 1) {
          for (let i = 0; i < size; i += 1) {
            let total = 0;
            for (let j = 0; j < s; j += 1) total += A[s][j] * stages[j][i];
            base[i] = y[i] + h * total;
            z[i] = s ? h * GAMMA * stages[s - 1][i] : 0;
          }
          const turns = newton(f, now + C[s] * h, y, h);
          solved = turns >= 0;
          slow = slow || turns > 3;
          for (let i = 0; i < size; i += 1) stages[s][i] = z[i] / (h * GAMMA);
        }
        if (!solved) {
          [limit, fresh] = [h / 4, false];
          continue;
        }
        for (let i = 0; i < size; i += 1) {
          let total = 0;
          for (let s = 0; s < 5; s += 1) total += E[s] * stages[s][i];
          change[i] = h * total;
        }
        solve(change);
        const error = distance(change, y, point);
        const grow = error > 0 ? Math.min(5, Math.max(0.2, 0.9 * error ** -0.25)) : 5;
        if (error > 1) {
          limit = h * grow;
          continue;
        }
        done += h;
        y.set(point);
        limit = grow > 1.2 ? Math.max(limit, h * grow) : Math.min(limit, h);
        if (slow || grow < 1) [limit, fresh] = [h * grow, false];
        if (done >= dt * (1 - 1e-12)) return;
      }
      throw new Error(
        `stiff needs more than 10,000 inner steps near time ${short(t + done)}: ` +
          "the model may be diverging or change abruptly",
      );
    };
  },
};

/** Six significant digits, for messages. */
function short(value) {
  if (!Number.isFinite(value) || value === 0) return String(value);
  const power = Math.floor(Math.log10(Math.abs(Number(value.toPrecision(6)))));
  if (power >= -4 && power < 6) return String(Number(value.toPrecision(6)));
  const [digits, exponent] = value.toExponential(5).split("e");
  const size = exponent.slice(1).padStart(2, "0");
  return `${Number(digits)}e${exponent[0]}${size}`;
}

const SECONDS = { second: 1, minute: 60, hour: 3600, day: 86400, week: 604800 };
const MONTHS = { month: 1, quarter: 3, year: 12 };

/** ISO dates of model times. Months, quarters and years follow the calendar. */
function calendar(times, origin, unit) {
  if (!origin) return null;
  const [day, clock] = origin.split("T");
  const [year, month, first] = day.split("-").map(Number);
  const [hour = 0, minute = 0, second = 0] = (clock || "0").split(":").map(Number);
  const at = (y, m, d) => {
    const moment = new Date(0);
    moment.setUTCFullYear(y, m, d); // Date.UTC would read the year 20 as 1920
    return moment.getTime();
  };
  const rest = (hour * 3600 + minute * 60 + second) * 1000;
  const dayIn = (index) => {
    const [y, m] = [Math.floor(index / 12), mod(index, 12)];
    const length = new Date(at(y, m + 1, 0)).getUTCDate();
    return at(y, m, Math.min(first, length)) + rest;
  };
  const found = [];
  for (const time of times) {
    let moment;
    if (unit in SECONDS) moment = at(year, month - 1, first) + rest + time * SECONDS[unit] * 1000;
    else {
      const count = time * MONTHS[unit];
      const index = year * 12 + month - 1 + Math.floor(count);
      const start = dayIn(index);
      moment = start + (count - Math.floor(count)) * (dayIn(index + 1) - start);
    }
    const date = new Date(Math.round(moment / 1000) * 1000);
    if (Number.isNaN(date.getTime())) return null;
    const y = date.getUTCFullYear();
    if (y < 1 || y > 9999) return null; // the years that ISO dates of four digits can write
    const [full] = date.toISOString().split(".");
    if (full.endsWith("T00:00:00")) found.push(full.slice(0, 10));
    else found.push(full.endsWith(":00") ? full.slice(0, 16) : full);
  }
  return found;
}

/** Time settings of the model with some replaced; the same rules as in a model file. */
function schedule(given, options) {
  const time = { ...given };
  for (const [key, value] of Object.entries(options)) {
    if (value === undefined || value === null) continue;
    if (!["start", "stop", "step", "save_step", "method", "seed"].includes(key)) {
      throw new Error(`unknown option '${key}'`);
    }
    if (key === "method" ? !Object.hasOwn(METHODS, value) : !Number.isFinite(value)) {
      throw new Error(`option ${key}: '${value}' is not allowed`);
    }
    time[key] = value;
  }
  const { start, stop, step } = time;
  if (!(step > 0) || !(stop > start)) throw new Error("step must be positive, stop after start");
  const steps = Math.round((stop - start) / step);
  if (steps > 2000000) throw new Error("more than 2,000,000 steps: increase step");
  if (Math.abs(steps * step - (stop - start)) > 1e-6 * step * steps) {
    throw new Error("stop - start must be a multiple of step");
  }
  const ratio = (time.save_step ?? step) / step;
  const every = Math.round(ratio);
  if (every < 1 || Math.abs(ratio - every) > 1e-6 * ratio) {
    throw new Error("save_step must be a multiple of step");
  }
  if (!Number.isSafeInteger(time.seed) || time.seed < 0) {
    throw new Error("seed must be a whole number, zero or larger");
  }
  return { ...time, steps, every };
}

function run(model, structure, create, overrides, options) {
  const { start, stop, step: dt, steps, every, method, seed } = schedule(
    { ...model.time, seed: model.seed },
    options,
  );
  const constants = Float64Array.from(model.constants, (item) => item.value);
  const places = new Map(model.constants.map((item, index) => [item.id, index]));
  for (const [id, value] of Object.entries(overrides)) {
    if (!places.has(id)) throw new Error(`'${id}' is not a constant of this model`);
    if (!Number.isFinite(value)) throw new Error(`${id} must be a finite number`);
    constants[places.get(id)] = value;
  }
  const { floors, shocked } = structure;
  const sources = structure.noise.map((kind, index) => source(seed, index, kind));
  const noise = sources.map((draw) => draw());
  const variables = model.variables;
  const times = [];
  const table = variables.map(() => []);
  const program = create(constants, noise, start, stop, dt);
  let now = start;
  try {
    const { state, first, delays } = program.begin();
    const y = Float64Array.from(state);
    const held = Float64Array.from([...noise, ...first]);
    const lags = delays.map((delay) => {
      if (delay === null) return 0;
      if (!(delay >= 0 && delay < Infinity)) {
        throw new Error("a delay_fixed time must be zero or positive");
      }
      const [low, part] = [Math.floor(delay / dt), (delay / dt) % 1];
      // Halves go to the even number, as in the engine.
      return Math.max(1, part === 0.5 ? low + (low % 2) : Math.round(delay / dt));
    });
    const history = lags.map((lag) => (lag > 0 ? new Float64Array(steps) : null));
    const row = new Float64Array(variables.length);
    const inputs = new Float64Array(first.length);
    const shocks = new Float64Array(shocked.length);
    const watch = first.length > 0 || shocked.length > 0;
    const advance = y.length ? METHODS[method](y.length) : () => {};
    const root = Math.sqrt(dt);
    let middle = start;
    const slopes = (t, values, out) => program.rates(t, middle, values, held, out);
    for (let n = 0; n <= steps; n += 1) {
      now = start + n * dt;
      middle = now + 0.5 * dt; // inputs that jump are constant within a step
      const save = n % every === 0;
      if (save || watch) program.observe(now, middle, y, held, row, inputs, shocks);
      if (save) {
        times.push(now);
        for (let i = 0; i < row.length; i += 1) table[i].push(row[i]);
      }
      if (n === steps) break;
      advance(slopes, now, y, dt);
      for (let i = 0; i < shocked.length; i += 1) y[shocked[i]] += root * shocks[i];
      for (const i of floors) y[i] = Math.max(y[i], 0);
      for (let i = 0; i < sources.length; i += 1) held[i] = sources[i]();
      for (let i = 0; i < lags.length; i += 1) {
        const [lag, place] = [lags[i], sources.length + i];
        if (lag === 0) held[place] = inputs[i];
        else {
          history[i][n] = inputs[i];
          held[place] = n + 1 >= lag ? history[i][n + 1 - lag] : first[i];
        }
      }
    }
  } catch (error) {
    if (!(error instanceof Fault)) throw error;
    const owner = program.owner();
    const where = owner && !owner.startsWith("#") ? `'${owner}'` : "a delay or smooth function";
    throw new Error(`cannot compute ${where} at time ${short(now)}: ${error.message}`);
  }
  for (let n = 0; n < times.length; n += 1) {
    const column = table.findIndex((values) => !Number.isFinite(values[n]));
    if (column >= 0) {
      throw new Error(
        `'${variables[column].id}' is no longer a finite number at time ${short(times[n])}. ` +
          "Check the equations or use a smaller step",
      );
    }
  }
  const series = Object.create(null); // any name may be an id, also __proto__
  variables.forEach((item, index) => {
    series[item.id] = table[index];
  });
  return { time: times, dates: calendar(times, model.time.origin, model.time.calendar), series };
}
