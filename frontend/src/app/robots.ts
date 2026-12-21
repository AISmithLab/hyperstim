import type { MetadataRoute } from "next";
import { siteUrl } from "@/lib/site";

// Written to out/robots.txt at build time (static export). Crawlers read it only at the host's
// root, which the site is since it moved to its own subdomain (plans 010, 011).
export const dynamic = "force-static";

export default function robots(): MetadataRoute.Robots {
  return {
    rules: { userAgent: "*", allow: "/" },
    sitemap: `${siteUrl}sitemap.xml`,
  };
}
