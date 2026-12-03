import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "PetroTwin — Hệ thống Dự báo Giá Nhiên liệu Việt Nam",
  description:
    "Nền tảng dự báo giá xăng dầu trong nước (SARIMAX + XGBoost), mô phỏng kịch bản Quỹ BOG, giải thích XAI (Q1–Q6) và giám sát MLOps.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="vi">
      <body>{children}</body>
    </html>
  );
}
