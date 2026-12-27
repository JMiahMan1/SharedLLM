/**
 * Whether the stand-ins browser tests use (`window.__jarvis...`) exist: on the
 * development server, and in a build made for the tests (`VITE_TEST_HOOKS=1
 * vite build`). A build that is shipped has neither, so the bundler drops them.
 */
export const TEST_HOOKS: boolean = import.meta.env.DEV || import.meta.env.VITE_TEST_HOOKS === '1';
