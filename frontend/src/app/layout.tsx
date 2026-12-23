import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "PetroTwin Terminal — Energy Market Intelligence & Fuel Price Forecasting",
  description:
    "Institutional energy-market terminal for Vietnamese domestic fuel price forecasting (SARIMAX + XGBoost), BOG analysis, and MLOps monitoring.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="vi" className="dark" data-theme="dark" suppressHydrationWarning>
      <body className="liquid-backdrop min-h-screen text-[var(--text-primary)] antialiased">
        {children}
      </body>
    </html>
  );
}
