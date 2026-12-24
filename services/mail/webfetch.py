"""Small HTTPS requests that connect only to an address netguard allowed."""

from __future__ import annotations

import http.client
import ssl
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

from services.mail import netguard
from services.mail.netguard import CheckFailed

_TIMEOUT_S = 6.0
_MAX_BODY = 8 * 1024 * 1024


@dataclass(frozen=True)
class WebAnswer:
    """An HTTP answer, with cookies already picked out."""

    status: int
    url: str
    body: bytes
    location: str = ""
    cookies: dict[str, str] = field(default_factory=dict)
    certificate: str = ""


class _PinnedConnection(http.client.HTTPSConnection):
    """HTTPS to a checked address, with the certificate checked for the name."""

    def __init__(self, endpoint: netguard.Endpoint, context: ssl.SSLContext) -> None:
        super().__init__(endpoint.host, endpoint.port, timeout=_TIMEOUT_S, context=context)
        self._endpoint = endpoint
        self._tls_context = context
        self.certificate = ""

    def connect(self) -> None:
        raw = netguard.connect(self._endpoint)
        raw.settimeout(_TIMEOUT_S)
        try:
            self.sock = self._tls_context.wrap_socket(raw, server_hostname=self._endpoint.host)
        except ssl.SSLCertVerificationError as err:
            raw.close()
            raise netguard.certificate_problem(self._endpoint.host, err) from None
        except (ssl.SSLError, OSError):
            raw.close()
            raise CheckFailed("encryption", "The server does not speak HTTPS on this port", "Check the address and the port.") from None
        self.certificate = netguard.describe_certificate(self.sock)


def fetch(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    context: ssl.SSLContext | None = None,
    any_port: bool = False,
    redirects: int = 0,
    max_body: int = _MAX_BODY,
) -> WebAnswer:
    """One HTTPS request. Redirects are followed only on the same server."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise CheckFailed("name", "The address must start with https://", "Enter the full address, for example https://mail.example.com.")
    try:
        port = parts.port or 443
    except ValueError:
        raise CheckFailed("name", "The port in the address is not valid", "Check the address.") from None
    endpoint = netguard.resolve(parts.hostname, port, any_port=any_port)
    connection = _PinnedConnection(endpoint, context or netguard.verifying_context())
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    try:
        connection.request(method, path, body=body, headers={"User-Agent": "Jarvis-Mail", "Accept": "*/*", **(headers or {})})
        answer = connection.getresponse()
        data = answer.read(max_body + 1)
        cookies: dict[str, str] = {}
        for raw_cookie in answer.headers.get_all("Set-Cookie") or []:
            name, _, value = raw_cookie.split(";", 1)[0].partition("=")
            if name.strip():
                cookies[name.strip()] = value.strip()
        location = answer.headers.get("Location") or ""
        status = answer.status
    except TimeoutError:
        raise CheckFailed("reach", f"{endpoint.host} did not answer in time", "Try again in a moment.") from None
    except (http.client.HTTPException, OSError, UnicodeError):
        raise CheckFailed("reach", f"{endpoint.host} did not answer as a web server", "Check the address and the port.") from None
    finally:
        certificate = connection.certificate
        connection.close()
    if len(data) > max_body:
        raise CheckFailed("reach", "The answer of the server is too large", "Check the address.")
    if status in (301, 302, 303, 307, 308) and location and redirects > 0:
        target = urljoin(url, location)
        there = urlsplit(target)
        if there.scheme == "https" and there.hostname == parts.hostname and (there.port or 443) == port:
            return fetch(
                method, target, headers=headers, body=body, context=context, any_port=any_port, redirects=redirects - 1, max_body=max_body
            )
    return WebAnswer(status=status, url=url, body=data, location=location, cookies=cookies, certificate=certificate)
