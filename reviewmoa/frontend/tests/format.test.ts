import { expect, test } from "vitest";
import { ratingLabel, toPoints, trustTone, won } from "@/lib/format";

test("won formats with separators", () => { expect(won(1234567)).toBe("1,234,567원"); });
test("ratingLabel thresholds", () => { expect(ratingLabel(4.5)).toBe("매우 좋음"); expect(ratingLabel(3)).toBe("보통"); expect(ratingLabel(1.2)).toBe("나쁨"); });
test("trustTone", () => { expect(trustTone(90).label).toBe("높음"); expect(trustTone(70).label).toBe("보통"); expect(trustTone(30).label).toBe("낮음"); });
test("toPoints handles flat & single series without NaN", () => {
  for (const v of [[5, 5, 5], [7]]) {
    const { pts } = toPoints(v, 300, 100);
    expect(pts.every(([x, y]) => Number.isFinite(x) && Number.isFinite(y))).toBe(true);
  }
  const { pts } = toPoints([10, 20], 300, 100);
  expect(pts[1][1]).toBeLessThan(pts[0][1]); // 값이 클수록 위(작은 y)
});
