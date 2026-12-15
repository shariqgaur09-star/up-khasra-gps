import { setWorkerUrl } from 'maplibre-gl';
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?url';

// MapLibre resolves its worker relative to its own module at runtime, which breaks after
// bundling; emit the worker as an asset and register its URL once for every map.
setWorkerUrl(workerUrl);
