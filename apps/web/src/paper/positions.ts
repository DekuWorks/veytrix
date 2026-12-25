const DECIMAL = /^-?\d+(\.\d+)?$/;

type Scaled = {
  negative: boolean;
  units: bigint;
  scale: number;
};

function parseDecimal(value: string): Scaled | null {
  if (!DECIMAL.test(value)) {
    return null;
  }
  const negative = value.startsWith("-");
  const unsigned = negative ? value.slice(1) : value;
  const [whole, fraction = ""] = unsigned.split(".");
  const units = BigInt(`${whole}${fraction}`);
  if (units === 0n) {
    return { negative: false, units: 0n, scale: fraction.length };
  }
  return { negative, units, scale: fraction.length };
}

function formatScaled(signed: bigint, scale: number): string {
  const negative = signed < 0n;
  const digits = (negative ? -signed : signed).toString().padStart(scale + 1, "0");
  if (scale === 0) {
    return negative ? `-${digits}` : digits;
  }
  const whole = digits.slice(0, -scale);
  const fraction = digits.slice(-scale).replace(/0+$/, "");
  const body = fraction.length === 0 ? whole : `${whole}.${fraction}`;
  return negative ? `-${body}` : body;
}

export function formatUsd(value: string): string | null {
  if (!DECIMAL.test(value)) {
    return null;
  }
  const negative = value.startsWith("-");
  const unsigned = negative ? value.slice(1) : value;
  const [whole, fraction] = unsigned.split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const body = fraction === undefined || fraction.length === 0 ? grouped : `${grouped}.${fraction}`;
  return negative ? `-$${body}` : `$${body}`;
}

function formatDifferenceUsd(value: string): string | null {
  const formatted = formatUsd(value);
  if (formatted === null) {
    return null;
  }
  if (value.startsWith("-") || value === "0" || /^0\.0+$/.test(value)) {
    return formatted;
  }
  return `+${formatted}`;
}

function signedUnits(value: Scaled, scale: number): bigint {
  const units = value.units * 10n ** BigInt(scale - value.scale);
  return value.negative ? -units : units;
}

function formatSignedPercent(value: string): string | null {
  if (!DECIMAL.test(value)) {
    return null;
  }
  if (value.startsWith("-") || value === "0" || /^0\.0+$/.test(value)) {
    return `${value}%`;
  }
  return `+${value}%`;
}

export function distanceToStop(
  last: string,
  stop: string,
): { usd: string; percent: string } | null {
  const lastScaled = parseDecimal(last);
  const stopScaled = parseDecimal(stop);
  if (
    lastScaled === null ||
    stopScaled === null ||
    stopScaled.negative ||
    stopScaled.units === 0n
  ) {
    return null;
  }
  const scale = Math.max(lastScaled.scale, stopScaled.scale);
  const lastUnits = signedUnits(lastScaled, scale);
  const stopUnits = signedUnits(stopScaled, scale);
  const usd = formatDifferenceUsd(formatScaled(lastUnits - stopUnits, scale));
  const scaled = (lastUnits - stopUnits) * 10_000n;
  const negative = scaled < 0n;
  const absolute = negative ? -scaled : scaled;
  const quotient = absolute / stopUnits;
  const remainder = absolute % stopUnits;
  const rounded = remainder * 2n >= stopUnits ? quotient + 1n : quotient;
  const percent = formatSignedPercent(formatScaled(negative ? -rounded : rounded, 2));
  if (usd === null || percent === null) {
    return null;
  }
  return { usd, percent };
}
