// Whose address the API is told a request came from.

import { describe, expect, it } from "vitest";
import { callerAddress, startFindings } from "../../caller-address.mjs";

describe("the caller's address", () => {
  it("is the connection's when no proxy is trusted, whatever the caller wrote", () => {
    expect(callerAddress("203.0.113.7", undefined, 0)).toBe("203.0.113.7");
    expect(callerAddress("203.0.113.7", "6.6.6.6", 0)).toBe("203.0.113.7");
    expect(callerAddress("203.0.113.7", ["6.6.6.6", "7.7.7.7"], 0)).toBe("203.0.113.7");
  });

  it("is the entry the trusted proxy added when one proxy is in front", () => {
    // The caller wrote 6.6.6.6; the proxy appended the address it heard from; the proxy connected to us.
    expect(callerAddress("10.0.0.2", "6.6.6.6, 203.0.113.7", 1)).toBe("203.0.113.7");
    expect(callerAddress("10.0.0.2", "203.0.113.7", 1)).toBe("203.0.113.7");
  });

  it("counts back one entry for each trusted proxy", () => {
    expect(callerAddress("10.0.0.2", "6.6.6.6, 203.0.113.7, 10.0.0.9", 2)).toBe("203.0.113.7");
  });

  it("falls back to the connection when fewer entries arrived than proxies were claimed", () => {
    expect(callerAddress("10.0.0.2", undefined, 1)).toBe("10.0.0.2");
    expect(callerAddress("10.0.0.2", "203.0.113.7", 3)).toBe("10.0.0.2");
  });

  it("writes an IPv4 caller on an IPv6 socket as IPv4, and nothing as nothing", () => {
    expect(callerAddress("::ffff:203.0.113.7", undefined, 0)).toBe("203.0.113.7");
    expect(callerAddress(undefined, undefined, 0)).toBe("");
  });
});

describe("whether the web application starts", () => {
  it("starts in development however many proxies it is told of, and in production with at least one", () => {
    expect(startFindings({})).toEqual([]);
    expect(startFindings({ GTF_ENVIRONMENT: "development", GTF_FRONTEND_FORWARDED_HOPS: "0" })).toEqual([]);
    expect(startFindings({ GTF_ENVIRONMENT: " Production ", GTF_FRONTEND_FORWARDED_HOPS: "1" })).toEqual([]);
  });

  it("refuses production told that no proxy is in front, and says what that would cost", () => {
    for (const env of [{ GTF_ENVIRONMENT: "production" }, { GTF_ENVIRONMENT: "production", GTF_FRONTEND_FORWARDED_HOPS: "0" }]) {
      const [finding, ...more] = startFindings(env);
      expect(more).toEqual([]);
      expect(finding).toMatch(/^GTF_FRONTEND_FORWARDED_HOPS is 0/);
      expect(finding).toMatch(/counted against the proxy and not the caller/);
    }
  });

  it("refuses production told of more proxies than an installation is behind", () => {
    const [finding] = startFindings({ GTF_ENVIRONMENT: "production", GTF_FRONTEND_FORWARDED_HOPS: "9" });
    expect(finding).toMatch(/^GTF_FRONTEND_FORWARDED_HOPS is 9/);
    expect(startFindings({ GTF_ENVIRONMENT: "production", GTF_FRONTEND_FORWARDED_HOPS: "2" })).toEqual([]);
  });

  it("refuses a setting it cannot read, so that a mistyped production is not taken for development", () => {
    expect(startFindings({ GTF_ENVIRONMENT: "prod" })).toEqual(["GTF_ENVIRONMENT must be development or production"]);
    expect(startFindings({ GTF_FRONTEND_FORWARDED_HOPS: "many" })).toEqual([
      "GTF_FRONTEND_FORWARDED_HOPS must be a whole number, 0 or more",
    ]);
  });
});

