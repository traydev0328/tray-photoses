export type CategoryKey = "product" | "food" | "movie" | "service" | "other";
export const CATEGORY_LABEL: Record<CategoryKey, string> = { product: "제품", food: "맛집", movie: "영화", service: "서비스", other: "기타" };

export interface Item { title: string; count: number | null; evidence: string }
export interface Kw { word: string; count: number | null }
export interface PriceBlock {
  type: "product" | "metric";
  lowest?: { price: number; mall: string; title: string; url: string };
  malls?: { mall: string; price: number; url: string }[];
  history?: { t: string; price: number }[];
  demo_history?: boolean;
  label?: string; value?: number; min?: number; max?: number; sample?: number; unit?: string; note?: string;
}
export interface Trust { score: number; method: string; reason: string; suspect_count: number; total: number; ai_score?: number; stat_score?: number }
export interface Summary {
  rating: { value: number; basis: "reviews" | "estimated"; count: number; raw_value: number | null };
  positive_pct: number; one_line: string; pros: Item[]; cons: Item[]; keywords: Kw[]; trust: Trust; price: PriceBlock | null;
}
export interface ReviewRow {
  id: number; source: string; text: string; author: string; rating: number | null; date: string; url: string;
  sentiment: "pos" | "neu" | "neg"; flags: string[]; trust: number; suspect: boolean;
}
export interface Tally { pos: number; neu: number; neg: number }
export interface Detail {
  sentiment: { overall: Tally; by_source: (Tally & { source: string; count: number })[]; timeline: { month: string; count: number; pos_rate: number; neg_rate: number }[] };
  quotes: Record<string, { text: string; author: string; date: string; url: string; sentiment: string; trust: number; rating: number | null }[]>;
  reviews: ReviewRow[];
}
export interface Report {
  id: number; query: string; category: { key: CategoryKey; label: string; auto: boolean; confidence: number; method: string };
  generated_at: string; is_demo: boolean; from_cache: boolean; ai: { used: boolean; note: string }; notices: string[];
  sources: { name: string; ok: boolean; count: number; error: string }[]; summary: Summary; detail?: Detail;
}
export interface CompareRow {
  name: string; is_base: boolean; rating: number; rating_basis: string; positive_pct: number; trust: number;
  top_pro: string | null; top_con: string | null; price: { label: string; value: number; unit: string } | null;
}
export interface Compare { rows: CompareRow[]; skipped: string[]; note: string }
