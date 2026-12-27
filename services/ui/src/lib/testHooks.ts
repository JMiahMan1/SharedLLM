/**
 * Whether the stand-ins browser tests use (`window.__jarvis...`) exist: on the
 * development server only. A built app (served by `vite preview` or shipped)
 * never has them, so the bundler drops them from production bundles.
 */
export const TEST_HOOKS: boolean = import.meta.env.DEV;
