/** Link to a channel's page. */
export function channelHref(channelId: string): string {
  return `/channel?id=${encodeURIComponent(channelId)}`;
}

/** Link to a video's page. */
export function videoHref(videoId: string): string {
  return `/video?id=${encodeURIComponent(videoId)}`;
}

/** Link to the compare page; `view` always, so the link says which view it's for; empty slots left out. */
export function compareHref({ view, a = "", b = "" }: { view: "videos" | "channels"; a?: string; b?: string }): string {
  const params = new URLSearchParams({ view });
  if (a) params.set("a", a);
  if (b) params.set("b", b);
  return `/compare?${params}`;
}
