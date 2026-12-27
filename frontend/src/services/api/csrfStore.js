// Memory-only storage for Django's masked CSRF token.
// Never persisted to localStorage, sessionStorage, cookies, or URLs.

let currentCsrfToken = null;

export function getCsrfToken() {
  return currentCsrfToken;
}

export function setCsrfToken(token) {
  currentCsrfToken =
    typeof token === "string" && token.length > 0 ? token : null;
}

export function clearCsrfToken() {
  currentCsrfToken = null;
}
