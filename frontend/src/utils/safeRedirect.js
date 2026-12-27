const DEFAULT_AUTHENTICATED_PATH = "/timeline";

// Allowlisted protected relative application paths in Phase 06.2 A06a.
const ALLOWED_RETURN_PATH_PATTERNS = [/^\/timeline\/?$/];

export function resolveSafeReturnPath(candidate) {
  if (typeof candidate !== "string") {
    return DEFAULT_AUTHENTICATED_PATH;
  }
  const trimmed = candidate.trim();
  if (
    !trimmed.startsWith("/") ||
    trimmed.startsWith("//") ||
    trimmed.includes("\\") ||
    /[\r\n\t\0]/.test(trimmed)
  ) {
    return DEFAULT_AUTHENTICATED_PATH;
  }

  // Strip query/hash only to verify pathname against known protected routes,
  // and reject arbitrary query strings carrying untrusted parameters in A06a.
  if (trimmed.includes("?") || trimmed.includes("#")) {
    return DEFAULT_AUTHENTICATED_PATH;
  }

  for (const pattern of ALLOWED_RETURN_PATH_PATTERNS) {
    if (pattern.test(trimmed)) {
      return trimmed === "/timeline/" ? "/timeline" : trimmed;
    }
  }

  return DEFAULT_AUTHENTICATED_PATH;
}
