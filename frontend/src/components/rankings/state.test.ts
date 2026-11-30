import { describe, expect, it } from "vitest";
import { DEFAULT_STATE, parseState, serializeState } from "./state";

describe("parseState", () => {
  it("reads every field", () => {
    const params = new URLSearchParams(
      "view=channels&sort=cuts_per_min&order=asc&category=play&q=%20zippy%20&page=3",
    );
    expect(parseState(params)).toEqual({
      view: "channels",
      sort: "cuts_per_min",
      order: "asc",
      category: "play",
      q: "category:play zippy", // an old link's category becomes the filter
      page: 3,
    });
    expect(parseState(new URLSearchParams("q=category%3Amusic+added%3A%3E2026-10-19"))).toMatchObject({
      category: "music",
      q: "category:music added:>2026-10-19",
    });
  });

  it("falls back to the defaults for missing or invalid values", () => {
    expect(parseState(new URLSearchParams())).toEqual(DEFAULT_STATE);
    const params = new URLSearchParams("view=x&sort=toString&order=up&category=sports&page=-2");
    expect(parseState(params)).toEqual(DEFAULT_STATE);
    expect(parseState(new URLSearchParams("page=2.5")).page).toBe(1);
  });

  it("opens channels by default, and videos for an older link that searched a video", () => {
    expect(DEFAULT_STATE.view).toBe("channels");
    const view = (query: string) => parseState(new URLSearchParams(query)).view;
    expect(view("")).toBe("channels");
    expect(view("q=peppa")).toBe("channels");
    expect(view("q=UCabcdefghijklmnopqrstuv")).toBe("channels");
    expect(view("q=https%3A%2F%2Fwww.youtube.com%2F%40CoComelon")).toBe("channels");
    // Videos was the default until 2026-11-30, so these links carry no view.
    expect(view("q=dQw4w9WgXcQ")).toBe("videos");
    expect(view("q=https%3A%2F%2Fyoutu.be%2FdQw4w9WgXcQ")).toBe("videos");
    expect(view("q=category%3Amusic+https%3A%2F%2Fwww.youtube.com%2Fwatch%3Fv%3DdQw4w9WgXcQ")).toBe("videos");
    // A view in the link wins.
    expect(view("view=channels&q=dQw4w9WgXcQ")).toBe("channels");
    expect(view("view=videos&q=peppa")).toBe("videos");
  });

  it("cuts the search box's text to 200 characters", () => {
    expect(parseState(new URLSearchParams({ q: "a".repeat(250) })).q).toHaveLength(200);
  });
});

describe("serializeState", () => {
  it("always writes the view, and leaves out the other defaults", () => {
    expect(serializeState(DEFAULT_STATE)).toBe("view=channels");
    expect(serializeState({ ...DEFAULT_STATE, view: "videos", page: 2 })).toBe("view=videos&page=2");
  });

  it("round-trips", () => {
    const state = {
      view: "channels",
      sort: "lufs",
      order: "asc",
      category: "music",
      q: "category:music café & co",
      page: 4,
    } as const;
    expect(parseState(new URLSearchParams(serializeState(state)))).toEqual(state);
  });

  it("writes a changed category into the search as its filter", () => {
    const state = { ...DEFAULT_STATE, q: "category:music added:>2026-10-19 peppa" };
    expect(new URLSearchParams(serializeState(state, "gaming")).get("q")).toBe("category:gaming added:>2026-10-19 peppa");
    expect(new URLSearchParams(serializeState({ ...DEFAULT_STATE, q: "added:>2026-10-19" }, "music")).get("q")).toBe(
      "added:>2026-10-19 category:music",
    );
    expect(new URLSearchParams(serializeState(state, "")).get("q")).toBe("added:>2026-10-19 peppa");
  });
});
