import { describe, expect, it } from "vitest";
import { AGENT_CODES, type AgentCode } from "../api/types";
import { activityFeed, paperTradeStat, poseFor, poseFromBroadcast, verifiedTrading } from "./activity";
import {
  BOARDROOM_SEATS,
  DESK_TILES,
  FLOOR_ORDER,
  frameRect,
  isWalkable,
} from "./floor";
import { findPath } from "./pathfinding";
import { renderAgent } from "./sprites";
import { nextBoardroom, nextWednesday } from "./wednesday";

const desk = {
  code: "DAY-01" as const,
  display_name: "Day desk",
  desk: "equities-session",
  status: "disabled" as const,
  paper_only: true as const,
  can_submit_orders: false as const,
  can_sign: false as const,
  can_transfer_funds: false as const,
  holds_credentials: false as const,
  permission_effect: "deny" as const,
};

describe("sanctum floor", () => {
  it("places every registry desk on a walkable tile that can reach the boardroom", () => {
    expect(new Set(FLOOR_ORDER)).toEqual(new Set(AGENT_CODES));
    for (const code of AGENT_CODES) {
      const home = DESK_TILES[code];
      const seat = BOARDROOM_SEATS[code];
      expect(isWalkable(home.x, home.y)).toBe(true);
      expect(isWalkable(seat.x, seat.y)).toBe(true);
      const path = findPath(home, seat, isWalkable);
      expect(path.length).toBeGreaterThan(1);
      expect(path.every((tile) => isWalkable(tile.x, tile.y))).toBe(true);
    }
  });

  it("frames the trading desks without leaving the floor", () => {
    const frame = frameRect("trading");
    expect(frame.w).toBeGreaterThan(0);
    expect(frame.h).toBeGreaterThan(0);
    for (const code of ["DAY-01", "STOCK-01", "ETF-01", "FUTURES-01", "CRYPTO-01"] as AgentCode[]) {
      const tile = DESK_TILES[code];
      expect(tile.x * 16).toBeGreaterThanOrEqual(frame.x);
      expect(tile.y * 16).toBeGreaterThanOrEqual(frame.y);
    }
  });
});

describe("sanctum poses", () => {
  it("keeps a denied desk idle and does not treat an enabled registry row as working", () => {
    expect(poseFor(desk, true)).toBe("idle");
    expect(poseFor({ ...desk, status: "enabled" }, true)).toBe("idle");
    expect(poseFromBroadcast({
      code: "DAY-01",
      status: "enabled",
      execution_permitted: false,
      trading_rights: "denied",
    })?.pose).toBe("idle");
    expect(poseFor(desk, false)).toBe("error");
    expect(poseFor(undefined, true)).toBe("error");
  });

  it("does not treat a permitted execution flag as work", () => {
    expect(
      poseFromBroadcast({
        payload: {
          code: "FUTURES-01",
          status: "disabled",
          trading_rights: "denied",
          execution_permitted: true,
          order_submitted: false,
          running: true,
        },
      }),
    ).toEqual({ code: "FUTURES-01", pose: "error" });
  });
});

describe("sanctum activity copy", () => {
  it("says none verified unless a row is broker-confirmed", () => {
    expect(verifiedTrading({ broker_read: "absent", reconciled: false, local_orders: 0, rows: [] })).toBe(
      "none verified",
    );
    expect(
      verifiedTrading({
        broker_read: "absent",
        reconciled: false,
        local_orders: 1,
        rows: [{ broker_status: "broker_confirmed" }],
      }),
    ).toBe("broker-confirmed");
    expect(paperTradeStat({ broker_read: "absent", reconciled: false, local_orders: 0, rows: [] }).value).toBe("0");
  });

  it("does not invent tasks, trades, or a Topstep review", () => {
    const lines = activityFeed({
      agents: [{ code: "FUTURES-01", status: "disabled" }],
      futuresNote: "FUTURES-01 is disabled. Topstep automation is off.",
      audit: [],
    });
    const text = lines.join(" ");
    expect(text).toContain("Activity is not verified");
    expect(text).toContain("none verified");
    expect(text).not.toContain("Operational");
    expect(text).not.toContain("reviewing Topstep");
    expect(text).not.toContain("24");
  });
});

describe("sanctum wednesday", () => {
  it("uses the next Wednesday and keeps a Wednesday on that day", () => {
    expect(nextWednesday(new Date("2026-11-09T16:00:00Z"))).toBe("2026-11-11");
    expect(nextWednesday(new Date("2026-11-11T16:00:00Z"))).toBe("2026-11-11");
    expect(nextWednesday(new Date("2026-11-12T16:00:00Z"))).toBe("2026-11-18");
  });

  it.each([
    ["a Wednesday before 9:00", "2026-12-23T13:59:59Z", "Dec 23, 2026 • 9:00 AM EST"],
    ["a Wednesday at 9:00", "2026-12-23T14:00:00Z", "Dec 30, 2026 • 9:00 AM EST"],
    ["a Wednesday after 9:00", "2026-12-23T16:11:00Z", "Dec 30, 2026 • 9:00 AM EST"],
    ["Wednesday night, already Thursday in UTC", "2026-12-24T03:00:00Z", "Dec 30, 2026 • 9:00 AM EST"],
    ["Tuesday night, already Wednesday in UTC", "2026-12-23T03:00:00Z", "Dec 23, 2026 • 9:00 AM EST"],
    ["just after midnight on Wednesday", "2026-12-23T05:30:00Z", "Dec 23, 2026 • 9:00 AM EST"],
    ["the end of the year", "2026-12-31T17:00:00Z", "Jan 6, 2027 • 9:00 AM EST"],
    ["the week clocks go forward", "2027-03-11T17:00:00Z", "Mar 17, 2027 • 9:00 AM EDT"],
    ["the week clocks go back", "2027-11-04T16:00:00Z", "Nov 10, 2027 • 9:00 AM EST"],
    ["a summer Wednesday before 9:00", "2027-07-07T12:59:00Z", "Jul 7, 2027 • 9:00 AM EDT"],
    ["a summer Wednesday after 9:00", "2027-07-07T13:00:00Z", "Jul 14, 2027 • 9:00 AM EDT"],
  ])("shows the next boardroom on %s", (_name, now, expected) => {
    expect(nextBoardroom(new Date(now))).toBe(expected);
  });
});

describe("sanctum sprites", () => {
  it("draws distinct people", () => {
    const crypto = renderAgent("CRYPTO-01", "sit", 0);
    const risk = renderAgent("RISK-01", "sit", 0);
    expect(Array.from(crypto.data)).not.toEqual(Array.from(risk.data));
    expect(crypto.data.includes(226)).toBe(false);
    expect(renderAgent("SUPERVISOR-01", "sit", 0).data.includes(226)).toBe(true);
  });
});
