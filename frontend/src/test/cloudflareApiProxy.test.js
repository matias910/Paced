import { afterEach, describe, expect, it, vi } from "vitest";
import { onRequest } from "../../functions/api/[[path]].js";

const VALID_ENV = {
  RENDER_API_ORIGIN: "https://paced-api.onrender.com",
  PACED_PROXY_SHARED_SECRET: "shared-proxy-secret-at-least-32-bytes-long",
};

describe("Cloudflare Pages API proxy (/api/[[path]])", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("forwards GET requests with path and query parameters and removes Host", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ status: "ok" }), {
        status: 200,
        headers: {
          "content-type": "application/json",
          "cache-control": "no-store",
        },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const request = new Request(
      "https://paced.pages.dev/api/v1/timeline/?start_date=2027-01-01&end_date=2027-01-07",
      {
        method: "GET",
        headers: {
          host: "paced.pages.dev",
          accept: "application/json",
          cookie: "__Host-paced_session=sess123; __Host-paced_csrf=csrf456",
        },
      },
    );

    const response = await onRequest({ request, env: VALID_ENV });
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ status: "ok" });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [targetUrl, init] = fetchMock.mock.calls[0];
    expect(targetUrl).toBe(
      "https://paced-api.onrender.com/api/v1/timeline/?start_date=2027-01-01&end_date=2027-01-07",
    );
    expect(init.method).toBe("GET");
    expect(init.redirect).toBe("manual");
    expect(init.body).toBeUndefined();
    expect(init.headers.has("host")).toBe(false);
    expect(init.headers.get("cookie")).toBe(
      "__Host-paced_session=sess123; __Host-paced_csrf=csrf456",
    );
  });

  it("forwards POST bodies, CSRF headers, and preserves multiple Set-Cookie headers independently", async () => {
    const upstreamHeaders = new Headers({
      "content-type": "application/json",
      "cache-control": "no-store",
    });
    upstreamHeaders.append(
      "set-cookie",
      "__Host-paced_session=abc123; HttpOnly; Path=/; SameSite=Lax; Secure",
    );
    upstreamHeaders.append(
      "set-cookie",
      "__Host-paced_csrf=xyz789; HttpOnly; Path=/; SameSite=Lax; Secure",
    );

    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ account: { id: "u1" } }), {
        status: 200,
        headers: upstreamHeaders,
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const request = new Request("https://paced.pages.dev/api/v1/auth/login/", {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "x-csrftoken": "masked-token",
        origin: "https://paced.pages.dev",
      },
      body: JSON.stringify({ email: "beta@example.com", password: "secret" }),
    });

    const response = await onRequest({ request, env: VALID_ENV });
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ account: { id: "u1" } });

    const [, init] = fetchMock.mock.calls[0];
    expect(init.method).toBe("POST");
    expect(init.headers.get("x-csrftoken")).toBe("masked-token");
    expect(init.headers.get("origin")).toBe("https://paced.pages.dev");

    const cookies = response.headers.getSetCookie();
    expect(cookies).toEqual([
      "__Host-paced_session=abc123; HttpOnly; Path=/; SameSite=Lax; Secure",
      "__Host-paced_csrf=xyz789; HttpOnly; Path=/; SameSite=Lax; Secure",
    ]);
  });

  it("strips spoofed forwarding headers and sets trusted client IP headers from CF-Connecting-IP", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);

    const request = new Request("https://paced.pages.dev/api/v1/auth/logout/", {
      method: "POST",
      headers: {
        "x-forwarded-for": "198.51.100.99",
        "x-real-ip": "198.51.100.88",
        "x-paced-client-ip": "198.51.100.77",
        "x-paced-proxy-secret": "attacker-spoofed-secret",
        "cf-connecting-ip": "203.0.113.42",
      },
    });

    const response = await onRequest({ request, env: VALID_ENV });
    expect(response.status).toBe(204);

    const [, init] = fetchMock.mock.calls[0];
    expect(init.headers.has("x-forwarded-for")).toBe(false);
    expect(init.headers.has("x-real-ip")).toBe(false);
    expect(init.headers.get("x-paced-client-ip")).toBe("203.0.113.42");
    expect(init.headers.get("x-paced-proxy-secret")).toBe(
      VALID_ENV.PACED_PROXY_SHARED_SECRET,
    );
  });

  it("passes upstream 500 and manual 302 redirects through safely", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ code: "INTERNAL_ERROR" }), {
          status: 500,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(null, {
          status: 302,
          headers: { location: "/api/v1/other/" },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const res500 = await onRequest({
      request: new Request("https://paced.pages.dev/api/v1/tasks/"),
      env: VALID_ENV,
    });
    expect(res500.status).toBe(500);
    expect(res500.headers.get("cache-control")).toBe("no-store");

    const res302 = await onRequest({
      request: new Request("https://paced.pages.dev/api/v1/tasks"),
      env: VALID_ENV,
    });
    expect(res302.status).toBe(302);
    expect(res302.headers.get("location")).toBe("/api/v1/other/");
  });

  it("returns safe 502 JSON on upstream network failure or invalid RENDER_API_ORIGIN", async () => {
    const fetchMock = vi
      .fn()
      .mockRejectedValue(new Error("connect ECONNREFUSED"));
    vi.stubGlobal("fetch", fetchMock);

    const resDown = await onRequest({
      request: new Request("https://paced.pages.dev/api/v1/health/"),
      env: VALID_ENV,
    });
    expect(resDown.status).toBe(502);
    expect(resDown.headers.get("cache-control")).toBe("no-store");
    const downBody = await resDown.json();
    expect(downBody.code).toBe("UPSTREAM_UNAVAILABLE");
    expect(JSON.stringify(downBody)).not.toContain("ECONNREFUSED");

    for (const badOrigin of [
      "",
      "http://evil.example.com",
      "https://user:pass@paced-api.onrender.com",
      "https://paced-api.onrender.com/subpath",
      "not-a-url",
    ]) {
      const resBad = await onRequest({
        request: new Request("https://paced.pages.dev/api/v1/health/"),
        env: { RENDER_API_ORIGIN: badOrigin },
      });
      expect(resBad.status).toBe(502);
      expect((await resBad.json()).code).toBe("UPSTREAM_MISCONFIGURED");
    }
  });
});
