import { createContext } from "react";
import type { Series } from "@/lib/api";
import { formatCompact } from "@/lib/format";
import { levelExtent, levelOf, locate, sample, strengthOf, type Extent, type FrameListener } from "@/lib/playback";

type Channel = { values: Series; extent: Extent };
type PipePart = { element: SVGPathElement; sign: 1 | -1 };

const PIXELS_PER_SECOND = 80;
/** Must match the dash pattern in edges.tsx, so that the offset can wrap without a jump. */
const DASH_PERIOD = 18;
const TEXT_INTERVAL = 0.08;

/**
 * Connects the playback clock to the diagram without React: node and edge components register
 * their DOM elements here and `frame` writes levels, dash offsets and numbers straight to them.
 */
export class DiagramAnimator {
  private reducedMotion = false;
  private times: readonly number[] = [];
  private channels = new Map<string, Channel>();
  private levels = new Map<string, HTMLElement>();
  private readouts = new Map<string, HTMLElement>();
  private pipes = new Map<string, Set<PipePart>>();
  private phases = new Map<string, number>();
  private lastTime = 0;
  private sinceText = Infinity;

  load(times: readonly number[], series: ReadonlyMap<string, Series>): void {
    this.times = times;
    this.channels = new Map([...series].map(([id, values]) => [id, { values, extent: levelExtent(values) }]));
    this.refresh();
  }

  setReducedMotion(reduced: boolean): void {
    this.reducedMotion = reduced;
  }

  registerLevel = (id: string, element: HTMLElement) => this.register(this.levels, id, element);
  registerReadout = (id: string, element: HTMLElement) => this.register(this.readouts, id, element);

  registerPipe(flow: string, element: SVGPathElement, sign: 1 | -1): () => void {
    const part = { element, sign };
    const parts = this.pipes.get(flow) ?? new Set<PipePart>();
    parts.add(part);
    this.pipes.set(flow, parts);
    this.refresh();
    return () => parts.delete(part);
  }

  frame: FrameListener = (time, elapsed) => {
    this.lastTime = time;
    if (this.times.length === 0) return;
    const at = locate(this.times, time);
    const valueOf = (channel: Channel) => sample(channel.values, at);

    for (const [id, element] of this.levels) {
      const channel = this.channels.get(id);
      const level = channel ? levelOf(valueOf(channel), channel.extent) : 0;
      element.style.transform = `translateY(${((1 - level) * 100).toFixed(2)}%)`;
    }
    for (const [id, parts] of this.pipes) {
      const channel = this.channels.get(id);
      const strength = channel ? strengthOf(valueOf(channel), channel.extent) : 0;
      if (!this.reducedMotion) {
        const phase = (this.phases.get(id) ?? 0) + strength * PIXELS_PER_SECOND * elapsed;
        this.phases.set(id, phase % DASH_PERIOD);
      }
      const phase = this.phases.get(id) ?? 0;
      const size = Math.abs(strength);
      for (const { element, sign } of parts) {
        element.style.strokeDashoffset = (-phase * sign).toFixed(2);
        element.style.strokeWidth = (size < 0.002 ? 0 : 1.5 + size * 6).toFixed(2);
      }
    }
    this.sinceText += elapsed;
    if (elapsed > 0 && this.sinceText < TEXT_INTERVAL) return;
    this.sinceText = 0;
    for (const [id, element] of this.readouts) {
      const channel = this.channels.get(id);
      element.textContent = channel ? formatCompact(valueOf(channel)) : "";
    }
  };

  private register(target: Map<string, HTMLElement>, id: string, element: HTMLElement): () => void {
    target.set(id, element);
    this.refresh();
    return () => {
      if (target.get(id) === element) target.delete(id);
    };
  }

  private refresh(): void {
    this.sinceText = Infinity;
    this.frame(this.lastTime, 0);
  }
}

export const AnimatorContext = createContext<DiagramAnimator | null>(null);
