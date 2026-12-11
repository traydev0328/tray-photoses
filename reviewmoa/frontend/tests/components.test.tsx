import "@testing-library/jest-dom/vitest";
import { expect, test } from "vitest";
import { render, screen } from "@testing-library/react";
import ComparePanel from "@/components/ComparePanel";
import SummaryCard from "@/components/SummaryCard";
import type { Summary } from "@/lib/types";

const s: Summary = {
  rating: { value: 4.2, basis: "estimated", count: 30, raw_value: null }, positive_pct: 70, one_line: "요약 문장",
  pros: [{ title: "가성비 만족", count: 9, evidence: "싸요" }], cons: [], keywords: [{ word: "배터리", count: 3 }],
  trust: { score: 55, method: "statistical", reason: "r", suspect_count: 5, total: 50 }, price: null,
};

test("SummaryCard shows estimated-rating notice, trust and empty cons", () => {
  render(<SummaryCard s={s} />);
  expect(screen.getByText(/감성 분석으로 추정/)).toBeInTheDocument();
  expect(screen.getByText(/신뢰도 55점 · 낮음/)).toBeInTheDocument();
  expect(screen.getByText("뚜렷한 항목이 없어요")).toBeInTheDocument();
  expect(screen.getByText("#배터리")).toBeInTheDocument();
});

test("ComparePanel falls back to note when nothing to compare", () => {
  render(<ComparePanel c={{ rows: [], skipped: [], note: "비교할 유사 항목을 찾지 못했습니다." }} />);
  expect(screen.getByText(/찾지 못했습니다/)).toBeInTheDocument();
});
