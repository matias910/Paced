import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import App from "./App.jsx";

describe("frontend foundation", () => {
  it("mounts the minimal React shell", () => {
    render(<App />);
    expect(
      screen.getByRole("heading", { name: "Paced", level: 1 }),
    ).toBeVisible();
  });
});
