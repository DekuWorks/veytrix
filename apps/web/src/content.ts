import { HOSTED_BUILD } from "./api/base";

/**
 * Where records live. Fixed text uses this. Anything that states the running mode
 * reads it from the API instead.
 */
export const WHERE = HOSTED_BUILD ? "on the private Veytrix server" : "on this machine";
export const DATABASE = HOSTED_BUILD ? "the private Veytrix database" : "the local database";

/**
 * Coinbase's market data terms bar valuations made from its prices without written consent.
 * See docs/licenses/DATA_SOURCES.md before showing these figures again.
 */
export const PROFIT_HIDDEN =
  "Profit and loss is hidden until Coinbase gives written permission.";

/** Labels for Veytrix's own audit rows. */
export const OWN_RECORDS = HOSTED_BUILD ? "Veytrix" : "Local";

export const RUNNER_NOTICE = HOSTED_BUILD
  ? "Orders are placed only by the MAC-01 scheduled runner, never from this page."
  : "Orders are placed only by the scheduled runner on this machine.";

export const SHARED_PAPER_PAUSE_NOTICE =
  "Shared paper pause blocks all MAC-01 cycles, including sells. In the separate internal simulated account, it blocks new entries while protective exits continue. Already submitted Alpaca orders are not cancelled.";

export const AUTH_NOTICE =
  "Authentication is not configured. This local app is not an access control.";

export const HOSTED_AUTH_NOTICE =
  "Private site. Every request needs the owner sign-in. Paper trading only.";

export const PAPER_SWAP_NOTICE =
  "Simulated paper swaps. Prices are read from public market data. Nothing is signed or broadcast.";

export const AGENCY_NOTICE =
  "Local registry only. Trading rights stay denied. This page cannot enable a desk or send an order.";
