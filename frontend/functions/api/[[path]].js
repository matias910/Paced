/**
 * Cloudflare Pages Function — Same-origin reverse proxy for /api/* -> Render Django backend.
 *
 * Preserves host-only __Host-paced_session and __Host-paced_csrf cookies (SameSite=Lax,
 * Secure, HttpOnly, Path=/), forwards trusted client IP via shared proxy secret, and
 * keeps all browser API traffic strictly same-origin.
 */

const HOP_BY_HOP_HEADERS = new Set([
  "connection",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "te",
  "trailer",
  "transfer-encoding",
  "upgrade",
]);

const STRIPPED_REQUEST_HEADERS = new Set([
  ...HOP_BY_HOP_HEADERS,
  "host",
  "x-forwarded-for",
  "x-forwarded-host",
  "x-forwarded-proto",
  "x-real-ip",
  "forwarded",
  "x-paced-client-ip",
  "x-paced-proxy-secret",
]);

const LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost", "[::1]"]);

function jsonErrorResponse(status, code, message) {
  return new Response(JSON.stringify({ code, message }), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
    },
  });
}

function parseValidatedOrigin(rawOrigin) {
  if (typeof rawOrigin !== "string" || !rawOrigin.trim()) {
    return null;
  }
  let parsed;
  try {
    parsed = new URL(rawOrigin.trim());
  } catch {
    return null;
  }
  if (parsed.username || parsed.password || parsed.search || parsed.hash) {
    return null;
  }
  if (parsed.pathname !== "/") {
    return null;
  }
  const isHttps = parsed.protocol === "https:";
  const isLocalHttp =
    parsed.protocol === "http:" && LOOPBACK_HOSTS.has(parsed.hostname);
  if (!isHttps && !isLocalHttp) {
    return null;
  }
  return parsed;
}

function buildUpstreamHeaders(request, env) {
  const headers = new Headers();
  for (const [key, value] of request.headers.entries()) {
    if (!STRIPPED_REQUEST_HEADERS.has(key.toLowerCase())) {
      headers.append(key, value);
    }
  }

  // Forward Cloudflare edge-verified client IP only with the configured shared secret.
  const sharedSecret =
    typeof env?.PACED_PROXY_SHARED_SECRET === "string"
      ? env.PACED_PROXY_SHARED_SECRET.trim()
      : "";
  const cfConnectingIp = request.headers.get("cf-connecting-ip")?.trim() || "";
  if (sharedSecret && cfConnectingIp) {
    headers.set("x-paced-proxy-secret", sharedSecret);
    headers.set("x-paced-client-ip", cfConnectingIp);
  }

  return headers;
}

function buildClientResponseHeaders(upstreamHeaders) {
  const headers = new Headers();
  for (const [key, value] of upstreamHeaders.entries()) {
    const lower = key.toLowerCase();
    if (HOP_BY_HOP_HEADERS.has(lower) || lower === "set-cookie") {
      continue;
    }
    headers.append(key, value);
  }

  // Preserve multiple Set-Cookie headers independently (session + CSRF cookies).
  if (typeof upstreamHeaders.getSetCookie === "function") {
    for (const cookie of upstreamHeaders.getSetCookie()) {
      headers.append("set-cookie", cookie);
    }
  } else {
    const fallbackCookie = upstreamHeaders.get("set-cookie");
    if (fallbackCookie) {
      headers.append("set-cookie", fallbackCookie);
    }
  }

  if (!headers.has("cache-control")) {
    headers.set("cache-control", "no-store");
  }

  return headers;
}

export async function onRequest(context) {
  const { request, env } = context;

  const upstreamOrigin = parseValidatedOrigin(env?.RENDER_API_ORIGIN);
  if (!upstreamOrigin) {
    return jsonErrorResponse(
      502,
      "UPSTREAM_MISCONFIGURED",
      "Backend service is temporarily unavailable.",
    );
  }

  const incomingUrl = new URL(request.url);
  if (
    !incomingUrl.pathname.startsWith("/api/") ||
    incomingUrl.pathname.startsWith("//")
  ) {
    return jsonErrorResponse(400, "INVALID_PATH", "Invalid API request path.");
  }

  const targetUrl = new URL(
    `${incomingUrl.pathname}${incomingUrl.search}`,
    upstreamOrigin,
  );
  if (targetUrl.origin !== upstreamOrigin.origin) {
    return jsonErrorResponse(400, "INVALID_PATH", "Invalid API request path.");
  }

  const method = request.method.toUpperCase();
  const hasBody = method !== "GET" && method !== "HEAD";
  const upstreamHeaders = buildUpstreamHeaders(request, env);

  let upstreamResponse;
  try {
    upstreamResponse = await fetch(targetUrl.toString(), {
      method,
      headers: upstreamHeaders,
      body: hasBody ? request.body : undefined,
      redirect: "manual",
    });
  } catch {
    return jsonErrorResponse(
      502,
      "UPSTREAM_UNAVAILABLE",
      "Unable to reach the backend service. Please try again.",
    );
  }

  const responseHeaders = buildClientResponseHeaders(upstreamResponse.headers);
  return new Response(upstreamResponse.body, {
    status: upstreamResponse.status,
    statusText: upstreamResponse.statusText,
    headers: responseHeaders,
  });
}
