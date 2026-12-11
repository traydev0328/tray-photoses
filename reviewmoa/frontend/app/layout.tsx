import type { Metadata, Viewport } from "next";
import Header from "@/components/Header";
import "./globals.css";

export const metadata: Metadata = { title: "리뷰모아 — 흩어진 리뷰를 한 번에", description: "검색어 하나로 맛집·제품·영화 리뷰를 모아 요약·비교·가격까지." };
export const viewport: Viewport = { width: "device-width", initialScale: 1 };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="ko">
      <body>
        <Header />
        <main className="mx-auto max-w-4xl px-4 pb-24 pt-6">{children}</main>
        <footer className="border-t border-gray-100 py-6 text-center text-xs text-gray-400">리뷰모아 · TRAY</footer>
      </body>
    </html>
  );
}
