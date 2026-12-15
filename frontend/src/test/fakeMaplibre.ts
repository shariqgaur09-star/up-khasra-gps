/**
 * Test double for maplibre-gl (jsdom has no WebGL). Records calls and lets tests fire
 * map events such as `load` or a click on a layer.
 */
import { vi } from 'vitest';

type Handler = (e?: unknown) => void;

export class FakeMap {
  static instances: FakeMap[] = [];
  static failNext = false;

  options: Record<string, unknown>;
  handlers: { event: string; layer: string | null; fn: Handler }[] = [];
  sources = new Map<string, { setData: ReturnType<typeof vi.fn> }>();
  setFilter = vi.fn();
  fitBounds = vi.fn();
  setLayoutProperty = vi.fn();
  addControl = vi.fn();
  remove = vi.fn();
  zoom = 18;
  canvas = { style: { cursor: '' } };

  constructor(options: Record<string, unknown>) {
    if (FakeMap.failNext) {
      FakeMap.failNext = false;
      throw new Error('WebGL not supported');
    }
    this.options = options;
    FakeMap.instances.push(this);
  }

  on(event: string, layerOrFn: string | Handler, fn?: Handler) {
    if (typeof layerOrFn === 'string') this.handlers.push({ event, layer: layerOrFn, fn: fn as Handler });
    else this.handlers.push({ event, layer: null, fn: layerOrFn });
    return this;
  }

  fire(event: string, layer: string | null = null, payload?: unknown) {
    this.handlers.filter((h) => h.event === event && h.layer === layer).forEach((h) => {
      h.fn(payload);
    });
  }

  getSource(id: string) {
    if (!this.sources.has(id)) this.sources.set(id, { setData: vi.fn() });
    return this.sources.get(id);
  }

  getLayer() {
    return {};
  }

  getCanvas() {
    return this.canvas;
  }

  getZoom() {
    return this.zoom;
  }

  getBounds() {
    return { contains: () => true };
  }

  get style() {
    return this.options.style as { sources: Record<string, unknown>; layers: { id: string }[] };
  }
}

export class FakeMarker {
  static live = 0;
  private element: HTMLElement;

  constructor({ element }: { element: HTMLElement }) {
    this.element = element;
  }

  setLngLat() {
    return this;
  }

  addTo() {
    FakeMarker.live += 1;
    document.body.appendChild(this.element);
    return this;
  }

  remove() {
    FakeMarker.live -= 1;
    this.element.remove();
  }
}

class FakeNavigationControl {
  readonly kind = 'navigation';
}

export const maplibreMock = {
  Map: FakeMap,
  Marker: FakeMarker,
  NavigationControl: FakeNavigationControl,
  setWorkerUrl: vi.fn(),
};
