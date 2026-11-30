// The compare page's state, kept in the URL (plan 008): /compare?view=channels&a=…&b=…
import { isVideoId } from "@/lib/youtube";

export type View = "videos" | "channels";
export type Side = "a" | "b";

export type CompareState = {
  view: View;
  /** The two slots' IDs; "" = empty. Not validated here: a slot says when one is unknown. */
  a: string;
  b: string;
};

const MAX_ID = 64;

/** The state in a URL's query. The same ID twice keeps only A. */
export function parseState(params: URLSearchParams): CompareState {
  const id = (key: Side) => (params.get(key) ?? "").trim().slice(0, MAX_ID);
  const a = id("a");
  const b = id("b");
  const view = params.get("view");
  return {
    // Without `view` (Videos was the default until 2026-11-30), video IDs open Videos, so older
    // shared links keep working; anything else opens Channels.
    view: view === "videos" || view === "channels" ? view : isVideoId(a) || isVideoId(b) ? "videos" : "channels",
    a,
    b: b === a ? "" : b,
  };
}

