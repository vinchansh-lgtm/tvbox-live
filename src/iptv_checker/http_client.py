from __future__ import annotations

import asyncio
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Optional

try:
    import httpx  # type: ignore
except ImportError:  # pragma: no cover - fallback when httpx is not installed locally
    httpx = None


@dataclass
class HttpSample:
    """Result of fetching a bounded prefix of an HTTP response."""

    status_code: int
    final_url: str
    content_type: str
    body: bytes
    ttfb_ms: float
    total_ms: float = 0.0


class AsyncHttpClient:
    """Async HTTP client using httpx when available, with stdlib urllib fallback."""

    def __init__(
        self,
        *,
        user_agent: str = "okhttp/4.12.0",
        connect_timeout: float = 5.0,
        read_timeout: float = 6.0,
        max_connections: int = 80,
    ) -> None:
        self.user_agent = user_agent
        self.connect_timeout = connect_timeout
        self.read_timeout = read_timeout
        self.max_connections = max_connections
        self._client: Optional[object] = None
        self._executor: Optional[ThreadPoolExecutor] = None

    async def __aenter__(self) -> AsyncHttpClient:
        if httpx is not None:
            timeout = httpx.Timeout(
                connect=self.connect_timeout,
                read=self.read_timeout,
                write=self.connect_timeout,
                pool=self.connect_timeout,
            )
            limits = httpx.Limits(
                max_connections=self.max_connections,
                max_keepalive_connections=min(30, self.max_connections),
            )
            self._client = httpx.AsyncClient(
                timeout=timeout,
                limits=limits,
                follow_redirects=True,
                max_redirects=5,
                headers={"User-Agent": self.user_agent},
                verify=False,
            )
        else:
            self._executor = ThreadPoolExecutor(max_workers=max(16, self.max_connections))
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._client is not None:
            await self._client.aclose()  # type: ignore[attr-defined]
            self._client = None
        if self._executor is not None:
            self._executor.shutdown(wait=False)
            self._executor = None

    async def fetch_text(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
        max_bytes: int = 8 * 1024 * 1024,
    ) -> str:
        sample = await self.fetch_sample(
            url,
            max_bytes=max_bytes,
            headers=headers,
            timeout=timeout,
        )
        if sample.status_code < 200 or sample.status_code >= 300:
            raise RuntimeError(f"HTTP {sample.status_code}")
        return sample.body.decode("utf-8", errors="replace")

    async def fetch_sample(
        self,
        url: str,
        *,
        max_bytes: int = 16384,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> HttpSample:
        if self._client is not None and httpx is not None:
            return await self._fetch_sample_httpx(
                url,
                max_bytes=max_bytes,
                headers=headers,
                timeout=timeout,
            )
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            self._executor,
            self._fetch_sample_urllib,
            url,
            max_bytes,
            headers,
            timeout or self.read_timeout,
        )

    async def _fetch_sample_httpx(
        self,
        url: str,
        *,
        max_bytes: int,
        headers: dict[str, str] | None,
        timeout: float | None,
    ) -> HttpSample:
        req_headers = {"User-Agent": self.user_agent}
        if headers:
            req_headers.update(headers)
        req_timeout = (
            httpx.Timeout(connect=self.connect_timeout, read=timeout, write=self.connect_timeout, pool=self.connect_timeout)
            if timeout is not None
            else None
        )
        start = time.perf_counter()
        chunks: list[bytes] = []
        total = 0
        async with self._client.stream(  # type: ignore[attr-defined]
            "GET",
            url,
            headers=req_headers,
            timeout=req_timeout,
        ) as resp:
            ttfb_ms = (time.perf_counter() - start) * 1000.0
            content_type = resp.headers.get("content-type", "")
            status_code = resp.status_code
            final_url = str(resp.url)
            if 200 <= status_code < 300:
                async for chunk in resp.aiter_bytes():
                    if not chunk:
                        continue
                    remaining = max_bytes - total
                    if remaining <= 0:
                        break
                    chunks.append(chunk[:remaining])
                    total += min(len(chunk), remaining)
                    if total >= max_bytes:
                        break
        total_ms = (time.perf_counter() - start) * 1000.0
        return HttpSample(
            status_code=status_code,
            final_url=final_url,
            content_type=content_type,
            body=b"".join(chunks),
            ttfb_ms=ttfb_ms,
            total_ms=total_ms,
        )

    def _fetch_sample_urllib(
        self,
        url: str,
        max_bytes: int,
        headers: dict[str, str] | None,
        timeout: float,
    ) -> HttpSample:
        import ssl

        req_headers = {"User-Agent": self.user_agent}
        if headers:
            req_headers.update(headers)
        req = urllib.request.Request(url, headers=req_headers, method="GET")
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        start = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                ttfb_ms = (time.perf_counter() - start) * 1000.0
                body = resp.read(max_bytes)
                total_ms = (time.perf_counter() - start) * 1000.0
                return HttpSample(
                    status_code=int(getattr(resp, "status", 200)),
                    final_url=resp.geturl(),
                    content_type=resp.headers.get("Content-Type", ""),
                    body=body,
                    ttfb_ms=ttfb_ms,
                    total_ms=total_ms,
                )
        except urllib.error.HTTPError as exc:
            ttfb_ms = (time.perf_counter() - start) * 1000.0
            return HttpSample(
                status_code=exc.code,
                final_url=url,
                content_type=exc.headers.get("Content-Type", "") if exc.headers else "",
                body=b"",
                ttfb_ms=ttfb_ms,
            )
