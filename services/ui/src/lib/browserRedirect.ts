/**
 * Cross-origin navigation, in one place.
 *
 * The unified login's /oauth/authorize page finishes by sending the browser to
 * the client's redirect URI — an address on another origin, which the router
 * cannot navigate to. Keeping the one `window.location` write here lets tests
 * watch the hand-off without a real browser navigating away.
 */
export const redirectBrowser = (url: string): void => {
  window.location.replace(url);
};
