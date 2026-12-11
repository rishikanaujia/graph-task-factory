// Whose request is this? The address the API counts failed sign-ins against.
//
// The only address that cannot be made up is the one a connection came from.
// A caller can put anything in X-Forwarded-For, and Next passes that header on
// as it arrives, so it is never believed by itself: with no proxy in front of
// this server (hops 0), the connection's address is the caller's and the
// header is ignored. Behind proxies that each append the address they heard
// from, the caller is `hops` entries before the connection's own address.

/**
 * @param {string | undefined} connection The address the connection came from.
 * @param {string | string[] | undefined} forwardedFor The X-Forwarded-For header as it arrived.
 * @param {number} hops How many proxies in front of this server are trusted.
 * @returns {string} The caller's address, or "" when it is not known.
 */
export function callerAddress(connection, forwardedFor, hops) {
  const header = Array.isArray(forwardedFor) ? forwardedFor.join(",") : (forwardedFor ?? "");
  const chain = header
    .split(",")
    .map((entry) => entry.trim())
    .filter(Boolean);
  chain.push(connection ?? "");
  // Fewer entries than proxies claimed: the nearest thing known is the connection itself.
  const index = chain.length - 1 - Math.max(0, hops);
  const address = index >= 0 ? chain[index] : chain[chain.length - 1];
  // An IPv4 caller on an IPv6 socket is written ::ffff:1.2.3.4.
  return (address ?? "").replace(/^::ffff:/i, "");
}

/** The header this server sets, and the only one the /api forwarder reads the caller's address from. */
export const CALLER_HEADER = "x-gtf-caller-address";

/**
 * Why this server will not start, as sentences; none when it may.
 *
 * In production people reach the application through a proxy that holds the
 * certificate, so at least one proxy is in front. Told there is none, this
 * server would count every failed sign-in against the proxy's address, and 20
 * of them from anyone would stop everyone signing in.
 */
export function startFindings(env) {
  const environment = (env.GTF_ENVIRONMENT || "development").trim().toLowerCase();
  if (environment !== "development" && environment !== "production") {
    return ["GTF_ENVIRONMENT must be development or production"];
  }
  const hops = Number.parseInt(env.GTF_FRONTEND_FORWARDED_HOPS || "0", 10);
  if (!Number.isInteger(hops) || hops < 0) {
    return ["GTF_FRONTEND_FORWARDED_HOPS must be a whole number, 0 or more"];
  }
  if (environment === "production" && hops > 3) {
    return [
      `GTF_FRONTEND_FORWARDED_HOPS is ${hops}. Set it to the number of proxies in front, which is one or two: ` +
        "past that a caller can choose the address their failed sign-ins are counted against.",
    ];
  }
  if (environment === "production" && hops < 1) {
    return [
      "GTF_FRONTEND_FORWARDED_HOPS is 0, which says no proxy is in front of the web application. In production " +
        "one is: at 0, every failed sign-in would be counted against the proxy and not the caller.",
    ];
  }
  return [];
}

