import { describe, expect, it } from "vitest";

import { setPlantTimeZone } from "../../lib/format";
import { freezeText } from "./countFreeze";

describe("A count's freeze", () => {
  setPlantTimeZone("Asia/Kolkata");
  it("reads as held while counting and as ended once posted", () => {
    expect(freezeText({ posted: false, frozen_at: null })).toBe("Not frozen");
    expect(freezeText({ posted: false, frozen_at: "2026-12-24T11:29:17Z" })).toBe("Since 24 Dec 2026, 16:59");
    // Posted, the warehouse is held no longer: never "Frozen since" (inv11).
    expect(freezeText({ posted: true, frozen_at: "2026-12-24T11:29:17Z", posted_at: "2026-12-24T11:29:20Z" }))
      .toBe("From 24 Dec 2026, 16:59 until it posted, 24 Dec 2026, 16:59");
  });
});
