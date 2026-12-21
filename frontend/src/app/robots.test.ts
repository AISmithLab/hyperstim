import { describe, expect, it } from "vitest";
import { siteUrl } from "@/lib/site";
import robots from "./robots";

describe("robots.txt", () => {
  it("allows every crawler, AI crawlers included (plan 011)", () => {
    expect(robots().rules).toEqual({ userAgent: "*", allow: "/" });
  });

  it("names the sitemap by its absolute URL", () => {
    expect(robots().sitemap).toBe(`${siteUrl}sitemap.xml`);
  });
});
