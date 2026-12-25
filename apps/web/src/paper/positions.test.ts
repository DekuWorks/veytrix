import { describe, expect, it } from "vitest";
import * as positions from "./positions";

describe("distance to stop", () => {
  it("compares the live price with the stop and does not use the entry or the share count", () => {
    expect(positions.distanceToStop("110.00", "90.00")).toEqual({ usd: "+$20", percent: "+22.22%" });
    expect(positions.distanceToStop("85.00", "90.00")).toEqual({ usd: "-$5", percent: "-5.56%" });
    expect(positions.distanceToStop("90.00", "90")).toEqual({ usd: "$0", percent: "0%" });
  });

  it("is absent when a price is missing or the stop is zero", () => {
    for (const [last, stop] of [["", "90"], ["110", ""], ["110", "0.00"], ["nope", "90"]] as const) {
      expect(positions.distanceToStop(last, stop)).toBeNull();
    }
  });

  it("leaves no profit and loss helper behind", () => {
    expect(Object.keys(positions).sort()).toEqual(["distanceToStop", "formatUsd"]);
  });
});
