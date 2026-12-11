/**
 * A tiny MapLibre stand-in for the happy-dom test suite.
 *
 * MapLibre needs WebGL and a real layout engine, neither of which happy-dom
 * has. This fake keeps the event and DOM surface the Wander maps use: the
 * container, a canvas, markers, popups, zoom controls, GeoJSON sources and
 * style swaps. Production always loads the real library.
 */
type Handler = (event?: unknown) => void;

class Evented {
  protected handlers = new globalThis.Map<string, Set<Handler>>();

  on(event: string, handler: Handler): this {
    const set = this.handlers.get(event) ?? new Set<Handler>();
    set.add(handler);
    this.handlers.set(event, set);
    return this;
  }

  once(event: string, handler: Handler): this {
    const wrapper = (payload?: unknown) => {
      this.off(event, wrapper);
      handler(payload);
    };
    return this.on(event, wrapper);
  }

  off(event: string, handler?: Handler): this {
    if (!handler) {
      this.handlers.delete(event);
      return this;
    }
    this.handlers.get(event)?.delete(handler);
    return this;
  }

  protected fire(event: string, payload?: unknown): this {
    this.handlers.get(event)?.forEach((handler) => handler(payload));
    return this;
  }
}

export class Point {
  x: number;
  y: number;

  constructor(x: number, y: number) {
    this.x = x;
    this.y = y;
  }
}

export class Map extends Evented {
  container: HTMLElement;
  style: unknown;
  center = { lng: 0, lat: 0 };
  zoom = 0;
  canvas: HTMLCanvasElement;
  canvasContainer: HTMLElement;
  markerHost: HTMLElement;
  sources = new globalThis.Map<string, Record<string, unknown>>();
  layers = new globalThis.Map<string, Record<string, unknown>>();
  controls: HTMLElement[] = [];
  removed = false;

  constructor(options: {
    container: HTMLElement | string;
    style?: unknown;
    center?: [number, number];
    zoom?: number;
    interactive?: boolean;
  }) {
    super();
    const container = typeof options.container === 'string'
      ? document.getElementById(options.container)
      : options.container;
    if (!container) throw new Error('Map container not found');
    this.container = container;
    this.container.classList.add('maplibregl-map');
    this.style = options.style;
    if (options.center) this.center = { lng: options.center[0], lat: options.center[1] };
    this.zoom = options.zoom ?? 0;

    this.canvasContainer = document.createElement('div');
    this.canvasContainer.className = 'maplibregl-canvas-container';
    this.canvas = document.createElement('canvas');
    this.canvas.className = 'maplibregl-canvas';
    this.canvasContainer.appendChild(this.canvas);
    this.container.appendChild(this.canvasContainer);

    this.markerHost = document.createElement('div');
    this.markerHost.className = 'maplibregl-marker-container';
    this.container.appendChild(this.markerHost);

    window.setTimeout(() => this.fire('load'), 0);
  }

  addControl(control: { onAdd?: (map: Map) => HTMLElement }, position = 'top-right'): this {
    const element = control.onAdd?.(this);
    if (element) {
      element.classList.add(`maplibregl-ctrl-${position}`);
      this.container.appendChild(element);
      this.controls.push(element);
    }
    return this;
  }

  getContainer(): HTMLElement {
    return this.container;
  }

  getCanvas(): HTMLCanvasElement {
    return this.canvas;
  }

  getCanvasContainer(): HTMLElement {
    return this.canvasContainer;
  }

  getZoom(): number {
    return this.zoom;
  }

  getCenter(): { lng: number; lat: number } {
    return { ...this.center };
  }

  project(lngLat: [number, number] | { lng: number; lat: number }): Point {
    const [lng, lat] = Array.isArray(lngLat) ? lngLat : [lngLat.lng, lngLat.lat];
    const scale = 256 * 2 ** this.zoom;
    return new Point(((lng + 180) / 360) * scale, ((90 - lat) / 180) * scale);
  }

  unproject(point: Point): { lng: number; lat: number } {
    const scale = 256 * 2 ** this.zoom;
    return {
      lng: (point.x / scale) * 360 - 180,
      lat: 90 - (point.y / scale) * 180,
    };
  }

  jumpTo(options: { center?: [number, number]; zoom?: number }): this {
    if (options.center) this.center = { lng: options.center[0], lat: options.center[1] };
    if (options.zoom != null) this.zoom = options.zoom;
    this.fire('moveend');
    this.fire('zoomend');
    return this;
  }

  flyTo(options: { center?: [number, number]; zoom?: number }): this {
    return this.jumpTo(options);
  }

  fitBounds(
    bounds: [[number, number], [number, number]],
    options: { padding?: number; maxZoom?: number } = {},
  ): this {
    const [[west, south], [east, north]] = bounds;
    this.center = { lng: (west + east) / 2, lat: (south + north) / 2 };
    const span = Math.max(Math.abs(east - west), Math.abs(north - south), 0.001);
    const fit = Math.floor(Math.log2(360 / span));
    this.zoom = Math.max(2, Math.min(options.maxZoom ?? 16, fit));
    this.fire('moveend');
    this.fire('zoomend');
    return this;
  }

  zoomIn(): this {
    this.zoom = Math.min(22, this.zoom + 1);
    this.fire('zoomend');
    return this;
  }

  zoomOut(): this {
    this.zoom = Math.max(0, this.zoom - 1);
    this.fire('zoomend');
    return this;
  }

  setStyle(style: unknown): this {
    this.style = style;
    // MapLibre starts a fresh style: custom sources and layers are gone until
    // the app adds them back on style.load, which the real library also does.
    this.sources.clear();
    this.layers.clear();
    window.setTimeout(() => {
      this.fire('style.load');
      this.fire('styledata');
    }, 0);
    return this;
  }

  getStyle(): unknown {
    return this.style;
  }

  isStyleLoaded(): boolean {
    return true;
  }

  loaded(): boolean {
    return true;
  }

  addSource(id: string, source: Record<string, unknown>): this {
    this.sources.set(id, { ...source, setData: () => undefined });
    return this;
  }

  getSource(id: string): Record<string, unknown> | undefined {
    return this.sources.get(id);
  }

  addLayer(layer: Record<string, unknown> & { id: string }): this {
    this.layers.set(layer.id, layer);
    return this;
  }

  getLayer(id: string): Record<string, unknown> | undefined {
    return this.layers.get(id);
  }

  removeLayer(id: string): this {
    this.layers.delete(id);
    return this;
  }

  removeSource(id: string): this {
    this.sources.delete(id);
    return this;
  }

  resize(): this {
    return this;
  }

  remove(): void {
    this.removed = true;
    this.handlers.clear();
    this.container.classList.remove('maplibregl-map');
    this.container.innerHTML = '';
  }
}

export class Marker {
  element: HTMLElement;
  options: { anchor?: string; offset?: [number, number] };
  lngLat: [number, number] = [0, 0];
  map?: Map;

  constructor(options: { element?: HTMLElement; anchor?: string; offset?: [number, number] } = {}) {
    this.options = options;
    this.element = options.element ?? document.createElement('div');
    this.element.classList.add('maplibregl-marker');
  }

  setLngLat(lngLat: [number, number]): this {
    this.lngLat = lngLat;
    this.position();
    return this;
  }

  addTo(map: Map): this {
    this.map = map;
    map.markerHost.appendChild(this.element);
    this.position();
    return this;
  }

  remove(): this {
    this.element.remove();
    this.map = undefined;
    return this;
  }

  getElement(): HTMLElement {
    return this.element;
  }

  private position(): void {
    if (!this.map) return;
    const point = this.map.project(this.lngLat);
    const anchor = this.options.anchor ?? 'center';
    const offset = this.options.offset ?? [0, 0];
    const translateX = anchor.includes('right') ? '-100%' : anchor.includes('left') ? '0' : '-50%';
    const translateY = anchor.includes('bottom') ? '-100%' : anchor.includes('top') ? '0' : '-50%';
    this.element.style.position = 'absolute';
    this.element.style.left = `${point.x + offset[0]}px`;
    this.element.style.top = `${point.y + offset[1]}px`;
    this.element.style.transform = `translate(${translateX}, ${translateY})`;
  }
}

export class Popup extends Evented {
  element: HTMLElement;
  content: HTMLElement;
  options: Record<string, unknown>;
  lngLat: [number, number] = [0, 0];
  map?: Map;
  open = false;

  constructor(options: Record<string, unknown> = {}) {
    super();
    this.options = options;
    this.element = document.createElement('div');
    this.element.className = 'maplibregl-popup';
    this.element.style.display = 'none';
    const tip = document.createElement('div');
    tip.className = 'maplibregl-popup-tip';
    this.content = document.createElement('div');
    this.content.className = 'maplibregl-popup-content';
    this.element.append(tip, this.content);
  }

  setHTML(html: string): this {
    this.content.innerHTML = html;
    return this;
  }

  setLngLat(lngLat: [number, number]): this {
    this.lngLat = lngLat;
    return this;
  }

  addTo(map: Map): this {
    this.map = map;
    if (!this.element.isConnected) map.container.appendChild(this.element);
    this.element.style.display = 'block';
    this.open = true;
    return this;
  }

  remove(): this {
    this.element.remove();
    this.map = undefined;
    if (this.open) {
      this.open = false;
      this.fire('close');
    }
    return this;
  }

  isOpen(): boolean {
    return this.open;
  }

  getElement(): HTMLElement {
    return this.element;
  }

  getLngLat(): { lng: number; lat: number } {
    return { lng: this.lngLat[0], lat: this.lngLat[1] };
  }
}

function controlButton(className: string, label: string, onClick: () => void): HTMLButtonElement {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = className;
  button.setAttribute('aria-label', label);
  button.title = label;
  button.addEventListener('click', onClick);
  return button;
}

export class NavigationControl {
  options: { showCompass?: boolean; showZoom?: boolean };

  constructor(options: { showCompass?: boolean; showZoom?: boolean } = {}) {
    this.options = options;
  }

  onAdd(map: Map): HTMLElement {
    const element = document.createElement('div');
    element.className = 'maplibregl-ctrl maplibregl-ctrl-group';
    if (this.options.showZoom !== false) {
      element.appendChild(controlButton('maplibregl-ctrl-zoom-in', 'Zoom in', () => map.zoomIn()));
      element.appendChild(controlButton('maplibregl-ctrl-zoom-out', 'Zoom out', () => map.zoomOut()));
    }
    if (this.options.showCompass) {
      element.appendChild(controlButton('maplibregl-ctrl-compass', 'Reset bearing to north', () => undefined));
    }
    return element;
  }

  onRemove(): void {
    // Nothing global to release in the stand-in.
  }
}

export function setWorkerUrl(url: string): void {
  // The test map never starts a worker; accept and ignore the bundled URL.
  void url;
}

export function addProtocol(name: string, load: unknown): void {
  // PMTiles is never fetched in happy-dom; the style object is enough.
  void name;
  void load;
}

export function removeProtocol(name: string): void {
  // Symmetry with addProtocol for callers that clean up.
  void name;
}
