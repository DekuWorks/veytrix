export type DeskRun = {
  agent_code: string;
  state: string;
  source_id?: string;
  block_reason: string | null;
  data_at?: string | null;
};

const PRICED_DESKS = ["CRYPTO-01", "STOCK-01", "ETF-01"] as const;

/** One sentence per desk that reads a price, taken from the stored run. */
export function deskLineFrom(desks: DeskRun[]): string {
  const parts = PRICED_DESKS.flatMap((code) => {
    const run = desks.find((row) => row.agent_code === code);
    if (!run) {
      return code === "CRYPTO-01" ? ["CRYPTO-01 has not reported."] : [];
    }
    const reason = run.block_reason ? ` (${run.block_reason})` : "";
    const source =
      run.state === "active" && run.source_id && run.data_at
        ? ` on ${run.source_id} data for ${run.data_at.slice(0, 10)}`
        : "";
    return [`${code} is ${run.state}${reason}${source}.`];
  });
  return `${parts.join(" ")} Paper only. No order is sent.`;
}
