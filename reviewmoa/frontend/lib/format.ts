export const won = (n: number) => `${Math.round(n).toLocaleString("ko-KR")}원`;

export function ratingLabel(v: number): string {
  return v >= 4.3 ? "매우 좋음" : v >= 3.6 ? "좋음" : v >= 2.8 ? "보통" : v >= 2 ? "아쉬움" : "나쁨";
}

export function trustTone(score: number): { label: string; cls: string } {
  if (score >= 80) return { label: "높음", cls: "text-emerald-700 bg-emerald-50" };
  if (score >= 60) return { label: "보통", cls: "text-amber-700 bg-amber-50" };
  return { label: "낮음", cls: "text-red-700 bg-red-50" };
}

/** 값 배열 → SVG polyline 좌표 문자열 (가격 그래프용). 값이 모두 같아도 0으로 나누지 않는다. */
export function toPoints(values: number[], w: number, h: number, pad = 8): { pts: [number, number][]; min: number; max: number } {
  const min = Math.min(...values), max = Math.max(...values);
  const span = max - min || 1;
  const pts = values.map((v, i): [number, number] => [
    pad + (values.length === 1 ? (w - 2 * pad) / 2 : (i * (w - 2 * pad)) / (values.length - 1)),
    h - pad - ((v - min) / span) * (h - 2 * pad),
  ]);
  return { pts, min, max };
}
