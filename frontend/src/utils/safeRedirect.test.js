import { describe, expect, it } from "vitest";
import { resolveSafeReturnPath } from "./safeRedirect.js";

describe("resolveSafeReturnPath", () => {
  it("allows allowlisted internal protected routes", () => {
    expect(resolveSafeReturnPath("/timeline")).toBe("/timeline");
    expect(resolveSafeReturnPath("/timeline/")).toBe("/timeline");
    expect(resolveSafeReturnPath("/account")).toBe("/account");
    expect(resolveSafeReturnPath("/account/")).toBe("/account");
  });

  it("rejects external URLs, protocol-relative paths, backslashes, and unallowlisted paths", () => {
    const unsafeInputs = [
      "",
      null,
      undefined,
      "/",
      "/auth",
      "https://evil.example/timeline",
      "http://127.0.0.1:5173/timeline",
      "//evil.example/timeline",
      "/\\evil.example",
      "/timeline?next=https://evil.example",
      "/timeline#fragment",
      "/timeline\r\nSet-Cookie: a=b",
      "/unknown-route",
    ];

    for (const candidate of unsafeInputs) {
      expect(resolveSafeReturnPath(candidate)).toBe("/timeline");
    }
  });
});
