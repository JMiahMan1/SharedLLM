import { screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { Route, Routes, useLocation } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import OAuthAuthorize from '../pages/OAuthAuthorize';
import { redirectBrowser } from '../lib/browserRedirect';
import { renderWithProviders } from '../test/render';
import { server } from '../test/setup';

// The page's final act is a cross-origin navigation the router cannot do;
// watching the hand-off here keeps the test from leaving jsdom.
vi.mock('../lib/browserRedirect', () => ({ redirectBrowser: vi.fn() }));

const REQUEST =
  '/oauth/authorize?client_id=homehub' +
  '&redirect_uri=http%3A%2F%2Fhomehub.example.test%3A8123%2Fauth%2Fsso%2Fcallback' +
  '&state=inner-state-1' +
  '&code_challenge=' + 'c'.repeat(43) +
  '&code_challenge_method=S256' +
  '&response_type=code';

/** Stands in for the login page: shows where the sign-in redirect landed. */
const LoginStub = () => {
  const location = useLocation();
  return <div data-testid="login-stub">{`${location.pathname}${location.search}`}</div>;
};

const renderPage = (route: string) =>
  renderWithProviders(
    <Routes>
      <Route path="/oauth/authorize" element={<OAuthAuthorize />} />
      <Route path="/login" element={<LoginStub />} />
    </Routes>,
    { route },
  );

beforeEach(() => {
  vi.mocked(redirectBrowser).mockClear();
  window.localStorage.clear();
});

describe('the unified sign-in page (/oauth/authorize)', () => {
  it('sends a browser that is not signed in to the login, carrying the whole request', async () => {
    renderPage(REQUEST);

    const stub = await screen.findByTestId('login-stub');
    const expectedNext = encodeURIComponent(`/oauth/authorize${REQUEST.slice('/oauth/authorize'.length)}`);
    expect(stub.textContent).toBe(`/login?next=${expectedNext}`);
  });

  it('trades the session for a code and hands the browser to the client', async () => {
    window.localStorage.setItem('jarvis_api_key', 'test-token');
    let sent: Record<string, unknown> | null = null;
    server.use(
      http.post('*/api/oauth/authorize', async ({ request }) => {
        sent = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({
          code: 'code-1',
          state: 'inner-state-1',
          redirect_uri: 'http://homehub.example.test:8123/auth/sso/callback',
          expires_in: 60,
        });
      }),
    );
    renderPage(REQUEST);

    await waitFor(() => expect(redirectBrowser).toHaveBeenCalled());
    const url = new URL(vi.mocked(redirectBrowser).mock.calls[0][0]);
    expect(url.origin + url.pathname).toBe('http://homehub.example.test:8123/auth/sso/callback');
    expect(url.searchParams.get('code')).toBe('code-1');
    expect(url.searchParams.get('state')).toBe('inner-state-1');
    // The request carried the browser's own session parameters, in S256.
    expect(sent).toMatchObject({
      client_id: 'homehub',
      redirect_uri: 'http://homehub.example.test:8123/auth/sso/callback',
      state: 'inner-state-1',
      code_challenge_method: 'S256',
    });
  });

  it('shows Identity\'s reason when the client is not registered', async () => {
    window.localStorage.setItem('jarvis_api_key', 'test-token');
    server.use(
      http.post('*/api/oauth/authorize', () =>
        HttpResponse.json({ detail: "Unknown client_id 'nope'. Register it (see docs/UNIFIED_LOGIN.md)." }, { status: 404 }),
      ),
    );
    renderPage(REQUEST.replace('client_id=homehub', 'client_id=nope'));

    const error = await screen.findByTestId('oauth-authorize-error');
    expect(error.textContent).toMatch(/Unknown client_id 'nope'/);
    expect(redirectBrowser).not.toHaveBeenCalled();
  });

  it('refuses a request that is missing its parameters', async () => {
    window.localStorage.setItem('jarvis_api_key', 'test-token');
    renderPage('/oauth/authorize?client_id=homehub&redirect_uri=http%3A%2F%2Fhomehub.example.test%3A8123%2Fauth%2Fsso%2Fcallback');

    const error = await screen.findByTestId('oauth-authorize-error');
    expect(error.textContent).toMatch(/missing required parameters/i);
    expect(redirectBrowser).not.toHaveBeenCalled();
  });

  // The browser only ever goes where the SERVER says: the query's redirect_uri
  // is a request parameter an attacker controls, so it is never a fallback.
  it('refuses to redirect when Identity does not say where to send the browser', async () => {
    window.localStorage.setItem('jarvis_api_key', 'test-token');
    server.use(
      http.post('*/api/oauth/authorize', () =>
        HttpResponse.json({ code: 'code-1', state: 'inner-state-1', expires_in: 60 }),
      ),
    );
    renderPage(REQUEST);

    const error = await screen.findByTestId('oauth-authorize-error');
    expect(error.textContent).toMatch(/did not say where to send you back/i);
    expect(redirectBrowser).not.toHaveBeenCalled();
  });

  it('refuses a redirect address this browser cannot use', async () => {
    window.localStorage.setItem('jarvis_api_key', 'test-token');
    server.use(
      http.post('*/api/oauth/authorize', () =>
        HttpResponse.json({ code: 'code-1', state: 'inner-state-1', redirect_uri: 'not a url', expires_in: 60 }),
      ),
    );
    renderPage(REQUEST);

    const error = await screen.findByTestId('oauth-authorize-error');
    expect(error.textContent).toMatch(/cannot use/i);
    expect(redirectBrowser).not.toHaveBeenCalled();
  });

  it('forwards OIDC response_type, scope and nonce unchanged', async () => {
    window.localStorage.setItem('jarvis_api_key', 'test-token');
    let sent: Record<string, unknown> | null = null;
    server.use(
      http.post('*/api/oauth/authorize', async ({ request }) => {
        sent = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({
          code: 'code-oidc',
          state: 'inner-state-1',
          redirect_uri: 'http://homehub.example.test:8123/auth/sso/callback',
          expires_in: 60,
        });
      }),
    );
    const oidcRequest = `${REQUEST}&scope=openid+profile+email&nonce=nonce-1`;
    renderPage(oidcRequest);

    await waitFor(() => expect(redirectBrowser).toHaveBeenCalled());
    expect(sent).toMatchObject({
      client_id: 'homehub',
      redirect_uri: 'http://homehub.example.test:8123/auth/sso/callback',
      state: 'inner-state-1',
      response_type: 'code',
      scope: 'openid profile email',
      nonce: 'nonce-1',
      code_challenge: 'c'.repeat(43),
      code_challenge_method: 'S256',
    });
  });

  it('lets a confidential client authorize without PKCE in the request', async () => {
    window.localStorage.setItem('jarvis_api_key', 'test-token');
    let sent: Record<string, unknown> | null = null;
    server.use(
      http.post('*/api/oauth/authorize', async ({ request }) => {
        sent = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({
          code: 'code-confidential',
          state: 'inner-state-2',
          redirect_uri: 'https://mail.example.test/oauth2/callback',
          expires_in: 60,
        });
      }),
    );
    const confidentialRequest =
      '/oauth/authorize?client_id=mailcow' +
      '&redirect_uri=https%3A%2F%2Fmail.example.test%2Foauth2%2Fcallback' +
      '&state=inner-state-2&response_type=code&scope=openid+profile+email&nonce=nonce-2';
    renderPage(confidentialRequest);

    await waitFor(() => expect(redirectBrowser).toHaveBeenCalled());
    const url = new URL(vi.mocked(redirectBrowser).mock.calls[0][0]);
    expect(url.searchParams.get('code')).toBe('code-confidential');
    expect(url.searchParams.get('state')).toBe('inner-state-2');
    expect(sent).toMatchObject({
      client_id: 'mailcow',
      redirect_uri: 'https://mail.example.test/oauth2/callback',
      state: 'inner-state-2',
      response_type: 'code',
      scope: 'openid profile email',
      nonce: 'nonce-2',
    });
    expect(sent).not.toHaveProperty('code_challenge');
  });

  it('refuses an unsupported response_type before calling Identity', async () => {
    window.localStorage.setItem('jarvis_api_key', 'test-token');
    let called = false;
    server.use(
      http.post('*/api/oauth/authorize', () => {
        called = true;
        return HttpResponse.json({ detail: 'unexpected call' }, { status: 500 });
      }),
    );
    renderPage(REQUEST.replace('response_type=code', 'response_type=token'));

    const error = await screen.findByTestId('oauth-authorize-error');
    expect(error.textContent).toMatch(/response_type=code/i);
    expect(called).toBe(false);
    expect(redirectBrowser).not.toHaveBeenCalled();
  });

  it('shows Identity\'s error when a public client omits PKCE', async () => {
    window.localStorage.setItem('jarvis_api_key', 'test-token');
    server.use(
      http.post('*/api/oauth/authorize', () =>
        HttpResponse.json(
          { detail: 'code_challenge is required for this client (PKCE S256)' },
          { status: 400 },
        ),
      ),
    );
    renderPage(
      '/oauth/authorize?client_id=homehub' +
        '&redirect_uri=http%3A%2F%2Fhomehub.example.test%3A8123%2Fauth%2Fsso%2Fcallback' +
        '&state=inner-state-1&response_type=code',
    );

    const error = await screen.findByTestId('oauth-authorize-error');
    expect(error.textContent).toMatch(/code_challenge is required/i);
    expect(redirectBrowser).not.toHaveBeenCalled();
  });

  it('refuses a redirect on a protocol a browser will not follow', async () => {
    window.localStorage.setItem('jarvis_api_key', 'test-token');
    server.use(
      http.post('*/api/oauth/authorize', () =>
        HttpResponse.json({
          code: 'code-1',
          state: 'inner-state-1',
          redirect_uri: 'javascript:alert(1)',
          expires_in: 60,
        }),
      ),
    );
    renderPage(REQUEST);

    const error = await screen.findByTestId('oauth-authorize-error');
    expect(error.textContent).toMatch(/will not follow/i);
    expect(redirectBrowser).not.toHaveBeenCalled();
  });
});
