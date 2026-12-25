import { expect, it } from "vitest";
import { isKnownAccess } from "./types";

it("accepts only the two real postures", () => {
  expect(isKnownAccess({ env: "local", auth: "not_configured" })).toBe(true);
  expect(isKnownAccess({ env: "hosted", auth: "owner_session" })).toBe(true);
  expect(isKnownAccess({ env: "hosted", auth: "not_configured" })).toBe(false);
  expect(isKnownAccess({ env: "local", auth: "owner_session" })).toBe(false);
  expect(isKnownAccess({ env: "production", auth: "owner_session" })).toBe(false);
});
